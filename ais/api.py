"""HTTP routes: iterate scratch preview + promote to output/Assets (no re-gen)."""

from __future__ import annotations

import logging
import os
import platform
import sqlite3
import subprocess
import time
import uuid
from typing import Any

import folder_paths
from aiohttp import web
from comfy.cli_args import args
from server import PromptServer

from .encode import FORMATS, encode_uint8_hwc
from .naming import apply_filename_pattern
from .patterns import delete_pattern, list_patterns, save_pattern
from .session import get_session

logger = logging.getLogger("ais")

API_PREFIX = "/ais"

def _owner_id(request: web.Request) -> str:
    try:
        um = getattr(PromptServer.instance, "user_manager", None)
        if um is None:
            return ""
        return um.get_request_user_id(request) or ""
    except Exception:  # noqa: BLE001
        return ""


def _open_in_file_manager(folder: str) -> None:
    """Open a directory in the OS file manager (Explorer / Finder / xdg-open)."""
    folder = os.path.abspath(folder)
    os.makedirs(folder, exist_ok=True)
    system = platform.system()
    if system == "Windows":
        _open_folder_windows(folder)
    elif system == "Darwin":
        subprocess.Popen(["open", folder], close_fds=True)
    else:
        subprocess.Popen(["xdg-open", folder], close_fds=True)


def _open_folder_windows(folder: str) -> None:
    """
    Open Explorer and try to bring it to the foreground.

    os.startfile from the Comfy server often leaves Explorer behind the Desktop
    Electron window; ShellExecute + focus restore fixes that in most cases.
    """
    import ctypes
    import time

    folder = os.path.normpath(folder)

    try:
        # show_cmd=1 → SW_SHOWNORMAL (Python 3.10+)
        os.startfile(folder, operation="explore", show_cmd=1)  # type: ignore[call-arg]
    except TypeError:
        try:
            os.startfile(folder, "explore")  # type: ignore[call-arg]
        except Exception:  # noqa: BLE001
            os.startfile(folder)  # type: ignore[attr-defined]
    except Exception:  # noqa: BLE001
        # ShellExecuteW with SW_SHOWNORMAL
        SW_SHOWNORMAL = 1
        rc = int(
            ctypes.windll.shell32.ShellExecuteW(  # type: ignore[attr-defined]
                None, "explore", folder, None, None, SW_SHOWNORMAL
            )
        )
        if rc <= 32:
            subprocess.Popen(
                ["cmd", "/c", "start", "", folder],
                close_fds=True,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

    try:
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
    except Exception:  # noqa: BLE001
        pass

    # Brief wait so the new Explorer window exists, then raise it
    time.sleep(0.35)
    _focus_explorer_window(folder)


def _focus_explorer_window(folder: str) -> None:
    """Restore + foreground the Explorer window that shows this folder."""
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    folder_name = os.path.basename(folder.rstrip("\\/")) or folder
    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    matches: list[int] = []

    @EnumWindowsProc
    def _enum(hwnd, _lparam):  # noqa: ANN001
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        title_buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title_buf, length + 1)
        if folder_name.lower() not in title_buf.value.lower():
            return True
        class_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(hwnd, class_buf, 256)
        if class_buf.value in ("CabinetWClass", "ExploreWClass"):
            matches.append(int(hwnd))
        return True

    try:
        user32.EnumWindows(_enum, 0)
    except Exception:  # noqa: BLE001
        return
    if not matches:
        return

    hwnd = matches[0]
    SW_RESTORE = 9
    user32.ShowWindow(hwnd, SW_RESTORE)

    fg = user32.GetForegroundWindow()
    fg_tid = user32.GetWindowThreadProcessId(fg, None)
    cur_tid = kernel32.GetCurrentThreadId()
    target_tid = user32.GetWindowThreadProcessId(hwnd, None)

    attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
    attached_tg = bool(user32.AttachThreadInput(cur_tid, target_tid, True))
    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        try:
            user32.SetActiveWindow(hwnd)
        except Exception:  # noqa: BLE001
            pass
    finally:
        if attached_tg:
            user32.AttachThreadInput(cur_tid, target_tid, False)
        if attached_fg:
            user32.AttachThreadInput(cur_tid, fg_tid, False)


def _resolve_output_folder(
    *,
    filename_pattern: str,
    prompt: dict | None,
    width: int,
    height: int,
    image_format: str = "png",
) -> str:
    """Folder where the next unique save would land (pattern subfolders included)."""
    prefix = apply_filename_pattern(
        filename_pattern,
        prompt=prompt,
        width=width or 64,
        height=height or 64,
        counter=1,
        batch_index=0,
        batch_size=1,
        image_format=image_format,
    )
    output_dir = folder_paths.get_output_directory()
    full_output_folder, _, _, _, _ = folder_paths.get_save_image_path(
        prefix, output_dir, width or 64, height or 64
    )
    return full_output_folder


def _register_output(abs_path: str, job_id: str, *, owner_id: str = "") -> dict[str, Any]:
    """Register a saved file as a job output in ComfyUI's asset database."""
    abs_path = os.path.abspath(abs_path)
    if not os.path.isfile(abs_path):
        return {"ok": False, "error": "file missing"}

    try:
        try:
            from app.assets.services.ingest import register_executed_output
        except ImportError:
            register_executed_output = None

        if register_executed_output is not None:
            result = register_executed_output(abs_path, job_id=job_id)
            if result is None:
                return {"ok": False, "error": "output registration failed"}
            return {"ok": True, "asset_id": result.id}

        # Older ComfyUI versions only support registering existing files.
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
        logger.exception("AIS output registration failed for %s", abs_path)
        return {"ok": False, "error": str(exc)}


def _inject_history_job(job_id: str, node_id: str, image: dict[str, Any]) -> dict[str, Any]:
    """
    Assets sidebar history is fed by /jobs ← prompt history.
    Insert a completed job so the UI can show the promoted image.
    """
    now_ms = int(time.time() * 1000)
    item = {
        "prompt": (0, job_id, {}, {"create_time": now_ms}, [node_id], {}),
        "outputs": {node_id: {"images": [image]}},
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


def _notify_assets_refresh() -> None:
    """Trigger the queue status event that refreshes ComfyUI's output list."""
    try:
        PromptServer.instance.queue_updated()
    except Exception:  # noqa: BLE001
        logger.exception("AIS UI notify failed")


def _register_routes() -> None:
    routes = PromptServer.instance.routes
    if getattr(PromptServer.instance, "_ais_routes_registered", False):
        return

    @routes.get(f"{API_PREFIX}/patterns")
    async def get_patterns(request: web.Request) -> web.Response:
        try:
            return web.json_response({"patterns": list_patterns()})
        except Exception:  # noqa: BLE001
            logger.exception("AIS failed to list naming patterns")
            return web.json_response({"error": "could not load patterns"}, status=500)

    async def write_pattern(request: web.Request, pattern_id: int | None = None) -> web.Response:
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return web.json_response({"error": "invalid json"}, status=400)
        name = body.get("name") if isinstance(body, dict) else None
        pattern = body.get("pattern") if isinstance(body, dict) else None
        if not isinstance(name, str) or not isinstance(pattern, str):
            return web.json_response({"error": "name and pattern are required"}, status=400)
        name, pattern = name.strip(), pattern.strip()
        if not name or not pattern or len(name) > 120 or len(pattern) > 1024:
            return web.json_response({"error": "invalid name or pattern length"}, status=400)
        try:
            saved = save_pattern(name, pattern, pattern_id)
        except sqlite3.IntegrityError:
            return web.json_response({"error": "a pattern with this name already exists"}, status=409)
        except Exception:  # noqa: BLE001
            logger.exception("AIS failed to save naming pattern")
            return web.json_response({"error": "could not save pattern"}, status=500)
        if saved is None:
            return web.json_response({"error": "pattern not found"}, status=404)
        return web.json_response({"pattern": saved})

    @routes.post(f"{API_PREFIX}/patterns")
    async def create_pattern(request: web.Request) -> web.Response:
        return await write_pattern(request)

    @routes.put(f"{API_PREFIX}/patterns/{{pattern_id:\\d+}}")
    async def update_pattern(request: web.Request) -> web.Response:
        return await write_pattern(request, int(request.match_info["pattern_id"]))

    @routes.delete(f"{API_PREFIX}/patterns/{{pattern_id:\\d+}}")
    async def remove_pattern(request: web.Request) -> web.Response:
        try:
            deleted = delete_pattern(int(request.match_info["pattern_id"]))
        except Exception:  # noqa: BLE001
            logger.exception("AIS failed to delete naming pattern")
            return web.json_response({"error": "could not delete pattern"}, status=500)
        if not deleted:
            return web.json_response({"error": "pattern not found"}, status=404)
        return web.json_response({"ok": True})

    @routes.get(f"{API_PREFIX}/scratch")
    async def scratch(request: web.Request) -> web.Response:
        unique_id = str(request.rel_url.query.get("unique_id", "")).strip()
        if not unique_id:
            return web.Response(status=400, text="unique_id required")
        session = get_session(unique_id)
        preview_id = request.rel_url.query.get("preview_id")
        if session is None:
            return web.Response(status=404, text="preview expired")
        if preview_id == session.preview_id:
            data = session.last_bytes
        elif preview_id == session.previous_preview_id:
            data = session.previous_bytes
        else:
            data = None
        if data is None:
            return web.Response(status=404, text="preview expired")
        return web.Response(
            body=data,
            content_type="image/png",
            headers={"Cache-Control": "no-store"},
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

        preview_id = body.get("preview_id")
        if preview_id is not None and preview_id != session.preview_id:
            return web.json_response({"ok": False, "error": "preview expired; run the node again"}, status=409)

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
            image_format=fmt,
        )
        output_dir = folder_paths.get_output_directory()
        full_output_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
            prefix, output_dir, session.width or 64, session.height or 64
        )
        file = f"{filename}_{counter:05}_.{fmt}"
        abs_path = os.path.join(full_output_folder, file)
        with open(abs_path, "wb") as f:
            f.write(data)

        job_id = str(uuid.uuid4())
        ingest = _register_output(abs_path, job_id, owner_id=_owner_id(request))
        image = {"filename": file, "subfolder": subfolder, "type": "output"}
        if ingest.get("asset_id"):
            image["id"] = ingest["asset_id"]
        history = _inject_history_job(job_id, unique_id, image)
        _notify_assets_refresh()

        return web.json_response(
            {
                "ok": True,
                "filename": file,
                "subfolder": subfolder,
                "type": "output",
                "format": fmt,
                "abs_path": abs_path,
                "ingested": bool(ingest.get("ok")),
                "job_id": job_id if history.get("ok") else None,
                "ingest_error": ingest.get("error"),
            }
        )

    @routes.post(f"{API_PREFIX}/open_output")
    async def open_output(request: web.Request) -> web.Response:
        """Open Explorer/Finder at the folder where saves from this pattern land."""
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}

        unique_id = str(body.get("unique_id", "")).strip()
        session = get_session(unique_id) if unique_id else None

        filename_pattern = str(
            body.get("filename_pattern")
            or (session.filename_pattern if session else "")
            or "{date:%Y-%m-%d}/{seed}_ComfyUI"
        )
        prompt = session.prompt if session else None
        width = int(session.width) if session and session.width else 64
        height = int(session.height) if session and session.height else 64
        image_format = str(
            body.get("format") or (session.fmt if session else "") or "png"
        ).lower()

        try:
            folder = _resolve_output_folder(
                filename_pattern=filename_pattern,
                prompt=prompt,
                width=width,
                height=height,
                image_format=image_format,
            )
            os.makedirs(folder, exist_ok=True)
            # Client (Comfy Desktop electronAPI.openPath) can open in foreground;
            # only open from the server when asked.
            do_open = body.get("open", True)
            if do_open is not False and do_open != 0 and str(do_open).lower() not in ("false", "0", "no"):
                _open_in_file_manager(folder)
        except Exception as exc:  # noqa: BLE001
            logger.exception("AIS open_output failed")
            return web.json_response({"ok": False, "error": str(exc)}, status=500)

        return web.json_response({"ok": True, "folder": folder})

    PromptServer.instance._ais_routes_registered = True
    logger.info("AIS routes: %s/scratch, %s/promote, %s/open_output", API_PREFIX, API_PREFIX, API_PREFIX)


try:
    _register_routes()
except Exception:  # noqa: BLE001
    logger.exception("AIS route registration failed")
