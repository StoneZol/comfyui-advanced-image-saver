"""Filename pattern tokens resolved from the live prompt graph."""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any

_TOKEN_RE = re.compile(r"\{([a-zA-Z0-9_]+)(?::([^}]*))?\}")

# widget name aliases → canonical token
_WIDGET_ALIASES: dict[str, tuple[str, ...]] = {
    "seed": ("seed", "noise_seed"),
    "steps": ("steps",),
    "cfg": ("cfg", "cfg_scale"),
    "sampler": ("sampler_name", "sampler"),
    "scheduler": ("scheduler",),
    "denoise": ("denoise",),
    "model": ("ckpt_name", "unet_name", "model_name"),
    "checkpoint": ("ckpt_name",),
}


def _sanitize_filename_part(value: str, max_len: int = 120) -> str:
    value = str(value).strip()
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", value)
    value = re.sub(r"\s+", " ", value)
    value = value.strip(" .")
    if len(value) > max_len:
        value = value[:max_len].rstrip(" ._")
    return value or "x"


def _walk_prompt_widgets(prompt: dict | None) -> dict[str, Any]:
    """Collect first-seen widget values from the prompt (API format)."""
    found: dict[str, Any] = {}
    if not isinstance(prompt, dict):
        return found

    for node in prompt.values():
        if not isinstance(node, dict):
            continue
        inputs = node.get("inputs")
        if not isinstance(inputs, dict):
            continue
        for key, value in inputs.items():
            if isinstance(value, (list, dict)):
                continue
            if key not in found:
                found[key] = value
    return found


def _resolve_token(
    name: str,
    fmt: str | None,
    *,
    widgets: dict[str, Any],
    width: int,
    height: int,
    counter: int,
    batch_index: int,
    batch_size: int,
    now: datetime,
    image_format: str = "",
) -> str:
    name_l = name.lower()

    if name_l in ("width", "w"):
        return str(width)
    if name_l in ("height", "h"):
        return str(height)
    if name_l == "counter":
        return f"{counter:05d}" if not fmt else format(counter, fmt)
    if name_l in ("batch_index", "batch_num"):
        return str(batch_index + 1)
    if name_l == "batch":
        return "" if batch_size <= 1 else f"{batch_index + 1}-of-{batch_size}"
    if name_l == "batch_size":
        return str(batch_size)
    if name_l == "date":
        return now.strftime(fmt or "%Y-%m-%d")
    if name_l == "time":
        return now.strftime(fmt or "%H%M%S")
    if name_l == "datetime":
        return now.strftime(fmt or "%Y%m%d-%H%M%S")
    if name_l in ("format", "fmt", "ext"):
        f = (image_format or "png").lower()
        if f == "jpeg":
            f = "jpg"
        return f

    aliases = _WIDGET_ALIASES.get(name_l, (name_l,))
    for alias in aliases:
        if alias in widgets:
            raw = widgets[alias]
            text = _sanitize_filename_part(raw)
            if fmt and isinstance(raw, (int, float)) and not isinstance(raw, bool):
                try:
                    return format(raw, fmt)
                except (ValueError, TypeError):
                    return text
            return text

    return "unknown"


def apply_filename_pattern(
    pattern: str,
    *,
    prompt: dict | None = None,
    width: int = 0,
    height: int = 0,
    counter: int = 1,
    batch_index: int = 0,
    batch_size: int = 1,
    now: datetime | None = None,
    image_format: str = "",
) -> str:
    """
    Expand `{seed}`, `{steps}`, `{date:%Y-%m-%d}`, `{format}`, etc.

    Unknown tokens become `unknown`. Result is a path-ish prefix
    (may contain `/` for subfolders); caller should still run it through
    Comfy's get_save_image_path for counter collision handling when needed.
    """
    if not pattern:
        pattern = "ComfyUI"

    widgets = _walk_prompt_widgets(prompt)
    now = now or datetime.now()

    def repl(match: re.Match[str]) -> str:
        return _resolve_token(
            match.group(1),
            match.group(2),
            widgets=widgets,
            width=width,
            height=height,
            counter=counter,
            batch_index=batch_index,
            batch_size=batch_size,
            now=now,
            image_format=image_format,
        )

    expanded = _TOKEN_RE.sub(repl, pattern)
    # Keep subfolder slashes; sanitize each segment.
    parts = expanded.replace("\\", "/").split("/")
    clean = [_sanitize_filename_part(p, max_len=180) for p in parts if p != ""]
    return "/".join(clean) if clean else "ComfyUI"
