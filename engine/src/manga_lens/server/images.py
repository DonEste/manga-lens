"""Image validation, decoding and encoding for the HTTP boundary."""
from __future__ import annotations

import io
import warnings

import numpy as np
from PIL import Image, ImageOps, UnidentifiedImageError

from ..types import Block
from .errors import HttpError, ImageDecodeError

MAX_PIXELS = 60_000_000

MAX_WEBP_SIDE = 16383

ALLOWED_FORMATS = {"JPEG", "PNG", "WEBP", "AVIF"}

WEBP_QUALITY = 92


def inspect_image(data: bytes) -> tuple[int, int]:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with Image.open(io.BytesIO(data)) as im:
                fmt, (width, height) = im.format, im.size
    except Image.DecompressionBombError:
        raise HttpError(413, "image_too_large", "The image has too many pixels") from None
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, EOFError):
        raise HttpError(415, "unsupported_format", "Unrecognised image (JPEG, PNG, WebP and AVIF are supported)") from None
    if fmt not in ALLOWED_FORMATS:
        raise HttpError(415, "unsupported_format", "Unsupported format (JPEG, PNG, WebP and AVIF are supported)")
    if width * height > MAX_PIXELS:
        raise HttpError(413, "image_too_large", "The image exceeds 60 megapixels")
    return width, height


def decode_image(data: bytes) -> np.ndarray:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            with Image.open(io.BytesIO(data)) as im:
                im.load()
                im = ImageOps.exif_transpose(im)
                if im.mode in ("RGBA", "LA", "PA", "RGBa", "La") or "transparency" in im.info:
                    rgba = im.convert("RGBA")
                    background = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                    background.alpha_composite(rgba)
                    im = background.convert("RGB")
                else:
                    im = im.convert("RGB")
                return np.array(im, dtype=np.uint8)
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, EOFError, Image.DecompressionBombError) as e:
        raise ImageDecodeError(type(e).__name__) from None


def encode_webp(arr: np.ndarray) -> bytes:
    buf = io.BytesIO()
    im = Image.fromarray(arr, "RGB")
    if max(arr.shape[:2]) <= MAX_WEBP_SIDE:
        im.save(buf, "WEBP", quality=WEBP_QUALITY, method=4)
    elif max(arr.shape[:2]) <= 65500:
        im.save(buf, "JPEG", quality=WEBP_QUALITY, subsampling=0)
    else:
        im.save(buf, "PNG", compress_level=3)
    return buf.getvalue()


def texts_of(blocks: list[Block]) -> list[dict]:
    return [{"box": {"x": int(b.box.x), "y": int(b.box.y), "width": int(b.box.width), "height": int(b.box.height)},
             "source": b.source, "target": b.target} for b in blocks]
