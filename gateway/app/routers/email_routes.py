from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field

from gateway.app.security import get_current_user
from gateway.app.services import email_agent

router = APIRouter(prefix="/api/v1/user/email", tags=["email"])


class EmailConfigPayload(BaseModel):
    provider_preset: str = "gmail"
    email_address: str = Field(..., min_length=3, max_length=254)
    display_name: str = Field(default="", max_length=120)
    password: str = Field(default="", max_length=512)
    smtp_host: str = ""
    smtp_port: int | None = None
    smtp_security: str = ""
    imap_host: str = ""
    imap_port: int | None = None
    imap_security: str = ""
    is_active: bool = True


class EmailTestPayload(BaseModel):
    provider_preset: str | None = None
    email_address: str | None = None
    password: str | None = None
    smtp_host: str | None = None
    smtp_port: int | None = None
    smtp_security: str | None = None
    imap_host: str | None = None
    imap_port: int | None = None
    imap_security: str | None = None


class ApproveDraftPayload(BaseModel):
    to_addresses: list[str] | None = None
    cc_addresses: list[str] | None = None
    subject: str | None = None
    body_text: str | None = None


@router.get("/presets")
def get_presets() -> dict[str, Any]:
    return email_agent.PROVIDER_PRESETS


@router.get("/config")
def get_config(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    cfg = email_agent.get_user_email_config(user["id"])
    return {"configured": cfg is not None, "config": cfg}


@router.put("/config")
def save_config(
    payload: EmailConfigPayload,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cfg = email_agent.save_user_email_config(user["id"], payload.model_dump())
    return {"configured": True, "config": cfg}


@router.delete("/config")
def delete_config(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, str]:
    email_agent.delete_user_email_config(user["id"])
    return {"status": "disconnected"}


@router.post("/test")
def test_connection(
    payload: EmailTestPayload | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    override = None
    if payload is not None:
        raw = {k: v for k, v in payload.model_dump().items() if v is not None and v != ""}
        override = raw if raw else None
    return email_agent.test_email_connection(user["id"], override_payload=override)


@router.get("/inbox")
def get_inbox(
    limit: int = Query(default=15, ge=1, le=50),
    q: str = Query(default="", max_length=200),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    msgs = email_agent.fetch_inbox_messages(user["id"], limit=limit, query=q)
    return {"messages": msgs, "count": len(msgs)}


@router.get("/tracked")
def get_tracked(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    threads = email_agent.list_tracked_threads(user["id"])
    unread = sum(1 for t in threads if t.get("has_unread_reply"))
    return {"threads": threads, "unread_replies": unread}


@router.post("/tracked/sync")
def sync_tracked(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return email_agent.sync_inbox_and_replies(user["id"])


@router.post("/tracked/{thread_id}/read")
def mark_read(thread_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, str]:
    email_agent.mark_thread_read(user["id"], thread_id)
    return {"status": "ok"}


@router.get("/drafts")
def get_drafts(user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {"drafts": email_agent.list_user_drafts(user["id"])}


@router.post("/drafts/{draft_id}/approve")
def approve_draft(
    draft_id: str,
    payload: ApproveDraftPayload | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    overrides = payload.model_dump(exclude_none=True) if payload else {}
    return email_agent.approve_and_send_draft(user["id"], user["username"], draft_id, overrides=overrides)


@router.post("/drafts/{draft_id}/reject")
def reject_draft(
    draft_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return email_agent.reject_draft(user["id"], draft_id)
