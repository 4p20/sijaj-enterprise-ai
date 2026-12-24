from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, WebSocket, WebSocketDisconnect, status

from gateway.app import config
from gateway.app.db import db_session, utc_now_iso
from gateway.app.models_schema import (
    ImportModelPathRequest,
    LocalModelLoadRequest,
    OllamaPullRequest,
    PeerConnectRequest,
)
from gateway.app.security import generate_pairing_code, get_current_user, verify_token_hash
from gateway.app.services.local_runtime import local_runtime
from gateway.app.services.model_advisor import advise_catalog
from gateway.app.services.model_cache import list_all_download_progress, start_model_download, sync_cache_flags
from gateway.app.services.peer_bridge import peer_client, relay_hub, ws_node_registry
from gateway.app.services.scheduler import scheduler
from gateway.app.services.tunnel_manager import tunnel_manager

router = APIRouter(tags=["local-and-peers"])

GITHUB_APP_DOWNLOAD_URL = "https://github.com/4p20/sijaj-enterprise-ai/releases/latest/download/SIYAJ-Windows.zip"


@router.get("/api/v1/local/status")
async def get_local_status(_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    sync_cache_flags()
    snap = await local_runtime.get_status_snapshot()
    progress_map = list_all_download_progress()
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM models ORDER BY is_cached DESC, is_default_local DESC, size_bytes ASC"
        ).fetchall()
    models = []
    for r in rows:
        item = dict(r)
        item["is_moe"] = bool(item.get("is_moe", 0))
        item["is_cached"] = bool(item.get("is_cached", 0))
        item["is_default_local"] = bool(item.get("is_default_local", 0))
        item["download_progress"] = progress_map.get(item["id"])
        models.append(item)
    snap["models"] = advise_catalog(models, snap["hardware"])
    return snap


@router.get("/api/v1/local/advisor")
def get_local_advisor(_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    sync_cache_flags()
    hw = local_runtime.detect_hardware()
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM models ORDER BY family ASC, size_bytes ASC").fetchall()
    models = [dict(r) for r in rows]
    for m in models:
        m["is_moe"] = bool(m.get("is_moe", 0))
        m["is_vision"] = bool(m.get("is_vision", 0))
        m["is_cached"] = bool(m.get("is_cached", 0))
        m["is_default_local"] = bool(m.get("is_default_local", 0))
    return {"hardware": hw, "models": advise_catalog(models, hw)}


@router.post("/api/v1/local/engine/install")
async def install_local_engine(_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return local_runtime.start_engine_install_task()


@router.post("/api/v1/local/models/{model_id}/download")
async def user_download_model(model_id: str, _user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return start_model_download(model_id)


@router.get("/api/v1/local/models/scan")
def scan_pc_ggufs(_user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    return local_runtime.scan_local_gguf_files()


@router.post("/api/v1/local/models/import-path")
def import_model_by_path(
    payload: ImportModelPathRequest,
    _user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return local_runtime.import_local_gguf(payload.file_path, display_name=payload.display_name)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/api/v1/local/models/load")
async def load_local_model(
    payload: LocalModelLoadRequest,
    _user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        loaded = await local_runtime.ensure_model_loaded(payload.model)
        return {"status": "loaded", "loaded_model": loaded}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=str(exc)[:250]) from exc


@router.post("/api/v1/local/models/unload")
def unload_local_model(_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    stopped = local_runtime.unload()
    return {"status": "unloaded", "was_running": stopped}


@router.post("/api/v1/local/ollama/pull")
def pull_ollama_model(
    payload: OllamaPullRequest,
    _user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return local_runtime.start_ollama_pull(payload.model_name)


@router.get("/api/v1/local/nodes")
def list_selectable_nodes(_user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    """Sanitized online devices list so chat users can pick Auto, This PC, or a connected Friend's PC."""
    nodes = scheduler.list_nodes()
    return [
        {
            "id": n["id"],
            "display_name": n["display_name"],
            "backend": n["backend"],
            "gpu_name": n["gpu_name"],
            "vram_total_mb": n["vram_total_mb"],
            "status": n["status"],
            "transport": n.get("transport", "http"),
            "loaded_model": n.get("loaded_model", ""),
        }
        for n in nodes
        if n["status"] != "offline" and not n.get("is_drained")
    ]


@router.get("/api/v1/peers/status")
def get_peers_status(request: Request, _user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    gw_lan_url = f"http://{config.get_lan_ip()}:{config.PORT}"
    t_status = tunnel_manager.status_dict()
    nodes = scheduler.list_nodes()
    return {
        "lan_url": gw_lan_url,
        "public_url": config.get_gateway_public_url(str(request.base_url)),
        "tunnel": t_status,
        "peer_client": peer_client.status_dict(),
        "github_app_url": GITHUB_APP_DOWNLOAD_URL,
        "local_app_zip_url": f"{t_status['public_url'] or gw_lan_url}/download/app.zip",
        "connected_devices": [
            {
                "id": n["id"],
                "display_name": n["display_name"],
                "gpu_name": n["gpu_name"],
                "backend": n["backend"],
                "vram_total_mb": n["vram_total_mb"],
                "status": n["status"],
                "transport": n.get("transport", "http"),
                "loaded_model": n.get("loaded_model", ""),
            }
            for n in nodes
        ],
    }


@router.post("/api/v1/peers/invite")
def create_peer_invite(request: Request, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    code = generate_pairing_code()
    expires_dt = datetime.now(timezone.utc) + timedelta(minutes=config.PAIRING_CODE_TTL_MINUTES)
    expires_iso = expires_dt.isoformat()

    with db_session() as conn:
        while conn.execute("SELECT 1 FROM pairing_codes WHERE code = ?", (code,)).fetchone():
            code = generate_pairing_code()
        conn.execute(
            "INSERT INTO pairing_codes (code, created_by, expires_at, label_hint) VALUES (?, ?, ?, ?)",
            (code, user["username"], expires_iso, "Friend-PC"),
        )

    lan_url = f"http://{config.get_lan_ip()}:{config.PORT}"
    t_status = tunnel_manager.status_dict()
    active_url = t_status["public_url"] if t_status["status"] == "running" and t_status["public_url"] else lan_url
    invite = f"sijaj://{active_url}|{code}"

    return {
        "code": code,
        "expires_at": expires_iso,
        "lan_url": lan_url,
        "tunnel_url": t_status["public_url"],
        "active_url": active_url,
        "invite": invite,
        "download_app_url": GITHUB_APP_DOWNLOAD_URL,
        "local_app_zip_url": f"{active_url}/download/app.zip",
    }


@router.post("/api/v1/peers/tunnel/start")
async def start_free_tunnel(_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return await tunnel_manager.start(config.PORT)


@router.post("/api/v1/peers/tunnel/stop")
def stop_free_tunnel(_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return tunnel_manager.stop()


@router.post("/api/v1/peers/connect")
async def connect_to_peer(
    payload: PeerConnectRequest,
    _user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return await peer_client.connect(
            invite=payload.invite,
            gateway_url=payload.gateway_url,
            pair_code=payload.pair_code,
            display_name=payload.display_name,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)[:250]) from exc


@router.post("/api/v1/peers/disconnect")
async def disconnect_peer(_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return await peer_client.disconnect(clear_file=True)


@router.websocket("/api/v1/nodes/ws")
async def node_websocket_endpoint(websocket: WebSocket) -> None:
    node_id = websocket.headers.get("x-node-id") or websocket.query_params.get("node_id") or ""
    node_token = websocket.headers.get("x-node-token") or websocket.query_params.get("node_token") or ""
    if not node_id or not node_token:
        await websocket.close(code=1008, reason="Missing node credentials")
        return

    with db_session() as conn:
        row = conn.execute("SELECT token_hash FROM nodes WHERE id = ?", (node_id,)).fetchone()
    if not row or not verify_token_hash(node_token, row["token_hash"]):
        await websocket.close(code=1008, reason="Invalid node credentials")
        return

    await websocket.accept()
    with db_session() as conn:
        conn.execute(
            "UPDATE nodes SET transport = 'ws', status = 'idle_ready', last_heartbeat_at = ? WHERE id = ?",
            (utc_now_iso(), node_id),
        )
    ws_node_registry.register(node_id, websocket)
    try:
        while True:
            raw = await websocket.receive_text()
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                continue
            ws_node_registry.handle_incoming_message(node_id, payload)
    except WebSocketDisconnect:
        pass
    except Exception:
        pass
    finally:
        ws_node_registry.unregister(node_id)
        with db_session() as conn:
            conn.execute("UPDATE nodes SET status = 'offline', active_jobs = 0 WHERE id = ?", (node_id,))


@router.websocket("/api/v1/relay/ws/{room_code}")
async def relay_websocket_endpoint(websocket: WebSocket, room_code: str) -> None:
    clean_room = room_code.strip()[:32]
    if not clean_room:
        await websocket.close(code=1008, reason="Invalid room code")
        return
    await relay_hub.join(clean_room, websocket)
