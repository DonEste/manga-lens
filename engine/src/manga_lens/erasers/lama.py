"""LaMa inpainting adapter. Plain-background text is filled directly (see ``flat``); the rest goes through LaMa."""
from __future__ import annotations

import sys
import time
from dataclasses import dataclass

import numpy as np
from scipy import ndimage as ndi

from .. import fingerprint as _fp
from ..registry import BuildContext, resolve_path
from . import flat
from .flat import dilate, flat_fill

_net_cls = None


def _define_net():
    global _net_cls
    if _net_cls is not None:
        return _net_cls
    import torch
    import torch.nn as nn

    class FourierUnit(nn.Module):
        def __init__(self, cin, cout):
            super().__init__()
            self.conv_layer = nn.Conv2d(cin * 2, cout * 2, 1, bias=False)
            self.bn = nn.BatchNorm2d(cout * 2)
            self.relu = nn.ReLU(True)

        def forward(self, x):
            dt = x.dtype
            b, c, h, w = x.shape
            f = torch.fft.rfftn(x.float(), dim=(-2, -1), norm="ortho")
            f = torch.stack((f.real, f.imag), dim=-1).permute(0, 1, 4, 2, 3).reshape(b, -1, h, f.shape[-1])
            f = self.relu(self.bn(self.conv_layer(f.to(dt)))).float()
            f = f.view(b, -1, 2, h, f.shape[-1]).permute(0, 1, 3, 4, 2).contiguous()
            f = torch.complex(f[..., 0], f[..., 1])
            return torch.fft.irfftn(f, s=(h, w), dim=(-2, -1), norm="ortho").to(dt)

    class SpectralTransform(nn.Module):
        def __init__(self, cin, cout, stride):
            super().__init__()
            self.downsample = nn.AvgPool2d(2, 2) if stride == 2 else nn.Identity()
            self.conv1 = nn.Sequential(nn.Conv2d(cin, cout // 2, 1, bias=False), nn.BatchNorm2d(cout // 2), nn.ReLU(True))
            self.fu = FourierUnit(cout // 2, cout // 2)
            self.conv2 = nn.Conv2d(cout // 2, cout, 1, bias=False)

        def forward(self, x):
            x = self.conv1(self.downsample(x))
            return self.conv2(x + self.fu(x))

    class FFC(nn.Module):
        def __init__(self, cin, cout, k, rin, rout, stride=1, padding=0):
            super().__init__()
            icg = int(cin * rin)
            icl = cin - icg
            ocg = int(cout * rout)
            ocl = cout - ocg
            self.rout = rout

            def conv(a, b):
                return nn.Conv2d(a, b, k, stride, padding, bias=False, padding_mode="reflect") if a and b else None
            self.convl2l = conv(icl, ocl)
            self.convl2g = conv(icl, ocg)
            self.convg2l = conv(icg, ocl)
            self.convg2g = SpectralTransform(icg, ocg, stride) if icg and ocg else None

        def forward(self, x):
            xl, xg = x if isinstance(x, tuple) else (x, None)
            ol = og = 0
            if self.convl2l is not None:
                ol = self.convl2l(xl)
            if self.convg2l is not None and xg is not None:
                ol = ol + self.convg2l(xg)
            if self.convl2g is not None:
                og = self.convl2g(xl)
            if self.convg2g is not None and xg is not None:
                og = og + self.convg2g(xg)
            return ol, og

    class FFCBNAct(nn.Module):
        def __init__(self, cin, cout, k, rin, rout, stride=1, padding=0):
            super().__init__()
            self.ffc = FFC(cin, cout, k, rin, rout, stride, padding)
            ocg = int(cout * rout)
            self.bn_l = nn.BatchNorm2d(cout - ocg) if rout != 1 else None
            self.bn_g = nn.BatchNorm2d(ocg) if rout != 0 else None

        def forward(self, x):
            xl, xg = self.ffc(x)
            if self.bn_l is not None:
                xl = torch.relu(self.bn_l(xl))
            if self.bn_g is not None:
                xg = torch.relu(self.bn_g(xg))
            return xl, xg

    class ResBlock(nn.Module):
        def __init__(self, c, r):
            super().__init__()
            self.conv1 = FFCBNAct(c, c, 3, r, r, 1, 1)
            self.conv2 = FFCBNAct(c, c, 3, r, r, 1, 1)

        def forward(self, x):
            xl, xg = x
            yl, yg = self.conv2(self.conv1((xl, xg)))
            return xl + yl, xg + yg

    class Cat(nn.Module):
        def forward(self, x):
            local, glob = x
            return torch.cat([local, glob], dim=1) if torch.is_tensor(glob) else local

    class Generator(nn.Module):

        def __init__(self, ngf=64, nd=3, nb=18, rr=0.75):
            super().__init__()
            L = [nn.ReflectionPad2d(3), FFCBNAct(4, ngf, 7, 0, 0, 1, 0)]
            for i in range(nd):
                m = 2 ** i
                last = i == nd - 1
                L.append(FFCBNAct(min(1024, ngf * m), min(1024, ngf * m * 2), 3, 0, rr if last else 0, 2, 1))
            c = min(1024, ngf * 2 ** nd)
            for _ in range(nb):
                L.append(ResBlock(c, rr))
            L.append(Cat())
            for i in range(nd):
                m = 2 ** (nd - i)
                L += [nn.ConvTranspose2d(min(1024, ngf * m), min(1024, ngf * m // 2), 3, 2, 1, output_padding=1),
                      nn.BatchNorm2d(min(1024, ngf * m // 2)), nn.ReLU(True)]
            L += [nn.ReflectionPad2d(3), nn.Conv2d(ngf, 3, 7), nn.Sigmoid()]
            self.model = nn.Sequential(*L)

        def forward(self, img, mask):
            x = torch.cat([img * (1 - mask), mask], dim=1)
            return self.model(x)

    _net_cls = Generator
    return _net_cls


@dataclass
class EraserOptions:
    device: str = "cuda"
    precision: str = "bf16"      # fp32, bf16 or fp16 (fp16 overflows in LaMa's FFC blocks)
    context: int = 96            # px of surrounding image given to LaMa
    max_side: int = 1024
    use_flat: bool = True        # fill plain backgrounds without the model


class LamaEraser:
    def __init__(self, weights_path, options: EraserOptions | None = None, model_id: str = ""):
        self.options = options or EraserOptions()
        self.weights_path = weights_path
        self.model_id = model_id
        self.device = self.options.device
        self.precision = self.options.precision
        self.context = self.options.context
        self.max_side = self.options.max_side
        self.use_flat = self.options.use_flat
        self._net = None
        self.timings: dict[str, float] = {}
        self.stats: dict[str, int] = {}

    @property
    def fingerprint(self) -> str:
        return _fp.fingerprint((self.model_id, self.options), flat, sys.modules[__name__])

    def load(self) -> None:
        if self._net is not None:
            return
        import torch
        from safetensors.torch import load_file
        net = _define_net()()
        net.load_state_dict(load_file(str(resolve_path(self.weights_path))), strict=True)
        net.eval()
        gpu = self.device.startswith("cuda")
        self._dtype = {"fp32": torch.float32, "bf16": torch.bfloat16, "fp16": torch.float16}[self.precision if gpu else "fp32"]
        self._net = net.to(self._dtype).to(self.device)

    def close(self) -> None:
        self._net = None
        try:
            import torch
            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except ImportError:
            pass

    def _lama(self, rgb: np.ndarray, mk: np.ndarray) -> np.ndarray:
        import torch
        import torch.nn.functional as F
        self.load()
        h, w = mk.shape
        esc = 1.0
        if max(h, w) > self.max_side:
            esc = self.max_side / max(h, w)
        with torch.inference_mode():
            x = torch.from_numpy(rgb).to(self.device).permute(2, 0, 1)[None].float() / 255.0
            m = torch.from_numpy(mk.astype(np.float32)).to(self.device)[None, None]
            if esc < 1.0:
                nh, nw = max(int(round(h * esc)), 8), max(int(round(w * esc)), 8)
                x = F.interpolate(x, size=(nh, nw), mode="area")
                m = (F.interpolate(m, size=(nh, nw), mode="area") > 0).float()
            hh, ww = x.shape[2:]
            ph, pw = (-hh) % 8, (-ww) % 8
            if ph or pw:
                x = F.pad(x, (0, pw, 0, ph), mode="reflect")
                m = F.pad(m, (0, pw, 0, ph), mode="reflect")
            m = (m > 0.5).float()
            y = self._net(x.to(self._dtype), m.to(self._dtype)).float()[:, :, :hh, :ww]
            if esc < 1.0:
                y = F.interpolate(y, size=(h, w), mode="bilinear", align_corners=False)
            return (y.clamp(0, 1) * 255.0).round().byte()[0].permute(1, 2, 0).cpu().numpy()

    def _windows(self, boxes, H, W):
        c = self.context
        vs = [[max(x1 - c, 0), max(y1 - c, 0), min(x2 + c, W), min(y2 + c, H), [i]] for i, (x1, y1, x2, y2) in enumerate(boxes)]
        changed = True
        while changed:
            changed = False
            for i in range(len(vs)):
                for j in range(i + 1, len(vs)):
                    a, b = vs[i], vs[j]
                    if a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]:
                        u = [min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3])]
                        if (u[2] - u[0]) * (u[3] - u[1]) <= (1 << 20) and max(u[2] - u[0], u[3] - u[1]) <= self.max_side:
                            vs[i] = u + [a[4] + b[4]]
                            del vs[j]
                            changed = True
                            break
                if changed:
                    break
        return vs

    def erase(self, image: np.ndarray, mask: np.ndarray) -> np.ndarray:
        H, W = image.shape[:2]
        output = image.copy()
        m = mask > 127
        self.stats = {"components": 0, "flats": 0, "lama_windows": 0}
        self.timings = {"flat_ms": 0.0, "lama_ms": 0.0}
        if not m.any():
            return output
        t0 = time.perf_counter()
        lab, n = ndi.label(dilate(m, 3), structure=np.ones((3, 3)))
        objs = ndi.find_objects(lab)
        pending = []
        lama_mask = np.zeros_like(m)
        for k, sl in enumerate(objs, start=1):
            if sl is None:
                continue
            y1, y2 = max(sl[0].start - 8, 0), min(sl[0].stop + 8, H)
            x1, x2 = max(sl[1].start - 8, 0), min(sl[1].stop + 8, W)
            comp = (lab[y1:y2, x1:x2] == k) & m[y1:y2, x1:x2]
            if not comp.any():
                continue
            self.stats["components"] += 1
            rest = m[y1:y2, x1:x2] & ~comp
            fill = flat_fill(output[y1:y2, x1:x2], comp, rest, None) if self.use_flat else None
            if fill is not None:
                tgt = output[y1:y2, x1:x2]

                halo = dilate(comp, flat.HALO) & ~comp & ~rest
                halo &= np.abs(tgt.astype(np.int16) - fill.astype(np.int16)).max(axis=2) <= flat.HALO_TOL
                tgt[comp | halo] = fill[comp | halo]
                self.stats["flats"] += 1
            else:
                ys, xs = np.nonzero(comp)
                pending.append((x1 + int(xs.min()), y1 + int(ys.min()), x1 + int(xs.max()) + 1, y1 + int(ys.max()) + 1))
                lama_mask[y1:y2, x1:x2] |= comp
        self.timings["flat_ms"] = (time.perf_counter() - t0) * 1e3
        if pending:
            t1 = time.perf_counter()
            for (x1, y1, x2, y2, _ids) in self._windows(pending, H, W):
                mk = lama_mask[y1:y2, x1:x2]
                if not mk.any():
                    continue
                pred = self._lama(output[y1:y2, x1:x2], mk)
                output[y1:y2, x1:x2][mk] = pred[mk]
                lama_mask[y1:y2, x1:x2] = False
                self.stats["lama_windows"] += 1
            self.timings["lama_ms"] = (time.perf_counter() - t1) * 1e3
        return output


def create(ctx: BuildContext) -> LamaEraser:
    options = ctx.parse_options(EraserOptions)
    return LamaEraser(ctx.weights(), options, ctx.require_model().key)
