from __future__ import annotations

import html as html_lib
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field

from gateway.app import config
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


class MicrosoftOAuthStartPayload(BaseModel):
    client_id: str = ""
    tenant_id: str = ""
    redirect_uri: str = ""


@router.get("/presets")
def get_presets() -> dict[str, Any]:
    return email_agent.PROVIDER_PRESETS


@router.get("/oauth/microsoft/defaults")
def get_ms_oauth_defaults(_user: dict[str, Any] = Depends(get_current_user)) -> dict[str, Any]:
    return {
        "default_client_id_configured": bool(config.AZURE_CLIENT_ID),
        "default_client_id": config.AZURE_CLIENT_ID,
        "default_tenant_id": config.AZURE_TENANT_ID,
        "default_redirect_uri": config.AZURE_REDIRECT_URI,
        "scopes": email_agent.MS_GRAPH_SCOPES,
    }


@router.post("/oauth/microsoft/start")
def start_ms_oauth(
    payload: MicrosoftOAuthStartPayload | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, str]:
    p = payload or MicrosoftOAuthStartPayload()
    return email_agent.start_microsoft_oauth(
        user["id"],
        client_id=p.client_id,
        tenant_id=p.tenant_id,
        redirect_uri=p.redirect_uri,
    )


@router.get("/oauth/microsoft/callback", response_class=HTMLResponse)
def ms_oauth_callback(
    code: str = Query(default=""),
    state: str = Query(default=""),
    error: str = Query(default=""),
    error_description: str = Query(default=""),
) -> HTMLResponse:
    if error:
        safe_err = html_lib.escape(error_description or error)
        return HTMLResponse(
            status_code=400,
            content=(
                "<!doctype html><html><body style='background:#09090B;color:#FAFAFA;font-family:sans-serif;padding:40px;'>"
                f"<h2 style='color:#EF4444;'>Microsoft OAuth Failed</h2><p>{safe_err}</p>"
                "<script>if(window.opener){window.opener.postMessage({type:'SIYAJ_OAUTH_ERR',error:"
                f"{html_lib.escape(repr(error_description or error))}"
                "},'*');}</script>"
                "<a href='/' style='color:#FAFAFA;'>Return to SIYAJ</a></body></html>"
            ),
        )
    if not code or not state:
        return HTMLResponse(
            status_code=400,
            content="<!doctype html><html><body style='background:#09090B;color:#FAFAFA;font-family:sans-serif;padding:40px;'>Missing code or state parameter.</body></html>",
        )
    try:
        cfg = email_agent.complete_microsoft_oauth(code, state)
        safe_email = html_lib.escape(str(cfg.get("email_address") or ""))
        return HTMLResponse(
            content=(
                "<!doctype html><html><body style='background:#09090B;color:#FAFAFA;font-family:sans-serif;padding:40px;text-align:center;'>"
                "<h2 style='color:#10B981;'>Connected to Microsoft Graph</h2>"
                f"<p>{safe_email} verified successfully. You can close this window.</p>"
                "<script>"
                "if(window.opener){window.opener.postMessage({type:'SIYAJ_OAUTH_OK',email:"
                f"'{safe_email}'"
                "},'*');setTimeout(()=>window.close(),900);}else{setTimeout(()=>location.href='/?email_oauth=ok',1200);}"
                "</script></body></html>"
            )
        )
    except HTTPException as exc:
        safe_detail = html_lib.escape(str(exc.detail))
        return HTMLResponse(
            status_code=exc.status_code,
            content=(
                "<!doctype html><html><body style='background:#09090B;color:#FAFAFA;font-family:sans-serif;padding:40px;'>"
                f"<h2 style='color:#EF4444;'>OAuth Verification Error</h2><p>{safe_detail}</p>"
                "<a href='/' style='color:#FAFAFA;'>Return to SIYAJ</a></body></html>"
            ),
        )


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


@router.post("/drafts/{draft_id}/edit")
def edit_draft(
    draft_id: str,
    payload: ApproveDraftPayload | None = None,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    overrides = payload.model_dump(exclude_none=True) if payload else {}
    return email_agent.edit_draft(user["id"], user["username"], draft_id, overrides=overrides)


@router.post("/drafts/{draft_id}/reject")
def reject_draft(
    draft_id: str,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    return email_agent.reject_draft(user["id"], draft_id, actor=user["username"])
