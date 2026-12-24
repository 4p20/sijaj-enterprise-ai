from __future__ import annotations

import json
import uuid
from collections import defaultdict
from typing import Any

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status

from gateway.app.db import db_session, load_all_policies, save_policies, utc_now_iso
from gateway.app.models_schema import (
    DryRunRequest,
    KnowledgeSearchRequest,
    ModelAddRequest,
    PolicyUpdateRequest,
    ProviderCreateRequest,
    ProviderUpdateRequest,
    ResolveHfRepoRequest,
    RpcCommandRequest,
    ToolCalculateRequest,
)
from gateway.app.security import (
    decrypt_secret,
    encrypt_secret,
    mask_api_key_hint,
    require_admin,
)
from gateway.app.services.audit import export_audit_csv, log_audit_event, query_audit_logs
from gateway.app.services.cloud_client import test_provider_connection, validate_provider_url
from gateway.app.services.doc_parser import parse_and_stage_upload
from gateway.app.services.domain_tools import dispatch_tool
from gateway.app.services.local_runtime import local_runtime
from gateway.app.services.model_advisor import advise_catalog, resolve_hf_repo_ggufs
from gateway.app.services.model_cache import (
    list_all_download_progress,
    start_model_download,
    sync_cache_flags,
)
from gateway.app.services.ocr_engine import get_ocr_status
from gateway.app.services.pii_engine import LeakDetectedError, RedactionVault
from gateway.app.services.privacy_router import decide_route, prepare_masked_payload
from gateway.app.services.rag_engine import (
    delete_knowledge_doc,
    hybrid_search,
    index_document,
    list_knowledge_docs,
    toggle_knowledge_doc,
)
from gateway.app.services.rpc_helper import generate_rpc_commands
from gateway.app.services.scheduler import scheduler
from gateway.app.services.stream_rehydrator import rehydrate_full_text

router = APIRouter(prefix="/api/v1/admin", tags=["admin"])


def _safe_provider_dict(row: Any) -> dict[str, Any]:
    d = dict(row)
    d.pop("api_key_encrypted", None)
    d["is_default"] = bool(d.get("is_default", 0))
    d["is_enabled"] = bool(d.get("is_enabled", 0))
    return d


@router.get("/overview")
def admin_overview(_admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    nodes = scheduler.list_nodes()
    online_nodes = [n for n in nodes if n["status"] != "offline"]
    idle_nodes = [n for n in online_nodes if n["status"] == "idle_ready" and not n["is_drained"]]

    with db_session() as conn:
        policies = load_all_policies(conn)
        providers_cnt = conn.execute(
            "SELECT COUNT(*) AS c FROM providers WHERE is_enabled = 1"
        ).fetchone()["c"]
        cached_models_cnt = conn.execute(
            "SELECT COUNT(*) AS c FROM models WHERE is_cached = 1"
        ).fetchone()["c"]
        audit_rows = conn.execute(
            """
            SELECT timestamp, route_path, tokens_per_sec, latency_ms, status, pii_counts_json
            FROM audit_logs
            WHERE action IN ('CHAT_COMPLETION', 'LEAK_ABORT_FALLBACK')
            ORDER BY timestamp DESC
            LIMIT 500
            """
        ).fetchall()

    route_totals = {"LOCAL_LAN": 0, "MASKED_CLOUD_PROXY": 0, "DIRECT_CLOUD": 0, "BLOCKED": 0}
    hourly_buckets: dict[str, dict[str, Any]] = defaultdict(
        lambda: {"bucket": "", "local": 0, "masked": 0, "direct": 0, "tps_sum": 0.0, "tps_cnt": 0}
    )
    tps_values: list[float] = []
    total_redactions = 0

    for row in audit_rows:
        rp = row["route_path"] or "LOCAL_LAN"
        if rp in route_totals:
            route_totals[rp] += 1
        ts_hour = (row["timestamp"] or "")[:13] + ":00"
        b = hourly_buckets[ts_hour]
        b["bucket"] = ts_hour[11:16]
        if rp == "LOCAL_LAN":
            b["local"] += 1
        elif rp == "MASKED_CLOUD_PROXY":
            b["masked"] += 1
        elif rp == "DIRECT_CLOUD":
            b["direct"] += 1
        tps = float(row["tokens_per_sec"] or 0.0)
        if tps > 0:
            tps_values.append(tps)
            b["tps_sum"] += tps
            b["tps_cnt"] += 1
        try:
            counts = json.loads(row["pii_counts_json"] or "{}")
            total_redactions += sum(int(v) for v in counts.values() if isinstance(v, (int, float)))
        except json.JSONDecodeError:
            pass

    chart_series = []
    for key in sorted(hourly_buckets.keys())[-12:]:
        b = hourly_buckets[key]
        avg_t = round(b["tps_sum"] / b["tps_cnt"], 1) if b["tps_cnt"] > 0 else 0.0
        chart_series.append(
            {
                "time": b["bucket"],
                "local": b["local"],
                "masked": b["masked"],
                "direct": b["direct"],
                "avg_tps": avg_t,
            }
        )

    total_vram_mb = sum(int(n.get("vram_total_mb") or 0) for n in online_nodes)
    total_ram_free_mb = sum(int(n.get("ram_free_mb") or 0) for n in online_nodes)
    avg_tps = round(sum(tps_values) / len(tps_values), 1) if tps_values else 0.0

    return {
        "kpis": {
            "online_nodes": len(online_nodes),
            "total_nodes": len(nodes),
            "idle_nodes": len(idle_nodes),
            "queue_depth": scheduler.queue_depth(),
            "total_vram_mb": total_vram_mb,
            "total_ram_free_mb": total_ram_free_mb,
            "avg_tokens_per_sec": avg_tps,
            "total_completions": len(audit_rows),
            "total_redactions": total_redactions,
            "enabled_providers": providers_cnt,
            "cached_models": cached_models_cnt,
            "global_airgap": bool(policies.get("global_airgap", False)),
        },
        "route_totals": route_totals,
        "chart_series": chart_series,
        "nodes": nodes,
    }


@router.get("/policies")
def get_policies(_admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    with db_session() as conn:
        return load_all_policies(conn)


@router.put("/policies")
def update_policies(
    payload: PolicyUpdateRequest,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    updates = payload.model_dump(exclude_none=True)
    with db_session() as conn:
        updated = save_policies(conn, updates, updated_by=admin["username"])
    log_audit_event(
        action="POLICY_UPDATED",
        user_id=admin["id"],
        username=admin["username"],
        status="ok",
        detail_safe=f"Updated keys: {', '.join(sorted(updates.keys()))}",
    )
    return updated


@router.post("/privacy/dry-run")
def privacy_dry_run(
    payload: DryRunRequest,
    _admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    """
    Live 3-panel Privacy & Linear Scaling Dry-Run Sandbox.
    Proves Saudi PII masking, Financial Linear Scaling, math preservation, exact re-hydration,
    and 0 raw leaks — wiping the ephemeral vault immediately after execution.
    """
    with db_session() as conn:
        policies = load_all_policies(conn)
        provider_cnt = conn.execute("SELECT COUNT(*) AS c FROM providers WHERE is_enabled = 1").fetchone()["c"]

    decision = decide_route(
        payload.text,
        policies,
        force_local=payload.force_local,
        local_nodes_online=scheduler.count_online_nodes(),
        cloud_provider_ready=(provider_cnt > 0),
    )

    vault = RedactionVault()
    leaks_detected = 0
    try:
        try:
            masked_text, vault = prepare_masked_payload(payload.text, policies, vault=vault)
        except LeakDetectedError:
            leaks_detected = 1
            masked_text = "[ABORTED BY FAIL-CLOSED LEAK GATE]"

        # If caller supplied a simulated cloud reply (e.g. containing [AMT:...] or [ORG_1]),
        # rehydrate that; otherwise rehydrate the masked prompt itself to prove lossless round-trip.
        cloud_text_to_rehydrate = payload.simulate_cloud_reply or masked_text
        rehydrated = rehydrate_full_text(cloud_text_to_rehydrate, vault)

        return {
            "route_decision": decision.model_dump(),
            "masked_outbound": masked_text,
            "rehydrated_output": rehydrated,
            "pii_counts": vault.summary_counts(),
            "scaling_applied": vault.scaling_applied,
            "scaled_count": vault.scaled_count,
            "leaks_detected": leaks_detected,
        }
    finally:
        vault.wipe()


@router.get("/providers")
def list_providers(_admin: dict[str, Any] = Depends(require_admin)) -> list[dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM providers ORDER BY is_default DESC, created_at ASC").fetchall()
    return [_safe_provider_dict(r) for r in rows]


@router.post("/providers", status_code=status.HTTP_201_CREATED)
def create_provider(
    payload: ProviderCreateRequest,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    try:
        clean_url = validate_provider_url(payload.base_url)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    pid = str(uuid.uuid4())
    enc_key = encrypt_secret(payload.api_key.strip())
    hint = mask_api_key_hint(payload.api_key)
    now = utc_now_iso()

    with db_session() as conn:
        if payload.is_default:
            conn.execute("UPDATE providers SET is_default = 0")
        conn.execute(
            """
            INSERT INTO providers (
                id, name, provider_type, base_url, model_name, api_key_encrypted,
                api_key_hint, is_default, is_enabled, max_context_tokens, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                pid,
                payload.name.strip(),
                payload.provider_type,
                clean_url,
                payload.model_name.strip(),
                enc_key,
                hint,
                1 if payload.is_default else 0,
                1 if payload.is_enabled else 0,
                payload.max_context_tokens,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM providers WHERE id = ?", (pid,)).fetchone()

    log_audit_event(
        action="PROVIDER_CREATED",
        user_id=admin["id"],
        username=admin["username"],
        provider_name=payload.name.strip(),
        status="ok",
        detail_safe=f"type={payload.provider_type} model={payload.model_name}",
    )
    return _safe_provider_dict(row)


@router.put("/providers/{provider_id}")
def update_provider(
    provider_id: str,
    payload: ProviderUpdateRequest,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    clean_url_override: str | None = None
    if payload.base_url is not None:
        try:
            clean_url_override = validate_provider_url(payload.base_url)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    with db_session() as conn:
        row = conn.execute("SELECT * FROM providers WHERE id = ?", (provider_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Provider not found.")
        if payload.is_default:
            conn.execute("UPDATE providers SET is_default = 0")

        enc_key = encrypt_secret(payload.api_key.strip()) if payload.api_key else row["api_key_encrypted"]
        hint = mask_api_key_hint(payload.api_key) if payload.api_key else row["api_key_hint"]
        conn.execute(
            """
            UPDATE providers SET
                name = ?, provider_type = ?, base_url = ?, model_name = ?,
                api_key_encrypted = ?, api_key_hint = ?, is_default = ?,
                is_enabled = ?, max_context_tokens = ?
            WHERE id = ?
            """,
            (
                payload.name.strip() if payload.name is not None else row["name"],
                payload.provider_type if payload.provider_type is not None else row["provider_type"],
                clean_url_override if clean_url_override is not None else row["base_url"],
                payload.model_name.strip() if payload.model_name is not None else row["model_name"],
                enc_key,
                hint,
                1 if (payload.is_default if payload.is_default is not None else row["is_default"]) else 0,
                1 if (payload.is_enabled if payload.is_enabled is not None else row["is_enabled"]) else 0,
                payload.max_context_tokens if payload.max_context_tokens is not None else row["max_context_tokens"],
                provider_id,
            ),
        )
        updated = conn.execute("SELECT * FROM providers WHERE id = ?", (provider_id,)).fetchone()

    log_audit_event(
        action="PROVIDER_UPDATED",
        user_id=admin["id"],
        username=admin["username"],
        provider_name=updated["name"],
        status="ok",
    )
    return _safe_provider_dict(updated)


@router.delete("/providers/{provider_id}")
def delete_provider(provider_id: str, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, str]:
    with db_session() as conn:
        cur = conn.execute("DELETE FROM providers WHERE id = ?", (provider_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Provider not found.")
    log_audit_event(
        action="PROVIDER_DELETED",
        user_id=admin["id"],
        username=admin["username"],
        status="ok",
        detail_safe=f"provider_id={provider_id[:8]}",
    )
    return {"status": "deleted"}


@router.post("/providers/{provider_id}/test")
async def test_provider(provider_id: str, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM providers WHERE id = ?", (provider_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Provider not found.")
    prov = dict(row)
    api_key = decrypt_secret(prov["api_key_encrypted"])
    ok, latency_ms, detail = await test_provider_connection(prov, api_key)
    status_label = "ok" if ok else "error"
    with db_session() as conn:
        conn.execute(
            "UPDATE providers SET last_test_status = ?, last_test_latency_ms = ? WHERE id = ?",
            (status_label, latency_ms, provider_id),
        )
    log_audit_event(
        action="PROVIDER_TESTED",
        user_id=admin["id"],
        username=admin["username"],
        provider_name=prov["name"],
        latency_ms=latency_ms,
        status=status_label,
        detail_safe=detail[:160],
    )
    return {"ok": ok, "latency_ms": latency_ms, "detail": detail}


@router.get("/models")
def list_models(_admin: dict[str, Any] = Depends(require_admin)) -> list[dict[str, Any]]:
    sync_cache_flags()
    progress_map = list_all_download_progress()
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM models ORDER BY is_default_local DESC, tier ASC, display_name ASC").fetchall()
    out = []
    for r in rows:
        item = dict(r)
        item["is_moe"] = bool(item.get("is_moe", 0))
        item["is_vision"] = bool(item.get("is_vision", 0))
        item["is_cached"] = bool(item.get("is_cached", 0))
        item["is_default_local"] = bool(item.get("is_default_local", 0))
        item["download_progress"] = progress_map.get(item["id"])
        out.append(item)
    return out


@router.get("/models/advisor")
def models_advisor(
    node_id: str | None = Query(default=None),
    _admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    sync_cache_flags()
    progress_map = list_all_download_progress()
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM models ORDER BY family ASC, size_bytes ASC").fetchall()
    models = []
    for r in rows:
        item = dict(r)
        item["is_moe"] = bool(item.get("is_moe", 0))
        item["is_vision"] = bool(item.get("is_vision", 0))
        item["is_cached"] = bool(item.get("is_cached", 0))
        item["is_default_local"] = bool(item.get("is_default_local", 0))
        item["download_progress"] = progress_map.get(item["id"])
        models.append(item)

    if node_id and node_id != "local-self":
        nodes = scheduler.list_nodes()
        target_node = next((n for n in nodes if n["id"] == node_id), None)
        if not target_node:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found.")
        target_hw = target_node
        target_label = target_node["display_name"]
    else:
        target_hw = local_runtime.detect_hardware()
        target_label = f"{target_hw.get('hostname', 'This PC')} (This Host)"

    advised = advise_catalog(models, target_hw)
    return {
        "target_label": target_label,
        "hardware": {
            "gpu_name": target_hw.get("gpu_name", "CPU"),
            "backend": target_hw.get("backend", "cpu"),
            "vram_total_mb": int(target_hw.get("vram_total_mb") or 0),
            "ram_total_mb": int(target_hw.get("ram_total_mb") or 0),
        },
        "models": advised,
    }


@router.post("/models/resolve-hf")
async def resolve_hf_model(
    payload: ResolveHfRepoRequest,
    _admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    try:
        return await resolve_hf_repo_ggufs(payload.repo_or_url)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)[:250]) from exc


@router.post("/tools/test")
def admin_test_tool(
    payload: ToolCalculateRequest,
    _admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    try:
        return dispatch_tool(payload.tool, payload.params)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/ocr/status")
def admin_ocr_status(_admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    return get_ocr_status()


@router.get("/knowledge")
def admin_list_knowledge(_admin: dict[str, Any] = Depends(require_admin)) -> list[dict[str, Any]]:
    return list_knowledge_docs()


@router.post("/knowledge/upload", status_code=status.HTTP_201_CREATED)
async def admin_upload_knowledge(
    file: UploadFile = File(...),
    title: str = Query(default=""),
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    att = await parse_and_stage_upload(file, admin["id"])
    doc = index_document(
        title=title.strip() or att.filename,
        filename=att.filename,
        text=att.extracted_text,
        source_type="upload",
        created_by=admin["username"],
    )
    log_audit_event(
        action="KNOWLEDGE_DOC_UPLOADED",
        user_id=admin["id"],
        username=admin["username"],
        status="ok",
        detail_safe=f"doc={att.filename} chunks={doc['chunk_count']}",
    )
    return doc


@router.patch("/knowledge/{doc_id}/toggle")
def admin_toggle_knowledge(doc_id: str, _admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    updated = toggle_knowledge_doc(doc_id)
    if not updated:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    return updated


@router.delete("/knowledge/{doc_id}")
def admin_delete_knowledge(doc_id: str, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, str]:
    ok = delete_knowledge_doc(doc_id)
    if not ok:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    log_audit_event(
        action="KNOWLEDGE_DOC_DELETED",
        user_id=admin["id"],
        username=admin["username"],
        status="ok",
        detail_safe=f"doc_id={doc_id[:8]}",
    )
    return {"status": "deleted"}


@router.post("/knowledge/search")
def admin_search_knowledge(
    payload: KnowledgeSearchRequest,
    _admin: dict[str, Any] = Depends(require_admin),
) -> list[dict[str, Any]]:
    return hybrid_search(payload.query, top_k=payload.top_k)


@router.post("/models", status_code=status.HTTP_201_CREATED)
def add_custom_model(
    payload: ModelAddRequest,
    admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    mid = str(uuid.uuid4())
    with db_session() as conn:
        exists = conn.execute("SELECT 1 FROM models WHERE slug = ?", (payload.slug,)).fetchone()
        if exists:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Model slug already exists.")
        conn.execute(
            """
            INSERT INTO models (
                id, slug, display_name, filename, quantization, params_label, is_moe,
                size_bytes, min_ram_gb, min_vram_gb, download_url, sha256,
                is_cached, is_default_local, tier, family, active_params_label,
                is_vision, mmproj_filename, mmproj_url, arabic_score, quality_tier, supports_local
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?, ?, ?, ?, ?, 1)
            """,
            (
                mid,
                payload.slug,
                payload.display_name,
                payload.filename,
                payload.quantization,
                payload.params_label,
                1 if payload.is_moe else 0,
                payload.size_bytes,
                payload.min_ram_gb,
                payload.min_vram_gb,
                payload.download_url,
                payload.sha256,
                payload.tier,
                payload.family,
                payload.active_params_label or payload.params_label,
                1 if payload.is_vision else 0,
                payload.mmproj_filename,
                payload.mmproj_url,
                payload.arabic_score,
                payload.quality_tier,
            ),
        )
        row = conn.execute("SELECT * FROM models WHERE id = ?", (mid,)).fetchone()

    log_audit_event(
        action="MODEL_ADDED",
        user_id=admin["id"],
        username=admin["username"],
        status="ok",
        detail_safe=f"Added {payload.slug}",
    )
    return dict(row)


@router.post("/models/{model_id}/download")
async def download_model_to_cache(model_id: str, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    prog = start_model_download(model_id)
    log_audit_event(
        action="MODEL_CACHE_DOWNLOAD_STARTED",
        user_id=admin["id"],
        username=admin["username"],
        status="ok",
        detail_safe=f"model_id={model_id[:8]}",
    )
    return prog


@router.get("/models/downloads/status")
def models_download_status(_admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
    return list_all_download_progress()


@router.post("/models/{model_id}/set-default")
def set_default_model(model_id: str, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, str]:
    with db_session() as conn:
        row = conn.execute("SELECT slug FROM models WHERE id = ?", (model_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found.")
        conn.execute("UPDATE models SET is_default_local = 0")
        conn.execute("UPDATE models SET is_default_local = 1 WHERE id = ?", (model_id,))
    log_audit_event(
        action="DEFAULT_MODEL_CHANGED",
        user_id=admin["id"],
        username=admin["username"],
        status="ok",
        detail_safe=f"default={row['slug']}",
    )
    return {"status": "ok", "default_slug": row["slug"]}


@router.delete("/models/{model_id}")
def delete_model(model_id: str, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, str]:
    with db_session() as conn:
        cur = conn.execute("DELETE FROM models WHERE id = ?", (model_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found.")
    log_audit_event(
        action="MODEL_DELETED",
        user_id=admin["id"],
        username=admin["username"],
        status="ok",
        detail_safe=f"model_id={model_id[:8]}",
    )
    return {"status": "deleted"}


@router.post("/rpc/commands")
def rpc_pooling_commands(
    payload: RpcCommandRequest,
    _admin: dict[str, Any] = Depends(require_admin),
) -> dict[str, Any]:
    all_nodes = scheduler.list_nodes()
    selected = [n for n in all_nodes if n["id"] in payload.node_ids]
    if not selected:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No matching nodes selected.")
    return generate_rpc_commands(
        selected,
        model_filename=payload.model_filename,
        ctx_size=payload.ctx_size,
        port=payload.port,
        rpc_port=payload.rpc_port,
    )


@router.get("/audit")
def get_audit_logs(
    limit: int = Query(default=150, ge=1, le=1000),
    offset: int = Query(default=0, ge=0),
    route_path: str | None = None,
    action: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    username: str | None = None,
    _admin: dict[str, Any] = Depends(require_admin),
) -> list[dict[str, Any]]:
    return query_audit_logs(
        limit=limit,
        offset=offset,
        route_path=route_path,
        action=action,
        status=status_filter,
        username=username,
    )


@router.get("/audit/export")
def export_audit_logs(
    format: str = Query(default="csv", pattern="^(csv|json)$"),
    route_path: str | None = None,
    status_filter: str | None = Query(default=None, alias="status"),
    _admin: dict[str, Any] = Depends(require_admin),
) -> Response:
    rows = query_audit_logs(limit=5000, route_path=route_path, status=status_filter)
    if format == "json":
        return Response(
            content=json.dumps(rows, ensure_ascii=False, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": 'attachment; filename="sijaj-audit-logs.json"'},
        )
    csv_text = export_audit_csv(rows)
    return Response(
        content=csv_text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="sijaj-audit-logs.csv"'},
    )
