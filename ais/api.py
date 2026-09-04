"""HTTP routes: iterate scratch preview + promote to output/Assets (no re-gen)."""

from __future__ import annotations

import logging
import os
import time
import uuid
from typing import Any

import folder_paths
from aiohttp import web
from comfy.cli_args import args
from server import PromptServer

from .encode import FORMATS, encode_uint8_hwc
from .naming import apply_filename_pattern
from .session import get_session

logger = logging.getLogger("ais")

API_PREFIX = "/ais"

_MIME = {
    "png": "image/png",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "webp": "image/webp",
    "avif": "image/avif",
    "tiff": "image/tiff",
    "tif": "image/tiff",
}


def _owner_id(request: web.Request) -> str:
    try:
        um = getattr(PromptServer.instance, "user_manager", None)
        if um is None:
            return ""
        return um.get_request_user_id(request) or ""
    except Exception:  # noqa: BLE001
        return ""


def _register_in_place(abs_path: str, *, owner_id: str = "") -> dict[str, Any]:
    """Hash + register file in-place (Comfy Desktop assets DB)."""
    abs_path = os.path.abspath(abs_path)
    if not os.path.isfile(abs_path):
        return {"ok": False, "error": "file missing"}

    try:
        from app.assets.services.ingest import register_file_in_place

        result = register_file_in_place(
            abs_path=abs_path,
            name=os.path.basename(abs_path),
            tags=["output"],
            owner_id=owner_id or "",
        )
        ref = result.ref
        asset = result.asset
        return {
            "ok": True,
            "created_new": bool(result.created_new),
            "reference_id": ref.id,
            "asset_hash": asset.hash,
            "tags": list(result.tags or []),
        }
    except Exception as exc:  # noqa: BLE001
        logger.exception("AIS register_file_in_place failed for %s", abs_path)
        return {"ok": False, "error": str(exc)}


def _inject_history_job(node_id: str, file: str, subfolder: str) -> dict[str, Any]:
    """
    Assets sidebar history is fed by /jobs ← prompt history.
    Insert a completed job so the UI can show the promoted image.
    """
    job_id = str(uuid.uuid4())
    now_ms = int(time.time() * 1000)
    item = {
        "prompt": (0, job_id, {}, {"create_time": now_ms}, []),
        "outputs": {
            str(node_id): {
                "images": [
                    {
                        "filename": file,
                        "subfolder": subfolder or "",
                        "type": "output",
                    }
                ]
            }
        },
        "status": {
            "status_str": "success",
            "completed": True,
            "messages": [
                ["execution_start", {"prompt_id": job_id, "timestamp": now_ms}],
                ["execution_success", {"prompt_id": job_id, "timestamp": now_ms}],
            ],
        },
    }

    pq = PromptServer.instance.prompt_queue
    try:
        with pq.mutex:
            if len(pq.history) > 10000:
                pq.history.pop(next(iter(pq.history)))
            pq.history[job_id] = item
        return {"ok": True, "job_id": job_id}
    except Exception as exc:  # noqa: BLE001
        logger.exception("AIS history inject failed")
        return {"ok": False, "error": str(exc)}


def _notify_assets_refresh(node_id: str, file: str, subfolder: str, job_id: str | None) -> None:
    """Fire events GraphView listens to → assetsStore.updateHistory()."""
    try:
        if job_id:
            PromptServer.instance.send_sync(
                "execution_success",
                {"prompt_id": job_id, "timestamp": int(time.time() * 1000)},
            )
        PromptServer.instance.send_sync(
            "executed",
            {
                "node": str(node_id),
                "display_node": str(node_id),
                "prompt_id": job_id,
                "output": {
                    "images": [
                        {
                            "filename": file,
                            "subfolder": subfolder or "",
                            "type": "output",
                        }
                    ]
                },
            },
        )
    except Exception:  # noqa: BLE001
        logger.exception("AIS UI notify failed")


def _scratch_bytes(unique_id: str) -> tuple[bytes, str] | None:
    session = get_session(unique_id)
    if session is not None:
        if session.last_bytes:
            return session.last_bytes, _MIME.get(session.fmt, "application/octet-stream")
        if session.scratch_path and os.path.isfile(session.scratch_path):
            with open(session.scratch_path, "rb") as f:
                return f.read(), _MIME.get(session.fmt, "application/octet-stream")

    temp = folder_paths.get_temp_directory()
    for ext, mime in _MIME.items():
        path = os.path.join(temp, f"AIS_iterate_{unique_id}.{ext}")
        if os.path.isfile(path):
            with open(path, "rb") as f:
                return f.read(), mime
    return None


def _register_routes() -> None:
    routes = PromptServer.instance.routes
    if getattr(PromptServer.instance, "_ais_routes_registered", False):
        return

    @routes.get(f"{API_PREFIX}/scratch")
    async def scratch(request: web.Request) -> web.Response:
        unique_id = str(request.rel_url.query.get("unique_id", "")).strip()
        if not unique_id:
            return web.Response(status=400, text="unique_id required")
        found = _scratch_bytes(unique_id)
        if found is None:
            return web.Response(status=404, text="no scratch")
        data, mime = found
        return web.Response(
            body=data,
            content_type=mime,
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": f'inline; filename="AIS_iterate_{unique_id}"',
            },
        )

    @routes.post(f"{API_PREFIX}/promote")
    async def promote(request: web.Request) -> web.Response:
        """Re-encode cached pixels with current node settings → output/Assets. No re-gen."""
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return web.json_response({"ok": False, "error": "invalid json"}, status=400)

        unique_id = str(body.get("unique_id", "")).strip()
        if not unique_id:
            return web.json_response({"ok": False, "error": "unique_id required"}, status=400)

        session = get_session(unique_id)
        if session is None or session.pixels is None:
            return web.json_response(
                {
                    "ok": False,
                    "error": "no cached pixels; run the graph once first",
                },
                status=404,
            )

        fmt = str(body.get("format", session.fmt) or session.fmt).lower()
        if fmt == "jpeg":
            fmt = "jpg"
        if fmt not in FORMATS:
            return web.json_response({"ok": False, "error": f"unsupported format: {fmt}"}, status=400)

        try:
            quality = int(body.get("quality", session.quality))
            png_compress_level = int(body.get("png_compress_level", session.png_compress_level))
            effort = int(body.get("effort", session.effort))
        except (TypeError, ValueError):
            return web.json_response({"ok": False, "error": "invalid encode settings"}, status=400)

        lossless = bool(body.get("lossless", session.lossless))
        remove_metadata = bool(body.get("remove_metadata", session.remove_metadata))
        disable_meta = bool(remove_metadata or getattr(args, "disable_metadata", False))
        filename_pattern = str(body.get("filename_pattern", session.filename_pattern) or session.filename_pattern)

        meta_prompt = None if disable_meta else session.prompt
        meta_extra = None if disable_meta else session.extra_pnginfo

        try:
            data = encode_uint8_hwc(
                session.pixels,
                fmt=fmt,
                quality=quality,
                lossless=lossless,
                png_compress_level=png_compress_level,
                effort=effort,
                remove_metadata=disable_meta,
                prompt=meta_prompt,
                extra_pnginfo=meta_extra,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("AIS promote encode failed")
            return web.json_response({"ok": False, "error": str(exc)}, status=400)

        prefix = apply_filename_pattern(
            filename_pattern,
            prompt=session.prompt,
            width=session.width,
            height=session.height,
            counter=1,
            batch_index=0,
            batch_size=1,
        )
        output_dir = folder_paths.get_output_directory()
        full_output_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
            prefix, output_dir, session.width or 64, session.height or 64
        )
        file = f"{filename}_{counter:05}_.{fmt}"
        abs_path = os.path.join(full_output_folder, file)
        with open(abs_path, "wb") as f:
            f.write(data)

        ingest = _register_in_place(abs_path, owner_id=_owner_id(request))
        history = _inject_history_job(unique_id, file, subfolder)
        job_id = history.get("job_id") if history.get("ok") else None
        _notify_assets_refresh(unique_id, file, subfolder, job_id)

        return web.json_response(
            {
                "ok": True,
                "filename": file,
                "subfolder": subfolder,
                "type": "output",
                "format": fmt,
                "abs_path": abs_path,
                "ingested": bool(ingest.get("ok")),
                "job_id": job_id,
            }
        )

    PromptServer.instance._ais_routes_registered = True
    logger.info("AIS routes: %s/scratch, %s/promote", API_PREFIX, API_PREFIX)


try:
    _register_routes()
except Exception:  # noqa: BLE001
    logger.exception("AIS route registration failed")
