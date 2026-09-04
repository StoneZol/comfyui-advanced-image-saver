"""Advanced Image Saver — ComfyUI output node."""

from __future__ import annotations

import logging
import os
from typing import Any

import folder_paths
from comfy.cli_args import args

from .encode import FORMATS, encode_image, tensor_to_uint8_hwc
from .naming import apply_filename_pattern
from .session import IterateSession, put_session

logger = logging.getLogger("ais")


def _encode_kwargs(
    *,
    fmt: str,
    quality: int,
    lossless: bool,
    png_compress_level: int,
    effort: int,
    disable_meta: bool,
    meta_prompt,
    meta_extra,
) -> dict[str, Any]:
    return dict(
        fmt=fmt,
        quality=quality,
        lossless=lossless,
        png_compress_level=png_compress_level,
        effort=effort,
        remove_metadata=disable_meta,
        prompt=meta_prompt,
        extra_pnginfo=meta_extra,
    )


def _cache_session(
    *,
    uid: str,
    pixels,
    last_bytes: bytes | None,
    fmt: str,
    filename_pattern: str,
    quality: int,
    lossless: bool,
    png_compress_level: int,
    effort: int,
    disable_meta: bool,
    prompt,
    extra_pnginfo,
    width: int,
    height: int,
    scratch_path: str = "",
    scratch_filename: str = "",
    folder_type: str = "output",
) -> None:
    put_session(
        IterateSession(
            unique_id=uid,
            scratch_path=scratch_path,
            scratch_filename=scratch_filename,
            scratch_subfolder="",
            folder_type=folder_type,
            fmt=fmt,
            filename_pattern=filename_pattern,
            quality=quality,
            lossless=lossless,
            png_compress_level=png_compress_level,
            effort=effort,
            remove_metadata=disable_meta,
            prompt=prompt,
            extra_pnginfo=extra_pnginfo,
            width=width,
            height=height,
            last_bytes=last_bytes,
            pixels=pixels,
        )
    )


def _save_unique_outputs(
    images,
    *,
    filename_pattern: str,
    prompt: dict | None,
    width: int,
    height: int,
    fmt: str,
    enc_kwargs: dict[str, Any],
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    batch_size = len(images)
    output_dir = folder_paths.get_output_directory()

    for batch_index, image in enumerate(images):
        prefix = apply_filename_pattern(
            filename_pattern,
            prompt=prompt,
            width=width,
            height=height,
            counter=1,
            batch_index=batch_index,
            batch_size=batch_size,
            image_format=fmt,
        )
        full_output_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
            prefix, output_dir, width, height
        )
        filename = filename.replace("%batch_num%", str(batch_index))
        file = f"{filename}_{counter:05}_.{fmt}"
        abs_path = os.path.join(full_output_folder, file)

        data = encode_image(image, **enc_kwargs)
        with open(abs_path, "wb") as f:
            f.write(data)

        results.append(
            {
                "filename": file,
                "subfolder": subfolder,
                "type": "output",
            }
        )
    return results


class AdvancedImageSaver:
    RETURN_TYPES = ("IMAGE",)
    RETURN_NAMES = ("images",)
    FUNCTION = "save_images"
    OUTPUT_NODE = True
    CATEGORY = "image"
    DESCRIPTION = (
        "Save images as PNG/JPG/WebP/AVIF/TIFF with quality control, "
        "optional metadata, filename tokens, and iterate_mode (overwrite scratch + promote)."
    )

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE",),
                "filename_pattern": (
                    "STRING",
                    {
                        "default": "{date:%Y-%m-%d}/{seed}_ComfyUI",
                        "tooltip": "Tokens: {seed} {steps} {cfg} {sampler} {scheduler} {denoise} "
                        "{model} {width} {height} {date} {time} {counter} {batch} {format}. "
                        "Use / for subfolders. Click Info on the node for details.",
                    },
                ),
                "format": (list(FORMATS), {"default": "png"}),
                "quality": (
                    "INT",
                    {
                        "default": 100,
                        "min": 1,
                        "max": 100,
                        "tooltip": "JPEG / WebP / AVIF quality. Hidden for PNG/TIFF.",
                    },
                ),
                "lossless": (
                    "BOOLEAN",
                    {"default": True, "tooltip": "Lossless WebP/AVIF. Ignored for other formats."},
                ),
                "png_compress_level": (
                    "INT",
                    {"default": 4, "min": 0, "max": 9, "tooltip": "PNG zlib level (0=fast, 9=smallest)."},
                ),
                "effort": (
                    "INT",
                    {
                        "default": 4,
                        "min": 0,
                        "max": 9,
                        "tooltip": "Encoder CPU effort for WebP (0-6) / AVIF (0-9).",
                    },
                ),
                "remove_metadata": (
                    "BOOLEAN",
                    {
                        "default": False,
                        "tooltip": "Strip prompt/workflow metadata. Also respects --disable_metadata.",
                    },
                ),
                "iterate_mode": (
                    "BOOLEAN",
                    {
                        "default": False,
                        "tooltip": "ON: overwrite one scratch in temp/ (no output clutter); "
                        "use Save to Assets for keepers. "
                        "OFF: unique saves to output/; use Save New to re-encode. "
                        "Save New / Save to Assets only keep the last batch frame.",
                    },
                ),
            },
            "hidden": {
                "prompt": "PROMPT",
                "extra_pnginfo": "EXTRA_PNGINFO",
                "unique_id": "UNIQUE_ID",
            },
        }

    def save_images(
        self,
        images,
        filename_pattern: str = "{date:%Y-%m-%d}/{seed}_ComfyUI",
        format: str = "png",
        quality: int = 100,
        lossless: bool = True,
        png_compress_level: int = 4,
        effort: int = 4,
        remove_metadata: bool = False,
        iterate_mode: bool = False,
        prompt: dict | None = None,
        extra_pnginfo: dict | None = None,
        unique_id: str | None = None,
    ):
        fmt = (format or "png").lower()
        if fmt == "jpeg":
            fmt = "jpg"

        disable_meta = bool(remove_metadata or getattr(args, "disable_metadata", False))
        meta_prompt = None if disable_meta else prompt
        meta_extra = None if disable_meta else extra_pnginfo
        enc_kwargs = _encode_kwargs(
            fmt=fmt,
            quality=quality,
            lossless=lossless,
            png_compress_level=png_compress_level,
            effort=effort,
            disable_meta=disable_meta,
            meta_prompt=meta_prompt,
            meta_extra=meta_extra,
        )

        height = int(images[0].shape[0])
        width = int(images[0].shape[1])
        uid = str(unique_id or "0")

        if iterate_mode:
            base_dir = folder_paths.get_temp_directory()
            os.makedirs(base_dir, exist_ok=True)
            scratch_filename = f"AIS_iterate_{uid}.{fmt}"
            scratch_path = os.path.join(base_dir, scratch_filename)

            image = images[-1]
            pixels = tensor_to_uint8_hwc(image)
            data = encode_image(image, **enc_kwargs)
            with open(scratch_path, "wb") as f:
                f.write(data)

            _cache_session(
                uid=uid,
                pixels=pixels,
                last_bytes=data,
                fmt=fmt,
                filename_pattern=filename_pattern,
                quality=quality,
                lossless=lossless,
                png_compress_level=png_compress_level,
                effort=effort,
                disable_meta=disable_meta,
                prompt=prompt,
                extra_pnginfo=extra_pnginfo,
                width=width,
                height=height,
                scratch_path=scratch_path,
                scratch_filename=scratch_filename,
                folder_type="temp",
            )

            # No type=temp/output → Desktop won't spam Assets every run.
            # Preview via /ais/scratch; Save to Assets → /ais/promote (no re-gen).
            return {
                "ui": {
                    "images": [],
                    "ais_iterate": [{"unique_id": uid, "fmt": fmt}],
                },
                "result": (images,),
            }

        results = _save_unique_outputs(
            images,
            filename_pattern=filename_pattern,
            prompt=prompt,
            width=width,
            height=height,
            fmt=fmt,
            enc_kwargs=enc_kwargs,
        )
        # Cache last frame for Save New (re-encode without re-gen)
        _cache_session(
            uid=uid,
            pixels=tensor_to_uint8_hwc(images[-1]),
            last_bytes=None,
            fmt=fmt,
            filename_pattern=filename_pattern,
            quality=quality,
            lossless=lossless,
            png_compress_level=png_compress_level,
            effort=effort,
            disable_meta=disable_meta,
            prompt=prompt,
            extra_pnginfo=extra_pnginfo,
            width=width,
            height=height,
            folder_type="output",
        )
        return {"ui": {"images": results}, "result": (images,)}


NODE_CLASS_MAPPINGS = {
    "AdvancedImageSaver": AdvancedImageSaver,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "AdvancedImageSaver": "Advanced Image Saver",
}
