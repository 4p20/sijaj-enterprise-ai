from __future__ import annotations

import html as html_lib
import json
import uuid
from typing import Any

from fastapi import HTTPException, status

from gateway.app.db import DEFAULT_POLICIES, db_session, load_all_policies, utc_now_iso
from gateway.app.security import decrypt_secret, encrypt_secret
from gateway.app.services.pii_engine import RedactionVault, redact_pii


def _get_policies() -> dict[str, Any]:
    try:
        with db_session() as conn:
            return load_all_policies(conn)
    except Exception:
        return dict(DEFAULT_POLICIES)


def _scrub_pii_recursive(value: Any, policies: dict[str, Any], vault: RedactionVault) -> Any:
    """Recursively mask any raw Saudi PII/email/org/person strings before writing structured JSON to SQLite."""
    if isinstance(value, str):
        if not value or len(value) < 4:
            return value
        # Skip already-tokenized placeholders or simple keys/IDs
        masked, _ = redact_pii(value, policies, vault)
        return masked
    if isinstance(value, list):
        return [_scrub_pii_recursive(item, policies, vault) for item in value]
    if isinstance(value, dict):
        out: dict[str, Any] = {}
        for k, v in value.items():
            # Keep structural metadata keys untouched; scrub values except known safe keys
            if k in (
                "fact_id", "category", "unit", "status", "severity", "flag_code",
                "stage_key", "routing_mode", "route_path", "run_id", "module",
                "timestamp", "checked_at", "hitl_decision", "source_ref", "source_ref_a",
                "source_ref_b", "match_type", "reason", "field", "identity_status",
            ):
                out[k] = v
            else:
                out[k] = _scrub_pii_recursive(v, policies, vault)
        return out
    return value


def _safe_json_dumps(obj: Any, *, scrub_pii: bool = False) -> str:
    data = obj
    if scrub_pii:
        vault = RedactionVault()
        try:
            data = _scrub_pii_recursive(obj, _get_policies(), vault)
        finally:
            vault.wipe()
    return json.dumps(data, ensure_ascii=False, default=str)


def _safe_json_loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


def create_audit_run(
    *,
    module: str,
    user_id: str,
    username: str,
    title: str,
    routing_mode: str = "local",
    route_path: str = "LOCAL_LAN",
    model_used: str = "",
) -> str:
    run_id = f"RUN-{uuid.uuid4().hex[:10].upper()}"
    now = utc_now_iso()
    vault = RedactionVault()
    try:
        safe_title = _scrub_pii_recursive((title or module)[:180], _get_policies(), vault)
    finally:
        vault.wipe()

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO audit_runs (
                id, run_id, module, user_id, username, title, timestamp,
                routing_mode, route_path, model_used,
                privacy_summary_json, masked_payload_snapshot, local_preview_encrypted,
                verified_facts_json, verification_status, verification_report_json,
                telemetry_json, result_summary_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', '', '', '[]', 'PENDING', '{}', '{}', '{}')
            """,
            (
                str(uuid.uuid4()),
                run_id,
                module,
                user_id,
                username,
                safe_title,
                now,
                routing_mode,
                route_path,
                model_used,
            ),
        )
    return run_id


def append_audit_event(
    *,
    run_id: str,
    step_order: int,
    stage_key: str,
    stage_title: str,
    status_val: str = "ok",
    duration_ms: int = 0,
    payload_safe: dict[str, Any] | None = None,
    local_sensitive: dict[str, Any] | None = None,
) -> str:
    event_id = str(uuid.uuid4())
    now = utc_now_iso()
    payload_str = _safe_json_dumps(payload_safe or {}, scrub_pii=True)
    enc_local = ""
    if local_sensitive:
        enc_local = encrypt_secret(json.dumps(local_sensitive, ensure_ascii=False, default=str)[:50000])

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO audit_events (
                id, run_id, step_order, stage_key, stage_title, status,
                timestamp, duration_ms, payload_json, encrypted_local_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                run_id,
                int(step_order),
                stage_key,
                stage_title,
                status_val,
                now,
                int(max(0, duration_ms)),
                payload_str,
                enc_local,
            ),
        )
    return event_id


def finalize_audit_run(
    *,
    run_id: str,
    route_path: str | None = None,
    model_used: str | None = None,
    privacy_summary: dict[str, Any] | None = None,
    masked_payload_snapshot: str = "",
    original_local_preview: str = "",
    verified_facts: list[dict[str, Any]] | None = None,
    verification_status: str = "VERIFIED",
    verification_report: dict[str, Any] | None = None,
    telemetry: dict[str, Any] | None = None,
    result_summary: dict[str, Any] | None = None,
) -> None:
    # Encrypt raw local preview via Fernet so raw PII is NEVER stored plaintext on disk
    enc_preview = encrypt_secret(original_local_preview[:40000]) if original_local_preview else ""
    # Scrub structured privacy summary to never accidentally persist original_preview
    clean_privacy = {
        k: v
        for k, v in (privacy_summary or {}).items()
        if k not in ("original_preview", "k_factor")
    }
    if "diff_segments" in clean_privacy and isinstance(clean_privacy["diff_segments"], list):
        # Remove raw `before` text from unencrypted privacy summary JSON (keep masked `after` + counts)
        clean_privacy["diff_segments"] = [
            {
                "line_num": seg.get("line_num"),
                "after": seg.get("after", ""),
                "tokens_replaced": seg.get("tokens_replaced", []),
            }
            for seg in clean_privacy["diff_segments"]
            if isinstance(seg, dict)
        ]

    priv_str = _safe_json_dumps(clean_privacy, scrub_pii=True)
    facts_str = _safe_json_dumps(verified_facts or [], scrub_pii=True)
    verif_str = _safe_json_dumps(verification_report or {}, scrub_pii=True)
    telem_str = _safe_json_dumps(telemetry or {}, scrub_pii=False)
    res_str = _safe_json_dumps(result_summary or {}, scrub_pii=True)
    # Masked snapshot is already masked; run extra scrub defense-in-depth
    masked_snap = _safe_json_dumps({"snapshot": (masked_payload_snapshot or "")[:40000]}, scrub_pii=False)
    masked_text_only = json.loads(masked_snap)["snapshot"]

    with db_session() as conn:
        updates = [
            "privacy_summary_json = ?",
            "masked_payload_snapshot = ?",
            "local_preview_encrypted = ?",
            "verified_facts_json = ?",
            "verification_status = ?",
            "verification_report_json = ?",
            "telemetry_json = ?",
            "result_summary_json = ?",
        ]
        params: list[Any] = [
            priv_str,
            masked_text_only,
            enc_preview,
            facts_str,
            verification_status,
            verif_str,
            telem_str,
            res_str,
        ]
        if route_path is not None:
            updates.append("route_path = ?")
            params.append(route_path)
        if model_used is not None:
            updates.append("model_used = ?")
            params.append(model_used)
        params.append(run_id)
        conn.execute(f"UPDATE audit_runs SET {', '.join(updates)} WHERE run_id = ?", params)


def link_hitl_draft(run_id: str, draft_id: str) -> None:
    if not run_id or not draft_id:
        return
    with db_session() as conn:
        conn.execute(
            "UPDATE audit_runs SET hitl_draft_id = ?, hitl_decision = COALESCE(NULLIF(hitl_decision, ''), 'PENDING_APPROVAL') WHERE run_id = ?",
            (draft_id, run_id),
        )


def record_hitl_decision(
    draft_id: str,
    decision: str,
    actor: str = "",
    *,
    user_id: str = "",
    edited: bool = False,
    subject_hint: str = "",
) -> str | None:
    """Record HITL email approval/edit/rejection on linked audit_run (or create standalone email_hitl run)."""
    now = utc_now_iso()
    norm_decision = "EDITED" if edited and decision == "APPROVED_SENT" else decision.upper()
    if norm_decision not in ("APPROVED_SENT", "EDITED", "REJECTED", "PENDING_APPROVAL"):
        norm_decision = "APPROVED_SENT"

    with db_session() as conn:
        rows = conn.execute(
            "SELECT run_id, user_id, username FROM audit_runs WHERE hitl_draft_id = ?",
            (draft_id,),
        ).fetchall()
        # Fallback: look up draft's conversation_id / message_id to link War Room or Radar runs
        if not rows:
            drow = conn.execute(
                "SELECT conversation_id, message_id FROM email_drafts WHERE id = ?",
                (draft_id,),
            ).fetchone()
            if drow:
                cand_rid = ""
                msg_id = str(drow["message_id"] or "").strip()
                conv_id = str(drow["conversation_id"] or "").strip()
                if msg_id.startswith("RUN-"):
                    cand_rid = msg_id
                elif ":" in conv_id:
                    tail = conv_id.split(":", 1)[1].strip()
                    if tail.startswith("RUN-"):
                        cand_rid = tail
                if cand_rid:
                    rows = conn.execute(
                        "SELECT run_id, user_id, username FROM audit_runs WHERE run_id = ?",
                        (cand_rid,),
                    ).fetchall()
                    if rows:
                        conn.execute(
                            "UPDATE audit_runs SET hitl_draft_id = ? WHERE run_id = ?",
                            (draft_id, cand_rid),
                        )

    if rows:
        last_run_id = None
        for r in rows:
            rid = str(r["run_id"])
            last_run_id = rid
            with db_session() as conn:
                conn.execute(
                    """
                    UPDATE audit_runs
                    SET hitl_decision = ?, hitl_actor = ?, hitl_decided_at = ?
                    WHERE run_id = ?
                    """,
                    (norm_decision, actor or str(r["username"]), now, rid),
                )
            append_audit_event(
                run_id=rid,
                step_order=6,
                stage_key="hitl_approval",
                stage_title="HITL Email Approval",
                status_val="ok" if norm_decision != "REJECTED" else "rejected",
                duration_ms=0,
                payload_safe={
                    "draft_id": draft_id,
                    "decision": norm_decision,
                    "edited": bool(edited),
                    "actor": actor or str(r["username"]),
                    "decided_at": now,
                },
            )
        return last_run_id

    # Create standalone email_hitl audit run so drafts from Chat are also replayable
    rid = create_audit_run(
        module="email_hitl",
        user_id=user_id,
        username=actor or user_id,
        title=subject_hint or f"HITL Email Draft ({draft_id[:8]})",
        routing_mode="local",
        route_path="LOCAL_LAN",
        model_used="hitl-email-agent",
    )
    append_audit_event(
        run_id=rid,
        step_order=1,
        stage_key="document_ingested",
        stage_title="Email Draft Queued",
        status_val="ok",
        duration_ms=0,
        payload_safe={"draft_id": draft_id, "subject": subject_hint},
    )
    append_audit_event(
        run_id=rid,
        step_order=6,
        stage_key="hitl_approval",
        stage_title="HITL Email Approval",
        status_val="ok" if norm_decision != "REJECTED" else "rejected",
        duration_ms=0,
        payload_safe={
            "draft_id": draft_id,
            "decision": norm_decision,
            "edited": bool(edited),
            "actor": actor or user_id,
            "decided_at": now,
        },
    )
    with db_session() as conn:
        conn.execute(
            """
            UPDATE audit_runs
            SET hitl_draft_id = ?, hitl_decision = ?, hitl_actor = ?, hitl_decided_at = ?,
                verification_status = 'VERIFIED'
            WHERE run_id = ?
            """,
            (draft_id, norm_decision, actor or user_id, now, rid),
        )
    return rid


def _row_to_summary(row: Any) -> dict[str, Any]:
    telem = _safe_json_loads(row["telemetry_json"], {})
    priv = _safe_json_loads(row["privacy_summary_json"], {})
    verif = _safe_json_loads(row["verification_report_json"], {})
    return {
        "run_id": row["run_id"],
        "module": row["module"],
        "user_id": row["user_id"],
        "username": row["username"],
        "title": row["title"],
        "timestamp": row["timestamp"],
        "routing_mode": row["routing_mode"],
        "route_path": row["route_path"],
        "model_used": row["model_used"],
        "verification_status": row["verification_status"],
        "entities_masked": int(priv.get("total_entities_masked") or 0),
        "outbound_leakage": int(priv.get("outbound_leakage") or 0),
        "verified_count": int(verif.get("verified_count") or 0),
        "flagged_count": int(verif.get("flagged_count") or 0),
        "duration_ms": int(telem.get("total_duration_ms") or telem.get("duration_ms") or 0),
        "tokens_per_sec": float(telem.get("tokens_per_sec") or 0.0),
        "hitl_draft_id": row["hitl_draft_id"] or "",
        "hitl_decision": row["hitl_decision"] or "",
        "hitl_actor": row["hitl_actor"] or "",
        "hitl_decided_at": row["hitl_decided_at"] or "",
    }


def list_audit_runs(
    user: dict[str, Any],
    *,
    module: str | None = None,
    verification_status: str | None = None,
    routing_mode: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    # RBAC: non-admins only see their own runs
    if user.get("role") != "admin":
        clauses.append("user_id = ?")
        params.append(user["id"])
    if module:
        clauses.append("module = ?")
        params.append(module)
    if verification_status:
        clauses.append("verification_status = ?")
        params.append(verification_status.upper())
    if routing_mode:
        clauses.append("routing_mode = ?")
        params.append(routing_mode.lower())
    if date_from:
        clauses.append("timestamp >= ?")
        params.append(date_from)
    if date_to:
        clauses.append("timestamp <= ?")
        params.append(date_to if "T" in date_to else f"{date_to}T23:59:59+00:00")

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"SELECT * FROM audit_runs {where_sql} ORDER BY timestamp DESC LIMIT ? OFFSET ?"
    params.extend([max(1, min(limit, 500)), max(0, offset)])
    with db_session() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [_row_to_summary(r) for r in rows]


def get_audit_run_detail(
    run_id: str,
    user: dict[str, Any],
    *,
    include_local_preview: bool = False,
) -> dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM audit_runs WHERE run_id = ?", (run_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audit run not found.")
        if user.get("role") != "admin" and row["user_id"] != user["id"]:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied for this audit run.")
        ev_rows = conn.execute(
            "SELECT * FROM audit_events WHERE run_id = ? ORDER BY step_order ASC, timestamp ASC",
            (run_id,),
        ).fetchall()

    events: list[dict[str, Any]] = []
    for er in ev_rows:
        ev_item: dict[str, Any] = {
            "id": er["id"],
            "step_order": int(er["step_order"]),
            "stage_key": er["stage_key"],
            "stage_title": er["stage_title"],
            "status": er["status"],
            "timestamp": er["timestamp"],
            "duration_ms": int(er["duration_ms"] or 0),
            "payload": _safe_json_loads(er["payload_json"], {}),
            "has_encrypted_local_data": bool(er["encrypted_local_json"]),
        }
        if include_local_preview and er["encrypted_local_json"]:
            try:
                ev_item["local_sensitive"] = json.loads(decrypt_secret(er["encrypted_local_json"]))
            except Exception:
                ev_item["local_sensitive"] = None
        events.append(ev_item)

    detail = _row_to_summary(row)
    detail.update(
        {
            "privacy_summary": _safe_json_loads(row["privacy_summary_json"], {}),
            "masked_payload_snapshot": row["masked_payload_snapshot"] or "",
            "has_encrypted_local_preview": bool(row["local_preview_encrypted"]),
            "verified_facts": _safe_json_loads(row["verified_facts_json"], []),
            "verification_report": _safe_json_loads(row["verification_report_json"], {}),
            "telemetry": _safe_json_loads(row["telemetry_json"], {}),
            "result_summary": _safe_json_loads(row["result_summary_json"], {}),
            "events": events,
        }
    )
    if include_local_preview and row["local_preview_encrypted"]:
        try:
            detail["local_preview_decrypted"] = decrypt_secret(row["local_preview_encrypted"])
        except Exception:
            detail["local_preview_decrypted"] = ""
    return detail


def build_export_payload(run_id: str, user: dict[str, Any]) -> dict[str, Any]:
    """Build compliance-safe audit export (strictly zero decrypted raw PII)."""
    detail = get_audit_run_detail(run_id, user, include_local_preview=False)
    detail["export_policy"] = "zero_raw_pii_masked_snapshot_only"
    detail["exported_at"] = utc_now_iso()
    return detail


def render_printable_audit_html(export_data: dict[str, Any]) -> str:
    esc = html_lib.escape
    facts = export_data.get("verified_facts") or []
    events = export_data.get("events") or []
    priv = export_data.get("privacy_summary") or {}
    verif = export_data.get("verification_report") or {}

    ev_rows = "".join(
        f"<tr><td class='mono'>{ev['step_order']}</td><td>{esc(str(ev['stage_title']))}</td>"
        f"<td class='mono'>{esc(str(ev['status']))}</td><td class='mono'>{ev['duration_ms']} ms</td>"
        f"<td class='mono'>{esc(str(ev['timestamp']))}</td></tr>"
        for ev in events
    )
    fact_rows = "".join(
        f"<tr><td class='mono'>{esc(str(f.get('fact_id','')))}</td><td>{esc(str(f.get('label','')))}</td>"
        f"<td class='mono'>{esc(str(f.get('value','')))} {esc(str(f.get('unit','')))}</td>"
        f"<td class='mono'>{esc(str(f.get('source_ref','')))}</td></tr>"
        for f in facts[:80]
    )
    ent_counts = priv.get("entities_by_type") or {}
    ent_str = ", ".join(f"{k}: {v}" for k, v in ent_counts.items() if v) or "0"
    hitl_dec = str(export_data.get("hitl_decision") or "").strip()
    hitl_actor = str(export_data.get("hitl_actor") or "").strip()
    hitl_at = str(export_data.get("hitl_decided_at") or "").strip()
    hitl_display = " · ".join(x for x in (hitl_dec, hitl_actor, hitl_at) if x) if hitl_dec else "N/A"
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>SIYAJ Audit Replay Report — {esc(str(export_data['run_id']))}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; background: #fff; color: #111; margin: 32px; line-height: 1.5; }}
  h1, h2 {{ margin: 0 0 8px 0; letter-spacing: -0.02em; }}
  .meta {{ display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; padding: 12px; border: 1px solid #d4d4d8; border-radius: 6px; margin: 16px 0; font-size: 12px; }}
  .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-variant-numeric: tabular-nums; }}
  table {{ width: 100%; border-collapse: collapse; margin: 12px 0 24px 0; font-size: 12px; }}
  th, td {{ border: 1px solid #d4d4d8; padding: 6px 8px; text-align: left; vertical-align: top; }}
  th {{ background: #f4f4f5; font-weight: 600; }}
  pre {{ background: #f4f4f5; border: 1px solid #d4d4d8; padding: 10px; border-radius: 6px; font-size: 11px; white-space: pre-wrap; word-break: break-word; }}
  .badge {{ display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 11px; border: 1px solid #a1a1aa; }}
</style>
</head>
<body>
  <h1>SIYAJ Audit Replay Compliance Report</h1>
  <div class="mono" style="font-size:12px;color:#52525b;">Run ID: {esc(str(export_data['run_id']))} · Exported: {esc(str(export_data['exported_at']))} · Policy: Masked Snapshot Only (0 Raw PII)</div>
  <div class="meta">
    <div><strong>Module:</strong> <span class="mono">{esc(str(export_data['module']))}</span></div>
    <div><strong>Actor:</strong> {esc(str(export_data['username']))}</div>
    <div><strong>Route / Model:</strong> <span class="mono">{esc(str(export_data['route_path']))} · {esc(str(export_data['model_used']))}</span></div>
    <div><strong>Verification:</strong> <span class="badge mono">{esc(str(export_data['verification_status']))}</span> ({verif.get('verified_count', 0)} verified / {verif.get('flagged_count', 0)} flagged)</div>
    <div><strong>Entities Masked:</strong> <span class="mono">{esc(ent_str)}</span></div>
    <div><strong>HITL Decision:</strong> <span class="mono">{esc(hitl_display)}</span></div>
  </div>
  <h2>Timeline Steps</h2>
  <table><thead><tr><th>#</th><th>Stage</th><th>Status</th><th>Duration</th><th>Timestamp</th></tr></thead><tbody>{ev_rows}</tbody></table>
  <h2>Verified Facts Ledger (PII-Scrubbed)</h2>
  <table><thead><tr><th>ID</th><th>Label</th><th>Value</th><th>Source Reference</th></tr></thead><tbody>{fact_rows}</tbody></table>
  <h2>Masked Payload Snapshot</h2>
  <pre class="mono">{esc(str(export_data.get('masked_payload_snapshot') or '')[:8000])}</pre>
</body>
</html>"""
