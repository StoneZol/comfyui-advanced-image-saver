"""Comfy-native metadata writers (PNG tEXt + WebP/JPEG/AVIF EXIF)."""

from __future__ import annotations

import json
import struct
from io import BytesIO
from typing import Any

from PIL import Image
from PIL.PngImagePlugin import PngInfo


def _json_dumps(value: Any) -> str:
    # Match Comfy core: default ensure_ascii=True so EXIF ASCII / PNG tEXt stay 7-bit safe.
    # ensure_ascii=False + non-ASCII LoRA names corrupts WebP EXIF and breaks DnD restore.
    return json.dumps(value, separators=(",", ":"), ensure_ascii=True)


def build_pnginfo(prompt: dict | None, extra_pnginfo: dict | None) -> PngInfo | None:
    meta = PngInfo()
    has = False
    if prompt is not None:
        meta.add_text("prompt", _json_dumps(prompt))
        has = True
    if extra_pnginfo:
        for key, value in extra_pnginfo.items():
            meta.add_text(str(key), _json_dumps(value))
            has = True
    return meta if has else None


def build_comfy_exif(pil_img: Image.Image, prompt: dict | None, extra_pnginfo: dict | None):
    """
    Match Comfy ImageSaveHelper._create_webp_metadata so native DnD works:
      0x0110 Model = prompt:{json}
      0x010F Make  = workflow:{json} (then decrement for more keys)

    Returns a Pillow Exif object (pass directly to Image.save(exif=...)), not bytes.
    """
    exif = pil_img.getexif()
    if prompt is not None:
        exif[0x0110] = f"prompt:{_json_dumps(prompt)}"
    if extra_pnginfo:
        tag = 0x010F
        for key, value in extra_pnginfo.items():
            exif[tag] = f"{key}:{_json_dumps(value)}"
            tag -= 1
    return exif


def inject_png_text_chunks(png_bytes: bytes, prompt: dict | None, extra_pnginfo: dict | None) -> bytes:
    """Insert tEXt chunks after IHDR (same idea as core SaveImageAdvanced)."""
    if len(png_bytes) < 8 or png_bytes[:8] != b"\x89PNG\r\n\x1a\n":
        return png_bytes

    entries: list[tuple[str, str]] = []
    if prompt is not None:
        entries.append(("prompt", _json_dumps(prompt)))
    if extra_pnginfo:
        for key, value in extra_pnginfo.items():
            entries.append((str(key), _json_dumps(value)))
    if not entries:
        return png_bytes

    def make_text_chunk(key: str, value: str) -> bytes:
        # JSON is ASCII-escaped → latin-1 safe (Comfy tEXt convention)
        data = key.encode("latin-1", "replace") + b"\0" + value.encode("latin-1", "strict")
        return struct.pack(">I", len(data)) + b"tEXt" + data + struct.pack(">I", _crc32(b"tEXt" + data))

    out = bytearray(png_bytes[:8])
    offset = 8
    inserted = False
    while offset + 8 <= len(png_bytes):
        length = struct.unpack(">I", png_bytes[offset : offset + 4])[0]
        chunk_type = png_bytes[offset + 4 : offset + 8]
        chunk_end = offset + 12 + length
        if chunk_end > len(png_bytes):
            break
        out.extend(png_bytes[offset:chunk_end])
        offset = chunk_end
        if chunk_type == b"IHDR" and not inserted:
            for key, value in entries:
                out.extend(make_text_chunk(key, value))
            inserted = True
        if chunk_type == b"IEND":
            break
    if not inserted:
        return png_bytes
    return bytes(out)


def _crc32(data: bytes) -> int:
    import zlib

    return zlib.crc32(data) & 0xFFFFFFFF


def rewrap_with_exif(
    image_bytes: bytes,
    fmt: str,
    prompt: dict | None,
    extra_pnginfo: dict | None,
    *,
    quality: int = 95,
    lossless: bool = False,
    effort: int = 4,
) -> bytes:
    """Open encoded bytes with Pillow and rewrite with Comfy EXIF (fallback path)."""
    img = Image.open(BytesIO(image_bytes))
    img.load()
    exif = build_comfy_exif(img, prompt, extra_pnginfo)
    buf = BytesIO()
    save_fmt = {"jpg": "JPEG", "jpeg": "JPEG", "webp": "WEBP", "avif": "AVIF"}.get(fmt.lower(), fmt.upper())
    kwargs: dict[str, Any] = {"exif": exif}
    if save_fmt == "JPEG":
        kwargs["quality"] = int(quality)
        kwargs["subsampling"] = 0
        kwargs["optimize"] = True
    elif save_fmt == "WEBP":
        kwargs["quality"] = int(quality)
        kwargs["lossless"] = bool(lossless)
        kwargs["method"] = int(max(0, min(6, effort)))
    elif save_fmt == "AVIF":
        kwargs["quality"] = int(quality)
    img.save(buf, format=save_fmt, **kwargs)
    return buf.getvalue()
