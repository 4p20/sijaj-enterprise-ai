from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request, status

from gateway.app import config
from gateway.app.db import db_session, load_all_policies, utc_now_iso
from gateway.app.models_schema import (
    NodeHeartbeatRequest,
    NodePairRequest,
    NodePairResponse,
    PairingCodeCreateRequest,
    PairingCodeResponse,
)
from gateway.app.security import (
    authenticate_node,
    decode_access_token,
    encrypt_secret,
    generate_node_token,
    generate_pairing_code,
    hash_token,
    require_admin,
    verify_token_hash,
)
from gateway.app.services.audit import log_audit_event
from gateway.app.services.model_cache import serve_cached_model_range
from gateway.app.services.scheduler import call_worker_control, scheduler

router = APIRouter(tags=["nodes"])


@router.post("/api/v1/admin/nodes/pair-code", response_model=PairingCodeResponse)
def create_pairing_code(
    payload: PairingCodeCreateRequest,
    request: Request,
    admin: dict[str, Any] = Depends(require_admin),
) -> PairingCodeResponse:
    code = generate_pairing_code()
    expires_dt = datetime.now(timezone.utc) + timedelta(minutes=config.PAIRING_CODE_TTL_MINUTES)
    expires_iso = expires_dt.isoformat()

    with db_session() as conn:
        while conn.execute("SELECT 1 FROM pairing_codes WHERE code = ?", (code,)).fetchone():
            code = generate_pairing_code()
        conn.execute(
            """
            INSERT INTO pairing_codes (code, created_by, expires_at, label_hint)
            VALUES (?, ?, ?, ?)
            """,
            (code, admin["username"], expires_iso, payload.label_hint.strip()),
        )

    gw_url = config.get_gateway_public_url(str(request.base_url))
    zip_url = f"{gw_url}/download/worker.zip?code={code}"
    script_url = f"{gw_url}/download/setup-worker.ps1?code={code}"
    ps_cmd = (
        f'irm "{script_url}" -OutFile "$env:TEMP\\setup-worker.ps1"; '
        f'powershell -ExecutionPolicy Bypass -File "$env:TEMP\\setup-worker.ps1" -GatewayUrl "{gw_url}" -PairCode "{code}"'
    )

    log_audit_event(
        action="PAIRING_CODE_ISSUED",
        user_id=admin["id"],
        username=admin["username"],
        status="ok",
        detail_safe=f"Issued 15m pairing code for '{payload.label_hint or 'Worker'}'",
    )
    return PairingCodeResponse(
        code=code,
        expires_at=expires_iso,
        label_hint=payload.label_hint.strip(),
        gateway_url=gw_url,
        download_zip_url=zip_url,
        setup_script_url=script_url,
        powershell_command=ps_cmd,
    )


@router.post("/api/v1/nodes/pair", response_model=NodePairResponse)
def pair_worker_node(payload: NodePairRequest, request: Request) -> NodePairResponse:
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    node_id = str(uuid.uuid4())
    raw_token = generate_node_token()
    tok_hash = hash_token(raw_token)
    tok_enc = encrypt_secret(raw_token)

    with db_session() as conn:
        code_row = conn.execute("SELECT * FROM pairing_codes WHERE code = ?", (payload.code,)).fetchone()
        if not code_row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invalid pairing code.")
        if code_row["used_at"] is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Pairing code already used.")
        exp_dt = datetime.fromisoformat(code_row["expires_at"].replace("Z", "+00:00"))
        if now_dt > exp_dt:
            raise HTTPException(status_code=status.HTTP_410_GONE, detail="Pairing code expired.")

        policies = load_all_policies(conn)
        auto_unload = int(policies.get("auto_unload_minutes", 5))
        idle_thresh = int(policies.get("idle_threshold_seconds", 60))
        def_model_row = conn.execute(
            "SELECT filename FROM models WHERE is_default_local = 1 LIMIT 1"
        ).fetchone()
        default_model = def_model_row["filename"] if def_model_row else None

        display_name = payload.display_name.strip() or code_row["label_hint"] or payload.hostname
        conn.execute(
            "UPDATE pairing_codes SET used_at = ?, used_by_node_id = ? WHERE code = ?",
            (now_iso, node_id, payload.code),
        )
        conn.execute(
            """
            INSERT INTO nodes (
                id, hostname, display_name, lan_ip, worker_port, token_hash, token_encrypted,
                gpu_name, gpu_vendor, backend, vram_total_mb, vram_free_mb,
                ram_total_mb, ram_free_mb, cpu_percent, disk_free_gb, idle_seconds,
                status, active_jobs, loaded_model, recommended_ngl, recommended_ctx,
                tokens_per_sec_avg, ewma_latency_ms, is_drained, auto_unload_minutes,
                last_heartbeat_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 'idle_ready', 0, '', ?, ?, 0.0, 0.0, 0, ?, ?, ?)
            """,
            (
                node_id,
                payload.hostname,
                display_name,
                payload.lan_ip,
                payload.worker_port,
                tok_hash,
                tok_enc,
                payload.gpu_name,
                payload.gpu_vendor,
                payload.backend,
                payload.vram_total_mb,
                payload.vram_free_mb,
                payload.ram_total_mb,
                payload.ram_free_mb,
                payload.cpu_percent,
                payload.disk_free_gb,
                payload.recommended_ngl,
                payload.recommended_ctx,
                auto_unload,
                now_iso,
                now_iso,
            ),
        )

    log_audit_event(
        action="NODE_PAIRED",
        node_id=node_id,
        status="ok",
        detail_safe=f"Node {display_name} ({payload.lan_ip}) paired [{payload.backend}]",
    )
    gw_url = config.get_gateway_public_url(str(request.base_url))
    return NodePairResponse(
        node_id=node_id,
        node_token=raw_token,
        gateway_url=gw_url,
        auto_unload_minutes=auto_unload,
        idle_threshold_seconds=idle_thresh,
        default_model=default_model,
    )


@router.post("/api/v1/nodes/heartbeat")
def node_heartbeat(
    payload: NodeHeartbeatRequest,
    node: dict[str, Any] = Depends(authenticate_node),
) -> dict[str, Any]:
    now_iso = utc_now_iso()
    with db_session() as conn:
        policies = load_all_policies(conn)
        idle_thresh = int(policies.get("idle_threshold_seconds", 60))
        auto_unload = int(policies.get("auto_unload_minutes", 5))
        ram_reserve = int(policies.get("ram_reserve_mb", 4096))

        is_drained = bool(node["is_drained"])
        active_jobs = max(int(node["active_jobs"]), payload.active_jobs)
        if is_drained:
            computed_status = "drained"
        elif active_jobs > 0:
            computed_status = "inferring"
        elif payload.status == "unloaded":
            computed_status = "unloaded"
        elif payload.idle_seconds >= idle_thresh:
            computed_status = "idle_ready"
        else:
            computed_status = "busy_user"

        conn.execute(
            """
            UPDATE nodes SET
                lan_ip = COALESCE(?, lan_ip),
                worker_port = COALESCE(?, worker_port),
                gpu_name = COALESCE(?, gpu_name),
                gpu_vendor = COALESCE(?, gpu_vendor),
                backend = COALESCE(?, backend),
                vram_total_mb = ?,
                vram_free_mb = ?,
                ram_total_mb = ?,
                ram_free_mb = ?,
                cpu_percent = ?,
                disk_free_gb = ?,
                idle_seconds = ?,
                status = ?,
                loaded_model = ?,
                recommended_ngl = ?,
                recommended_ctx = ?,
                tokens_per_sec_avg = CASE WHEN ? > 0 THEN ? ELSE tokens_per_sec_avg END,
                auto_unload_minutes = ?,
                last_heartbeat_at = ?
            WHERE id = ?
            """,
            (
                payload.lan_ip,
                payload.worker_port,
                payload.gpu_name,
                payload.gpu_vendor,
                payload.backend,
                payload.vram_total_mb,
                payload.vram_free_mb,
                payload.ram_total_mb,
                payload.ram_free_mb,
                payload.cpu_percent,
                payload.disk_free_gb,
                payload.idle_seconds,
                computed_status,
                payload.loaded_model,
                payload.recommended_ngl,
                payload.recommended_ctx,
                payload.tokens_per_sec_avg,
                payload.tokens_per_sec_avg,
                auto_unload,
                now_iso,
                node["id"],
            ),
        )
        def_model_row = conn.execute(
            "SELECT filename, sha256, is_cached FROM models WHERE is_default_local = 1 LIMIT 1"
        ).fetchone()

    return {
        "status": "ok",
        "computed_status": computed_status,
        "is_drained": is_drained,
        "auto_unload_minutes": auto_unload,
        "idle_threshold_seconds": idle_thresh,
        "ram_reserve_mb": ram_reserve,
        "default_model": dict(def_model_row) if def_model_row else None,
    }


@router.get("/api/v1/admin/nodes")
def list_nodes(_admin: dict[str, Any] = Depends(require_admin)) -> list[dict[str, Any]]:
    return scheduler.list_nodes()


@router.post("/api/v1/admin/nodes/{node_id}/drain")
def toggle_drain_node(node_id: str, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found.")
        new_drained = 0 if row["is_drained"] else 1
        new_status = "drained" if new_drained else ("offline" if row["status"] == "offline" else "idle_ready")
        conn.execute("UPDATE nodes SET is_drained = ?, status = ? WHERE id = ?", (new_drained, new_status, node_id))

    log_audit_event(
        action="NODE_DRAIN_TOGGLED",
        user_id=admin["id"],
        username=admin["username"],
        node_id=node_id,
        status="ok",
        detail_safe=f"is_drained={bool(new_drained)}",
    )
    return {"node_id": node_id, "is_drained": bool(new_drained), "status": new_status}


@router.post("/api/v1/admin/nodes/{node_id}/unload")
async def unload_node_model(node_id: str, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM nodes WHERE id = ?", (node_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found.")
    node = dict(row)
    try:
        res = await call_worker_control(node, "/worker/model/unload")
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    with db_session() as conn:
        conn.execute("UPDATE nodes SET loaded_model = '', status = 'unloaded' WHERE id = ?", (node_id,))
    log_audit_event(
        action="NODE_MODEL_UNLOADED",
        user_id=admin["id"],
        username=admin["username"],
        node_id=node_id,
        status="ok",
        detail_safe="Admin triggered model unload",
    )
    return {"status": "unloaded", "worker_response": res}


@router.delete("/api/v1/admin/nodes/{node_id}")
def delete_node(node_id: str, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, str]:
    with db_session() as conn:
        cur = conn.execute("DELETE FROM nodes WHERE id = ?", (node_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found.")
    log_audit_event(
        action="NODE_REMOVED",
        user_id=admin["id"],
        username=admin["username"],
        node_id=node_id,
        status="ok",
        detail_safe="Node removed from LAN cluster",
    )
    return {"status": "deleted"}


@router.get("/api/v1/cache/models/{filename}")
def download_cached_model(
    filename: str,
    request: Request,
    x_node_id: str | None = Header(default=None, alias="X-Node-Id"),
    x_node_token: str | None = Header(default=None, alias="X-Node-Token"),
    authorization: str | None = Header(default=None, alias="Authorization"),
):
    """Allow paired workers (X-Node-Token) or authenticated admins to pull GGUF models over LAN with HTTP Range."""
    authorized = False
    if x_node_id and x_node_token:
        with db_session() as conn:
            row = conn.execute("SELECT token_hash FROM nodes WHERE id = ?", (x_node_id,)).fetchone()
        if row and verify_token_hash(x_node_token, row["token_hash"]):
            authorized = True
    elif authorization and authorization.lower().startswith("bearer "):
        payload = decode_access_token(authorization.split(" ", 1)[1].strip())
        if payload.get("role") == "admin":
            authorized = True

    if not authorized:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Node or Admin authorization required.")

    return serve_cached_model_range(filename, request)
