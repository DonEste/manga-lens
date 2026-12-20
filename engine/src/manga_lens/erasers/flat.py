"""Fill of plain-background text without a neural network: a constant or a plane fitted to the surrounding ring."""
from __future__ import annotations

import numpy as np
from scipy import ndimage as ndi

RING = 4
PLAIN = 16          # max deviation (per channel) of ring pixels from the median to call the background plain
FLAT = 10.0         # max mean residual of the plane fit
LINE = 64.0         # max single-pixel residual of the plane fit
HALO = 3
HALO_TOL = 48


def dilate(m, it):
    return ndi.binary_dilation(m, structure=ndi.generate_binary_structure(2, 2), iterations=it)


def flat_fill(img: np.ndarray, comp: np.ndarray, rest: np.ndarray, sl=None) -> np.ndarray | None:
    ring = dilate(comp, RING) & ~dilate(comp, 1) & ~rest
    n = int(ring.sum())
    if n < 16:
        return None
    px = img[ring].astype(np.float32)
    med = np.median(px, axis=0)
    dev = np.abs(px - med)
    if (dev.max(axis=1) <= PLAIN).mean() >= 0.95:

        ys, xs = np.nonzero(ring)
        cy, cx = ys.mean(), xs.mean()
        A = np.stack([np.ones(n), (xs - cx) / 50.0, (ys - cy) / 50.0], 1)
        coef, *_ = np.linalg.lstsq(A, px, rcond=None)
        r_pl = np.abs(A @ coef - px).mean(axis=0).max()
        if r_pl < 0.6 * dev.mean(axis=0).max() and r_pl < FLAT:
            gy, gx = np.mgrid[0:img.shape[0], 0:img.shape[1]]
            G = np.stack([np.ones(gx.size), (gx.ravel() - cx) / 50.0, (gy.ravel() - cy) / 50.0], 1)
            return np.clip(G @ coef, 0, 255).reshape(img.shape).round().astype(np.uint8)
        out = np.empty(img.shape, np.uint8)
        out[:] = np.round(med).astype(np.uint8)
        return out


    near = dilate(comp, 2) & ~dilate(comp, 1) & ~rest
    if (dev.max(axis=1) <= PLAIN).mean() >= 0.80 and med.min() > 200 and int(near.sum()) >= 16:
        pc = img[near].astype(np.float32)
        if (np.abs(pc - med).max(axis=1) <= 2.5 * PLAIN).mean() >= 0.98:
            out = np.empty(img.shape, np.uint8)
            out[:] = np.round(med).astype(np.uint8)
            return out

    ys, xs = np.nonzero(ring)
    cy, cx = ys.mean(), xs.mean()
    A = np.stack([np.ones(n), (xs - cx) / 50.0, (ys - cy) / 50.0], 1)
    coef, *_ = np.linalg.lstsq(A, px, rcond=None)
    res = np.abs(A @ coef - px)
    if res.mean(axis=0).max() < FLAT and res.max() < LINE and (res.max(axis=1) > 24).mean() < 0.02:
        gy, gx = np.mgrid[0:img.shape[0], 0:img.shape[1]]
        G = np.stack([np.ones(gx.size), (gx.ravel() - cx) / 50.0, (gy.ravel() - cy) / 50.0], 1)
        return np.clip(G @ coef, 0, 255).reshape(img.shape).round().astype(np.uint8)
    return None
