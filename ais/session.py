"""In-memory state for iterate_mode scratch + promote-to-unique."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class IterateSession:
    unique_id: str
    scratch_path: str
    scratch_filename: str
    scratch_subfolder: str
    folder_type: str  # "temp" | "output"
    fmt: str
    filename_pattern: str
    quality: int
    lossless: bool
    png_compress_level: int
    effort: int
    remove_metadata: bool
    prompt: dict | None = None
    extra_pnginfo: dict | None = None
    width: int = 0
    height: int = 0
    # last encoded bytes for /ais/scratch preview
    last_bytes: bytes | None = field(default=None, repr=False)
    # uint8 HWC pixels so promote can re-encode with different format/meta
    pixels: np.ndarray | None = field(default=None, repr=False)


_SESSIONS: dict[str, IterateSession] = {}


def put_session(session: IterateSession) -> None:
    _SESSIONS[str(session.unique_id)] = session


def get_session(unique_id: str) -> IterateSession | None:
    return _SESSIONS.get(str(unique_id))


def clear_session(unique_id: str) -> None:
    _SESSIONS.pop(str(unique_id), None)
