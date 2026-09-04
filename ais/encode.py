"""Image encoding via pyvips (Sharp's engine) with Pillow fallback."""

from __future__ import annotations

import logging
from io import BytesIO
from typing import Any

import numpy as np
from PIL import Image

from .metadata import build_pnginfo, inject_png_text_chunks

logger = logging.getLogger("ais")

WEBP_MAX_SIDE = 16383

FORMATS = ("png", "jpg", "webp", "avif", "tiff")


def _try_import_pyvips():
    try:
        import pyvips  # noqa: F401

        return True
    except Exception as exc:  # noqa: BLE001
        logger.warning("pyvips unavailable (%s); using Pillow fallback", exc)
        return False


HAS_PYVIPS = _try_import_pyvips()


def tensor_to_uint8_hwc(image_tensor) -> np.ndarray:
    array = 255.0 * image_tensor.detach().cpu().numpy()
    array = np.clip(array, 0, 255).astype(np.uint8)
    if array.ndim != 3:
        raise ValueError(f"Expected HWC image tensor, got shape {array.shape}")
    return array


def check_format_limits(fmt: str, width: int, height: int) -> None:
    fmt = fmt.lower()
    if fmt == "webp" and max(width, height) > WEBP_MAX_SIDE:
        raise ValueError(
            f"WebP max side is {WEBP_MAX_SIDE}px; got {width}x{height}. "
            "Switch format to PNG/TIFF/AVIF or downscale."
        )


def _flatten_rgba_for_jpeg(arr: np.ndarray, bg: tuple[int, int, int] = (255, 255, 255)) -> np.ndarray:
    if arr.shape[-1] != 4:
        return arr[:, :, :3] if arr.shape[-1] >= 3 else arr
    rgb = arr[:, :, :3].astype(np.float32)
    alpha = arr[:, :, 3:4].astype(np.float32) / 255.0
    background = np.array(bg, dtype=np.float32).reshape(1, 1, 3)
    out = rgb * alpha + background * (1.0 - alpha)
    return np.clip(out, 0, 255).astype(np.uint8)


def encode_uint8_hwc(
    arr: np.ndarray,
    *,
    fmt: str,
    quality: int = 90,
    lossless: bool = False,
    png_compress_level: int = 4,
    effort: int = 4,
    remove_metadata: bool = False,
    prompt: dict | None = None,
    extra_pnginfo: dict | None = None,
) -> bytes:
    """Encode an already-converted uint8 HWC array (used by promote re-encode)."""
    fmt = fmt.lower()
    if fmt == "jpeg":
        fmt = "jpg"
    if fmt not in FORMATS:
        raise ValueError(f"Unsupported format: {fmt}")
    if arr.ndim != 3:
        raise ValueError(f"Expected HWC uint8 array, got shape {arr.shape}")

    h, w = int(arr.shape[0]), int(arr.shape[1])
    check_format_limits(fmt, w, h)

    if fmt == "jpg":
        arr = _flatten_rgba_for_jpeg(arr)

    write_meta = (not remove_metadata) and (prompt is not None or extra_pnginfo)

    # WebP/JPEG/AVIF + metadata: encode once via Pillow with Comfy EXIF object.
    # pyvips→rewrap re-encodes (often lossy) and historically corrupted large EXIF / unicode.
    if write_meta and fmt in ("jpg", "webp", "avif"):
        return _encode_pillow(
            arr,
            fmt=fmt,
            quality=quality,
            lossless=lossless,
            png_compress_level=png_compress_level,
            effort=effort,
            write_meta=True,
            prompt=prompt,
            extra_pnginfo=extra_pnginfo,
        )

    if HAS_PYVIPS:
        data = _encode_pyvips(
            arr,
            fmt=fmt,
            quality=quality,
            lossless=lossless,
            png_compress_level=png_compress_level,
            effort=effort,
            strip=not write_meta,
        )
    else:
        return _encode_pillow(
            arr,
            fmt=fmt,
            quality=quality,
            lossless=lossless,
            png_compress_level=png_compress_level,
            effort=effort,
            write_meta=write_meta,
            prompt=prompt,
            extra_pnginfo=extra_pnginfo,
        )

    if not write_meta:
        return data

    if fmt == "png":
        return inject_png_text_chunks(data, prompt, extra_pnginfo)

    # TIFF: keep pyvips bytes; workflow restore not native for TIFF anyway
    return data


def encode_image(
    image_tensor,
    *,
    fmt: str,
    quality: int = 90,
    lossless: bool = False,
    png_compress_level: int = 4,
    effort: int = 4,
    remove_metadata: bool = False,
    prompt: dict | None = None,
    extra_pnginfo: dict | None = None,
) -> bytes:
    arr = tensor_to_uint8_hwc(image_tensor)
    return encode_uint8_hwc(
        arr,
        fmt=fmt,
        quality=quality,
        lossless=lossless,
        png_compress_level=png_compress_level,
        effort=effort,
        remove_metadata=remove_metadata,
        prompt=prompt,
        extra_pnginfo=extra_pnginfo,
    )


def _encode_pyvips(
    arr: np.ndarray,
    *,
    fmt: str,
    quality: int,
    lossless: bool,
    png_compress_level: int,
    effort: int,
    strip: bool,
) -> bytes:
    import pyvips

    bands = arr.shape[2] if arr.ndim == 3 else 1
    height, width = arr.shape[0], arr.shape[1]
    flat = np.ascontiguousarray(arr)
    img = pyvips.Image.new_from_memory(flat.tobytes(), width, height, bands, "uchar")
    if bands == 4:
        img = img.copy(interpretation="srgb")
        img = img.copy()  # ensure alpha associated correctly
    elif bands == 3:
        img = img.copy(interpretation="srgb")

    suffix = {
        "png": ".png",
        "jpg": ".jpg",
        "webp": ".webp",
        "avif": ".avif",
        "tiff": ".tif",
    }[fmt]

    kwargs: dict[str, Any] = {"strip": strip}
    if fmt == "png":
        # libvips compression 0-9
        kwargs["compression"] = int(np.clip(png_compress_level, 0, 9))
    elif fmt == "jpg":
        kwargs["Q"] = int(np.clip(quality, 1, 100))
        kwargs["optimize_coding"] = True
    elif fmt == "webp":
        kwargs["Q"] = int(np.clip(quality, 1, 100))
        kwargs["lossless"] = bool(lossless)
        kwargs["effort"] = int(np.clip(effort, 0, 6))
    elif fmt == "avif":
        kwargs["Q"] = int(np.clip(quality, 1, 100))
        kwargs["lossless"] = bool(lossless)
        kwargs["effort"] = int(np.clip(effort, 0, 9))
    elif fmt == "tiff":
        kwargs["compression"] = "lzw"

    return img.write_to_buffer(suffix, **kwargs)


def _encode_pillow(
    arr: np.ndarray,
    *,
    fmt: str,
    quality: int,
    lossless: bool,
    png_compress_level: int,
    effort: int,
    write_meta: bool,
    prompt: dict | None,
    extra_pnginfo: dict | None,
) -> bytes:
    mode = {1: "L", 3: "RGB", 4: "RGBA"}.get(arr.shape[2], "RGB")
    if mode == "RGB" and arr.shape[2] >= 3:
        pil = Image.fromarray(arr[:, :, :3], "RGB")
    elif mode == "RGBA":
        pil = Image.fromarray(arr, "RGBA")
    else:
        pil = Image.fromarray(arr[:, :, 0], "L")

    buf = BytesIO()
    if fmt == "png":
        kwargs: dict[str, Any] = {"compress_level": int(np.clip(png_compress_level, 0, 9))}
        if write_meta:
            info = build_pnginfo(prompt, extra_pnginfo)
            if info is not None:
                kwargs["pnginfo"] = info
        pil.save(buf, format="PNG", **kwargs)
    elif fmt == "jpg":
        kwargs = {"quality": int(np.clip(quality, 1, 100)), "optimize": True, "subsampling": 0}
        if write_meta:
            from .metadata import build_comfy_exif

            kwargs["exif"] = build_comfy_exif(pil, prompt, extra_pnginfo)
        pil.save(buf, format="JPEG", **kwargs)
    elif fmt == "webp":
        kwargs = {
            "quality": int(np.clip(quality, 1, 100)),
            "lossless": bool(lossless),
            "method": int(np.clip(effort, 0, 6)),
        }
        if write_meta:
            from .metadata import build_comfy_exif

            kwargs["exif"] = build_comfy_exif(pil, prompt, extra_pnginfo)
        pil.save(buf, format="WEBP", **kwargs)
    elif fmt == "avif":
        kwargs = {
            "quality": int(np.clip(quality, 1, 100)),
        }
        # Pillow AVIF plugin may or may not exist
        try:
            if write_meta:
                from .metadata import build_comfy_exif

                kwargs["exif"] = build_comfy_exif(pil, prompt, extra_pnginfo)
            pil.save(buf, format="AVIF", **kwargs)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(
                "AVIF encode failed. Install pyvips[binary] (preferred) or pillow-avif-plugin."
            ) from exc
    elif fmt == "tiff":
        pil.save(buf, format="TIFF", compression="tiff_lzw")
    else:
        raise ValueError(fmt)
    return buf.getvalue()
