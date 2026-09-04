"""HTTP routes: promote iterate scratch → unique output (+ assets ingest)."""

from __future__ import annotations

import logging
import os
from typing import Any

import folder_paths
from aiohttp import web
from server import PromptServer

from .naming import apply_filename_pattern
from .session import get_session

logger = logging.getLogger("ais")

API_PREFIX = "/ais"


def _try_ingest(abs_path: str, job_id: str | None = None) -> bool:
    try:
        from app.assets.services import ingest_existing_file

        return bool(ingest_existing_file(abs_path, job_id=job_id))
    except Exception as exc:  # noqa: BLE001
        logger.info("Assets ingest skipped/failed for %s: %s", abs_path, exc)
        return False


def _register_routes() -> None:
    routes = PromptServer.instance.routes
    existing = {getattr(r, "path", None) for r in getattr(PromptServer.instance, "routes", [])}

    promote_path = f"{API_PREFIX}/promote"
    # aiohttp RouteTableDef — check via app router if needed; guard by attribute stamp
    if getattr(PromptServer.instance, "_ais_routes_registered", False):
        return

    @routes.post(promote_path)
    async def promote(request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            return web.json_response({"ok": False, "error": "invalid json"}, status=400)

        unique_id = str(body.get("unique_id", "")).strip()
        if not unique_id:
            return web.json_response({"ok": False, "error": "unique_id required"}, status=400)

        session = get_session(unique_id)
        if session is None or not session.last_bytes:
            return web.json_response(
                {"ok": False, "error": "no iterate scratch for this node; run the graph first"},
                status=404,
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
        full_output_folder, filename, counter, subfolder, _ = folder_paths.get_save_image_path(
            prefix, output_dir, session.width or 64, session.height or 64
        )
        file = f"{filename}_{counter:05}_.{session.fmt}"
        abs_path = os.path.join(full_output_folder, file)
        with open(abs_path, "wb") as f:
            f.write(session.last_bytes)

        ingested = _try_ingest(abs_path)
        result: dict[str, Any] = {
            "ok": True,
            "filename": file,
            "subfolder": subfolder,
            "type": "output",
            "abs_path": abs_path,
            "ingested": ingested,
        }
        return web.json_response(result)

    PromptServer.instance._ais_routes_registered = True
    logger.info("AIS routes registered at %s/promote", API_PREFIX)


try:
    _register_routes()
except Exception as exc:  # noqa: BLE001
    logger.warning("AIS route registration deferred/failed: %s", exc)
