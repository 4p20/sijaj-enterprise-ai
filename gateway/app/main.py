from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from gateway.app import config
from gateway.app.db import init_db
from gateway.app.routers import (
    admin,
    audit_replay,
    auth,
    chat,
    downloads,
    email_routes,
    nodes,
    peers,
    radar,
    telemetry,
    war_room,
)
from gateway.app.services.local_runtime import local_runtime
from gateway.app.services.model_cache import sync_cache_flags
from gateway.app.services.peer_bridge import peer_client
from gateway.app.services.rag_engine import seed_starter_knowledge_packs
from gateway.app.services.scheduler import scheduler
from gateway.app.services.tunnel_manager import tunnel_manager


async def _node_reaper_loop() -> None:
    while True:
        try:
            scheduler.refresh_stale_nodes()
        except Exception:
            pass
        await asyncio.sleep(5)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    sync_cache_flags()
    try:
        seed_starter_knowledge_packs()
    except Exception:
        pass
    local_runtime.start_background_loop()
    peer_client.restore_if_saved()
    reaper = asyncio.create_task(_node_reaper_loop())
    try:
        yield
    finally:
        reaper.cancel()
        local_runtime.stop()
        tunnel_manager.stop()
        await peer_client.disconnect(clear_file=False)


app = FastAPI(
    title="SIYAJ Enterprise Local AI Gateway",
    version=config.APP_VERSION,
    docs_url="/api/docs",
    redoc_url=None,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(nodes.router)
app.include_router(chat.router)
app.include_router(admin.router)
app.include_router(email_routes.router)
app.include_router(downloads.router)
app.include_router(peers.router)
app.include_router(telemetry.router)
app.include_router(war_room.router)
app.include_router(radar.router)
app.include_router(audit_replay.router)


def _mount_frontend(application: FastAPI) -> None:
    dist_dir = config.FRONTEND_DIST
    assets_dir = dist_dir / "assets"
    if assets_dir.exists():
        application.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @application.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        if full_path.startswith("api/") or full_path.startswith("download/"):
            raise HTTPException(status_code=404, detail="Not found")
        if dist_dir.exists():
            candidate: Path = (dist_dir / full_path).resolve()
            if full_path and candidate.exists() and candidate.is_file() and str(candidate).startswith(str(dist_dir.resolve())):
                return FileResponse(str(candidate))
            index_file = dist_dir / "index.html"
            if index_file.exists():
                return FileResponse(str(index_file), headers={"Cache-Control": "no-store"})
        return JSONResponse(
            {
                "app": config.APP_NAME,
                "version": config.APP_VERSION,
                "status": "api_ready_frontend_not_built",
                "health": "/api/v1/health",
                "worker_download": "/download/worker.zip",
            }
        )


_mount_frontend(app)
