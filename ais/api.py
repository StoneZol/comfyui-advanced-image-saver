"""HTTP routes: scratch preview + promote iterate → unique output (+ assets)."""

from __future__ import annotations

import logging
import os
import traceback
from typing import Any

import folder_paths
from aiohttp import web
from server import PromptServer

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


def _log(msg: str, *args: Any, level: str = "info") -> None:
    """Always visible in Comfy console (print + logger)."""
    text = msg if not args else msg % args
    line = f"[AIS] {text}"
    print(line, flush=True)
    getattr(logger, level, logger.info)(line)


def _owner_id(request: web.Request) -> str:
    try:
        um = getattr(PromptServer.instance, "user_manager", None)
        if um is None:
            _log("owner_id: user_manager is None → ''")
            return ""
        oid = um.get_request_user_id(request) or ""
        _log("owner_id=%r", oid)
        return oid
    except Exception as exc:  # noqa: BLE001
        _log("owner_id lookup failed: %s", exc, level="warning")
        return ""


def _probe_assets_env() -> dict[str, Any]:
    """Collect diagnostics about whether Assets DB is usable."""
    info: dict[str, Any] = {}
    try:
        from comfy.cli_args import args

        info["enable_assets_flag"] = bool(getattr(args, "enable_assets", False))
    except Exception as exc:  # noqa: BLE001
        info["enable_assets_flag"] = f"error: {exc}"

    try:
        from app.database.db import can_create_session, dependencies_available

        info["db_dependencies"] = bool(dependencies_available())
        info["can_create_session"] = bool(can_create_session())
    except Exception as exc:  # noqa: BLE001
        info["db"] = f"error: {exc}"

    try:
        from app.assets.seeder import asset_seeder

        info["seeder_disabled"] = bool(asset_seeder.is_disabled())
    except Exception as exc:  # noqa: BLE001
        info["seeder"] = f"error: {exc}"

    try:
        from app.assets.api import routes as asset_routes

        info["assets_api_enabled"] = bool(getattr(asset_routes, "_ASSETS_ENABLED", None))
    except Exception as exc:  # noqa: BLE001
        info["assets_api"] = f"error: {exc}"

    return info


def _register_in_place(abs_path: str, *, owner_id: str = "") -> dict[str, Any]:
    """Hash + register file where it already sits (no move, no re-queue)."""
    abs_path = os.path.abspath(abs_path)
    _log("register_in_place start path=%s exists=%s size=%s owner=%r",
         abs_path,
         os.path.isfile(abs_path),
         os.path.getsize(abs_path) if os.path.isfile(abs_path) else None,
         owner_id)

    if not os.path.isfile(abs_path):
        return {"ok": False, "error": "file missing"}

    env = _probe_assets_env()
    _log("assets env: %s", env)

    try:
        from app.assets.services.ingest import register_file_in_place
        _log("imported register_file_in_place OK")
    except Exception as exc:  # noqa: BLE001
        _log("import register_file_in_place FAILED: %s\n%s", exc, traceback.format_exc(), level="error")
        return {"ok": False, "error": f"import: {exc}", "env": env}

    name = os.path.basename(abs_path)
    try:
        # Also log path tags Comfy would derive
        try:
            from app.assets.services.path_utils import get_name_and_tags_from_asset_path

            derived_name, path_tags = get_name_and_tags_from_asset_path(abs_path)
            _log("path_tags name=%r tags=%s", derived_name, path_tags)
        except Exception as exc:  # noqa: BLE001
            _log("get_name_and_tags_from_asset_path failed: %s", exc, level="warning")

        result = register_file_in_place(
            abs_path=abs_path,
            name=name,
            tags=["output"],
            owner_id=owner_id or "",
        )
        ref = getattr(result, "ref", None)
        asset = getattr(result, "asset", None)
        out = {
            "ok": True,
            "created_new": bool(getattr(result, "created_new", False)),
            "reference_id": getattr(ref, "id", None) if ref else None,
            "asset_hash": getattr(asset, "hash", None) if asset else None,
            "tags": list(getattr(result, "tags", []) or []),
            "file_path": getattr(ref, "file_path", None) if ref else None,
            "env": env,
        }
        _log("register_file_in_place OK → %s", out)

        # Verify row is readable back from DB
        try:
            from app.assets.services import list_assets_page

            page = list_assets_page(
                owner_id=owner_id or "",
                include_tags=["output"],
                limit=5,
                offset=0,
            )
            recent = []
            for item in getattr(page, "items", []) or []:
                r = getattr(item, "ref", None)
                recent.append(
                    {
                        "id": getattr(r, "id", None),
                        "name": getattr(r, "name", None),
                        "file_path": getattr(r, "file_path", None),
                    }
                )
            _log(
                "list_assets_page(include_tags=output) total=%s recent=%s",
                getattr(page, "total", None),
                recent,
            )
            out["list_total"] = getattr(page, "total", None)
            out["list_recent"] = recent
        except Exception as exc:  # noqa: BLE001
            _log("list_assets_page verify failed: %s\n%s", exc, traceback.format_exc(), level="warning")
            out["list_error"] = str(exc)

        return out
    except Exception as exc:  # noqa: BLE001
        _log("register_file_in_place FAILED: %s\n%s", abs_path, traceback.format_exc(), level="error")
        return {"ok": False, "error": str(exc), "env": env}


def _inject_history_job(node_id: str, file: str, subfolder: str) -> dict[str, Any]:
    """
    Desktop Assets sidebar (history/output) is fed by /jobs ← prompt history,
    NOT by list_assets_page. So after promote we must insert a tiny completed
    history item, then fire execution_success so the UI calls updateHistory().
    """
    import time
    import uuid

    job_id = str(uuid.uuid4())
    now_ms = int(time.time() * 1000)
    outputs = {
        str(node_id): {
            "images": [
                {
                    "filename": file,
                    "subfolder": subfolder or "",
                    "type": "output",
                }
            ]
        }
    }
    item = {
        "prompt": (
            0,
            job_id,
            {},
            {"create_time": now_ms},
            [],
        ),
        "outputs": outputs,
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
            # Same eviction policy as PromptQueue.task_done
            if len(pq.history) > 10000:
                pq.history.pop(next(iter(pq.history)))
            pq.history[job_id] = item
        _log("injected history job_id=%s node=%s file=%s", job_id, node_id, file)
        return {"ok": True, "job_id": job_id}
    except Exception as exc:  # noqa: BLE001
        _log("history inject FAILED: %s\n%s", exc, traceback.format_exc(), level="error")
        return {"ok": False, "error": str(exc)}


def _notify_ui(node_id: str, file: str, subfolder: str, ingest: dict[str, Any], job_id: str | None) -> None:
    try:
        # Nudge node preview (optional)
        PromptServer.instance.send_sync(
            "executed",
            {
                "node": str(node_id),
                "display_node": str(node_id),
                "output": {
                    "images": [
                        {
                            "filename": file,
                            "subfolder": subfolder or "",
                            "type": "output",
                        }
                    ]
                },
                "prompt_id": job_id,
            },
        )
        # This is what GraphView listens for → assetsStore.updateHistory()
        if job_id:
            PromptServer.instance.send_sync(
                "execution_success",
                {"prompt_id": job_id, "timestamp": int(__import__("time").time() * 1000)},
            )
        PromptServer.instance.send_sync(
            "ais.asset_promoted",
            {
                "node": str(node_id),
                "filename": file,
                "subfolder": subfolder,
                "job_id": job_id,
                **{k: v for k, v in ingest.items() if k != "env"},
            },
        )
        _log("sent executed + execution_success job_id=%s", job_id)
    except Exception as exc:  # noqa: BLE001
        _log("notify_ui failed: %s\n%s", exc, traceback.format_exc(), level="warning")


def _scratch_bytes(unique_id: str) -> tuple[bytes, str] | None:
    session = get_session(unique_id)
    if session is not None:
        if session.last_bytes:
            return session.last_bytes, _MIME.get(session.fmt, "application/octet-stream")
        if session.scratch_path and os.path.isfile(session.scratch_path):
            with open(session.scratch_path, "rb") as f:
                data = f.read()
            return data, _MIME.get(session.fmt, "application/octet-stream")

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
        """Save current iterate scratch → unique output file + Assets. No re-gen."""
        _log("===== promote request =====")
        try:
            body = await request.json()
        except Exception as exc:  # noqa: BLE001
            _log("invalid json: %s", exc, level="error")
            return web.json_response({"ok": False, "error": "invalid json"}, status=400)

        unique_id = str(body.get("unique_id", "")).strip()
        _log("promote unique_id=%r body=%s", unique_id, body)
        if not unique_id:
            return web.json_response({"ok": False, "error": "unique_id required"}, status=400)

        session = get_session(unique_id)
        if session is None:
            _log("no session for unique_id=%r (keys=%s)", unique_id, list(_session_keys()))
            return web.json_response(
                {
                    "ok": False,
                    "error": "no iterate scratch; run the graph once in iterate_mode first",
                    "debug": {"unique_id": unique_id, "sessions": list(_session_keys())},
                },
                status=404,
            )
        if not session.last_bytes:
            _log(
                "session exists but last_bytes empty path=%s exists=%s",
                session.scratch_path,
                os.path.isfile(session.scratch_path) if session.scratch_path else False,
            )
            return web.json_response(
                {"ok": False, "error": "scratch bytes empty — re-run iterate once"},
                status=404,
            )

        _log(
            "session ok fmt=%s bytes=%s pattern=%r %sx%s",
            session.fmt,
            len(session.last_bytes),
            session.filename_pattern,
            session.width,
            session.height,
        )

        prefix = apply_filename_pattern(
            session.filename_pattern,
            prompt=session.prompt,
            width=session.width,
            height=session.height,
            counter=1,
            batch_index=0,
            batch_size=1,
        )
        output_dir = folder_paths.get_output_directory()
        _log("output_dir=%s prefix=%r", output_dir, prefix)
        full_output_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
            prefix, output_dir, session.width or 64, session.height or 64
        )
        file = f"{filename}_{counter:05}_.{session.fmt}"
        abs_path = os.path.join(full_output_folder, file)
        with open(abs_path, "wb") as f:
            f.write(session.last_bytes)
        _log("wrote %s (%s bytes) subfolder=%r", abs_path, os.path.getsize(abs_path), subfolder)

        owner = _owner_id(request)
        ingest = _register_in_place(abs_path, owner_id=owner)
        history = _inject_history_job(unique_id, file, subfolder)
        job_id = history.get("job_id") if history.get("ok") else None
        _notify_ui(unique_id, file, subfolder, ingest, job_id)

        result: dict[str, Any] = {
            "ok": True,
            "filename": file,
            "subfolder": subfolder,
            "type": "output",
            "abs_path": abs_path,
            "ingested": bool(ingest.get("ok")),
            "ingest": ingest,
            "history": history,
            "job_id": job_id,
        }
        _log(
            "===== promote done ingested=%s history=%s job_id=%s =====",
            result["ingested"],
            history.get("ok"),
            job_id,
        )
        return web.json_response(result)

    PromptServer.instance._ais_routes_registered = True
    _log("routes registered at %s/scratch and %s/promote", API_PREFIX, API_PREFIX)
    _log("assets env at startup: %s", _probe_assets_env())


def _session_keys() -> list[str]:
    try:
        from . import session as sess_mod

        return list(getattr(sess_mod, "_SESSIONS", {}).keys())
    except Exception:  # noqa: BLE001
        return []


try:
    _register_routes()
except Exception as exc:  # noqa: BLE001
    print(f"[AIS] route registration failed: {exc}", flush=True)
    traceback.print_exc()
