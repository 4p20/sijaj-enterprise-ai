from __future__ import annotations

import asyncio
import json
from typing import AsyncIterator

from fastapi import APIRouter, Header, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse

from gateway.app import config
from gateway.app.db import db_session, load_all_policies
from gateway.app.security import decode_access_token
from gateway.app.services.scheduler import scheduler

router = APIRouter(prefix="/api/v1", tags=["telemetry"])


@router.get("/health")
def health_check(request: Request) -> dict[str, object]:
    online_nodes = scheduler.count_online_nodes()
    return {
        "status": "ok",
        "app": config.APP_NAME,
        "version": config.APP_VERSION,
        "online_nodes": online_nodes,
        "queue_depth": scheduler.queue_depth(),
        "lan_ip": config.get_lan_ip(),
        "gateway_url": config.get_gateway_public_url(str(request.base_url)),
    }


def _collect_telemetry_snapshot() -> dict[str, object]:
    nodes = scheduler.list_nodes()
    online = [n for n in nodes if n["status"] != "offline"]
    idle = [n for n in online if n["status"] == "idle_ready" and not n["is_drained"]]
    active_node = next((n for n in online if n["status"] == "inferring"), None) or (idle[0] if idle else (online[0] if online else None))

    with db_session() as conn:
        policies = load_all_policies(conn)
        provider = conn.execute(
            "SELECT name, model_name, provider_type FROM providers WHERE is_enabled = 1 ORDER BY is_default DESC LIMIT 1"
        ).fetchone()

    tps_list = [float(n.get("tokens_per_sec_avg") or 0.0) for n in online if float(n.get("tokens_per_sec_avg") or 0.0) > 0]
    avg_tps = round(sum(tps_list) / len(tps_list), 1) if tps_list else 0.0
    vram_total = sum(int(n.get("vram_total_mb") or 0) for n in online)
    vram_free = sum(int(n.get("vram_free_mb") or 0) for n in online)
    ram_total = sum(int(n.get("ram_total_mb") or 0) for n in online)
    ram_free = sum(int(n.get("ram_free_mb") or 0) for n in online)

    return {
        "online_nodes": len(online),
        "idle_nodes": len(idle),
        "total_nodes": len(nodes),
        "queue_depth": scheduler.queue_depth(),
        "vram_total_mb": vram_total,
        "vram_free_mb": vram_free,
        "ram_total_mb": ram_total,
        "ram_free_mb": ram_free,
        "avg_tps": avg_tps,
        "global_airgap": bool(policies.get("global_airgap", False)),
        "cloud_ready": provider is not None,
        "cloud_provider": dict(provider) if provider else None,
        "active_node": {
            "id": active_node["id"],
            "display_name": active_node["display_name"],
            "backend": active_node["backend"],
            "status": active_node["status"],
            "loaded_model": active_node["loaded_model"],
            "vram_free_mb": active_node["vram_free_mb"],
            "vram_total_mb": active_node["vram_total_mb"],
            "ram_free_mb": active_node["ram_free_mb"],
            "ram_total_mb": active_node["ram_total_mb"],
            "tokens_per_sec_avg": active_node["tokens_per_sec_avg"],
        }
        if active_node
        else None,
    }


@router.get("/telemetry/snapshot")
def telemetry_snapshot(
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> dict[str, object]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
    decode_access_token(authorization.split(" ", 1)[1].strip())
    return _collect_telemetry_snapshot()


@router.get("/telemetry/stream")
async def telemetry_stream(
    request: Request,
    token: str | None = Query(default=None),
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> StreamingResponse:
    raw_token = token
    if not raw_token and authorization and authorization.lower().startswith("bearer "):
        raw_token = authorization.split(" ", 1)[1].strip()
    if not raw_token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
    decode_access_token(raw_token)

    async def gen() -> AsyncIterator[str]:
        while True:
            if await request.is_disconnected():
                break
            snap = _collect_telemetry_snapshot()
            yield f"event: telemetry\ndata: {json.dumps(snap, ensure_ascii=False)}\n\n"
            await asyncio.sleep(2.5)

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
