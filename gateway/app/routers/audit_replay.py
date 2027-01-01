from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Query, Response

from gateway.app.security import get_current_user
from gateway.app.services import audit_replay

router = APIRouter(prefix="/api/v1/audit", tags=["audit_replay"])


@router.get("/runs")
def list_runs(
    module: str | None = Query(default=None),
    status: str | None = Query(default=None),
    routing_mode: str | None = Query(default=None),
    date_from: str | None = Query(default=None),
    date_to: str | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    runs = audit_replay.list_audit_runs(
        user,
        module=module or None,
        verification_status=status or None,
        routing_mode=routing_mode or None,
        date_from=date_from or None,
        date_to=date_to or None,
        limit=limit,
        offset=offset,
    )
    return {"runs": runs, "count": len(runs)}


@router.get("/runs/{run_id}")
def get_run(
    run_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    # Local preview is never exported; for in-app authorized inspection only expose to owner/admin
    return audit_replay.get_audit_run_detail(run_id, user, include_local_preview=False)


@router.get("/runs/{run_id}/export")
def export_run(
    run_id: str,
    format: str = Query(default="json", pattern="^(json|html)$"),
    user: dict[str, Any] = Depends(get_current_user),
) -> Response:
    payload = audit_replay.build_export_payload(run_id, user)
    if format == "html":
        html_doc = audit_replay.render_printable_audit_html(payload)
        return Response(
            content=html_doc,
            media_type="text/html; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="sijaj-audit-{run_id}.html"'},
        )
    return Response(
        content=json.dumps(payload, ensure_ascii=False, indent=2, default=str),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="sijaj-audit-{run_id}.json"'},
    )
