from __future__ import annotations

import csv
import io
import json
import uuid
from typing import Any

from gateway.app.db import db_session, utc_now_iso


def log_audit_event(
    *,
    action: str,
    user_id: str = "",
    username: str = "",
    route_path: str = "",
    node_id: str = "",
    provider_name: str = "",
    pii_counts: dict[str, int] | None = None,
    scaling_applied: bool = False,
    payload_tokens: int = 0,
    latency_ms: int = 0,
    tokens_per_sec: float = 0.0,
    status: str = "ok",
    detail_safe: str = "",
) -> str:
    """
    Zero-plaintext audit logger.
    NEVER accepts or stores raw prompt content, raw PII values, API keys, or linear scaling factor k.
    """
    event_id = f"EV-{uuid.uuid4().hex[:10].upper()}"
    safe_counts = {str(k): int(v) for k, v in (pii_counts or {}).items() if isinstance(v, (int, float))}
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO audit_logs (
                id, event_id, timestamp, user_id, username, action, route_path,
                node_id, provider_name, pii_counts_json, scaling_applied,
                payload_tokens, latency_ms, tokens_per_sec, status, detail_safe
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(uuid.uuid4()),
                event_id,
                utc_now_iso(),
                user_id,
                username,
                action,
                route_path,
                node_id,
                provider_name,
                json.dumps(safe_counts, ensure_ascii=False),
                1 if scaling_applied else 0,
                int(payload_tokens),
                int(latency_ms),
                round(float(tokens_per_sec), 2),
                status,
                detail_safe[:280],
            ),
        )
    return event_id


def query_audit_logs(
    *,
    limit: int = 200,
    offset: int = 0,
    route_path: str | None = None,
    action: str | None = None,
    status: str | None = None,
    username: str | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if route_path:
        clauses.append("route_path = ?")
        params.append(route_path)
    if action:
        clauses.append("action = ?")
        params.append(action)
    if status:
        clauses.append("status = ?")
        params.append(status)
    if username:
        clauses.append("username LIKE ?")
        params.append(f"%{username}%")

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sql = f"SELECT * FROM audit_logs {where_sql} ORDER BY timestamp DESC LIMIT ? OFFSET ?"
    params.extend([limit, offset])

    with db_session() as conn:
        rows = conn.execute(sql, params).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        try:
            item["pii_counts"] = json.loads(item.get("pii_counts_json") or "{}")
        except json.JSONDecodeError:
            item["pii_counts"] = {}
        item["scaling_applied"] = bool(item.get("scaling_applied", 0))
        result.append(item)
    return result


def export_audit_csv(rows: list[dict[str, Any]]) -> str:
    buf = io.StringIO()
    fields = [
        "event_id",
        "timestamp",
        "username",
        "action",
        "route_path",
        "node_id",
        "provider_name",
        "pii_counts_json",
        "scaling_applied",
        "payload_tokens",
        "latency_ms",
        "tokens_per_sec",
        "status",
        "detail_safe",
    ]
    writer = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buf.getvalue()
