from __future__ import annotations

import base64
import email
import hashlib
import html
import imaplib
import json
import re
import secrets
import smtplib
import ssl
import time
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone
from email.header import decode_header
from email.message import EmailMessage
from email.utils import make_msgid, parseaddr
from typing import Any

import httpx
from fastapi import HTTPException, status

from gateway.app import config
from gateway.app.db import db_session, utc_now_iso
from gateway.app.security import decrypt_secret, encrypt_secret
from gateway.app.services.audit import log_audit_event

MS_GRAPH_BASE = "https://graph.microsoft.com/v1.0"
MS_GRAPH_SCOPES = "offline_access User.Read Mail.ReadWrite Mail.Send"
_OAUTH_STATE_TTL_SECONDS = 600
_OAUTH_STATE_STORE: dict[str, dict[str, Any]] = {}

PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "gmail": {
        "smtp_host": "smtp.gmail.com",
        "smtp_port": 587,
        "smtp_security": "starttls",
        "imap_host": "imap.gmail.com",
        "imap_port": 993,
        "imap_security": "ssl",
    },
    "outlook_oauth": {
        "smtp_host": "",
        "smtp_port": 587,
        "smtp_security": "starttls",
        "imap_host": "",
        "imap_port": 993,
        "imap_security": "ssl",
    },
    "outlook": {
        "smtp_host": "smtp.office365.com",
        "smtp_port": 587,
        "smtp_security": "starttls",
        "imap_host": "outlook.office365.com",
        "imap_port": 993,
        "imap_security": "ssl",
    },
    "custom": {
        "smtp_host": "",
        "smtp_port": 587,
        "smtp_security": "starttls",
        "imap_host": "",
        "imap_port": 993,
        "imap_security": "ssl",
    },
}

_DRAFT_TAG_RE = re.compile(r"<SIYAJ_EMAIL_DRAFT>\s*(\{[\s\S]*?\})\s*</SIYAJ_EMAIL_DRAFT>", re.IGNORECASE)
_INBOX_INTENT_RE = re.compile(
    r"(إيميل|ايميل|الإيميلات|الايميلات|البريد|بريدي|الردود|هل رد|تابع الرد|صندوق الوارد|inbox|emails?|replies|replied|follow[\s\-]?up|mail)",
    re.IGNORECASE,
)


def detect_inbox_intent(prompt: str) -> bool:
    return bool(_INBOX_INTENT_RE.search(prompt or ""))


def _prune_oauth_states() -> None:
    now = time.time()
    expired = [k for k, v in _OAUTH_STATE_STORE.items() if now - float(v.get("created_at", 0)) > _OAUTH_STATE_TTL_SECONDS]
    for k in expired:
        _OAUTH_STATE_STORE.pop(k, None)


def _decode_mime_header(value: str | None) -> str:
    if not value:
        return ""
    parts: list[str] = []
    for chunk, charset in decode_header(value):
        if isinstance(chunk, bytes):
            enc = charset or "utf-8"
            try:
                parts.append(chunk.decode(enc, errors="replace"))
            except LookupError:
                parts.append(chunk.decode("utf-8", errors="replace"))
        else:
            parts.append(str(chunk))
    return "".join(parts).strip()


def _strip_html(raw_html: str) -> str:
    txt = re.sub(r"<(script|style)[^>]*>[\s\S]*?</\1>", " ", raw_html, flags=re.IGNORECASE)
    txt = re.sub(r"<br\s*/?>", "\n", txt, flags=re.IGNORECASE)
    txt = re.sub(r"</p\s*>", "\n\n", txt, flags=re.IGNORECASE)
    txt = re.sub(r"<[^>]+>", " ", txt)
    txt = html.unescape(txt)
    txt = re.sub(r"[ \t]{2,}", " ", txt)
    txt = re.sub(r"\n{3,}", "\n\n", txt)
    return txt.strip()


def _extract_email_body(msg: email.message.Message) -> str:
    if msg.is_multipart():
        plain_parts: list[str] = []
        html_parts: list[str] = []
        for part in msg.walk():
            cdisp = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in cdisp:
                continue
            ctype = part.get_content_type()
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            charset = part.get_content_charset() or "utf-8"
            try:
                decoded = payload.decode(charset, errors="replace")
            except LookupError:
                decoded = payload.decode("utf-8", errors="replace")
            if ctype == "text/plain":
                plain_parts.append(decoded)
            elif ctype == "text/html":
                html_parts.append(decoded)
        if plain_parts:
            return "\n".join(plain_parts).strip()
        if html_parts:
            return _strip_html("\n".join(html_parts))
        return ""

    payload = msg.get_payload(decode=True)
    if payload is None:
        return str(msg.get_payload() or "").strip()
    charset = msg.get_content_charset() or "utf-8"
    try:
        decoded = payload.decode(charset, errors="replace")
    except LookupError:
        decoded = payload.decode("utf-8", errors="replace")
    if msg.get_content_type() == "text/html":
        return _strip_html(decoded)
    return decoded.strip()


def _normalize_subject(subj: str) -> str:
    s = (subj or "").strip().lower()
    while True:
        new_s = re.sub(r"^(?:re|fwd?|رد|تحويل|إعادة\s*إرسال)\s*[:：\-]\s*", "", s, flags=re.IGNORECASE).strip()
        if new_s == s:
            break
        s = new_s
    return re.sub(r"\s+", " ", s)


def _clean_exception_message(exc: Exception) -> str:
    """Decode bytes args and strip Python byte-literal wrappers like b'...'."""
    if getattr(exc, "args", None):
        decoded_parts: list[str] = []
        for a in exc.args:
            if isinstance(a, bytes):
                decoded_parts.append(a.decode("utf-8", errors="replace"))
            else:
                decoded_parts.append(str(a))
        raw = " ".join(p for p in decoded_parts if p).strip()
    else:
        raw = str(exc).strip()
    # Unwrap literal b'...' / b"..."
    raw = re.sub(r"""b(['"])(.*?)\1""", r"\2", raw)
    return re.sub(r"\s+", " ", raw).strip()


def _friendly_email_error(exc: Exception, proto: str) -> str:
    """Return a clean human-readable error WITHOUT duplicating the protocol prefix (SMTP/IMAP)."""
    msg = _clean_exception_message(exc)
    low = msg.lower()
    if "basic authentication is disabled" in low:
        return (
            "Basic authentication is disabled by Microsoft. Use Outlook OAuth 2.0 (Sign in with Microsoft). / "
            "المصادقة الأساسية معطلة من Microsoft — استخدم تسجيل الدخول عبر Microsoft OAuth 2.0."
        )
    if (
        "authenticationfailed" in low
        or "535" in low
        or "username and password not accepted" in low
        or "invalid credentials" in low
        or ("bad" in low and "login" in low)
    ):
        return (
            "Authentication failed (check Email & App Password). / "
            "فشل تسجيل الدخول (تأكد من الإيميل وكلمة مرور التطبيقات)."
        )
    if "timed out" in low or "timeout" in low:
        return "Connection timed out (host/port may be blocked). / انتهت مهلة الاتصال."
    if "connection refused" in low or "10061" in low:
        return "Connection refused by server. / تم رفض الاتصال بالخادم."
    # Strip any redundant leading "SMTP " / "IMAP " / "SMTP error:" from raw message
    msg = re.sub(rf"^(?:{re.escape(proto)}|SMTP|IMAP)\s*(?:error)?[:：]?\s*", "", msg, flags=re.IGNORECASE).strip()
    return msg[:220]


def _safe_config_dict(row: Any) -> dict[str, Any]:
    keys = set(row.keys()) if hasattr(row, "keys") else set(row)
    preset = row["provider_preset"]
    has_pw = bool(row["encrypted_password"]) if "encrypted_password" in keys else False
    has_oauth = bool(row["encrypted_access_token"] or row["encrypted_refresh_token"]) if "encrypted_access_token" in keys else False
    auth_status = str(row["auth_status"]) if "auth_status" in keys and row["auth_status"] else (
        "verified" if row["last_verified_at"] else "unverified"
    )
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "email_address": row["email_address"],
        "display_name": row["display_name"] or "",
        "provider_preset": preset,
        "smtp_host": row["smtp_host"] or "",
        "smtp_port": int(row["smtp_port"] or 587),
        "smtp_security": row["smtp_security"] or "starttls",
        "imap_host": row["imap_host"] or "",
        "imap_port": int(row["imap_port"] or 993),
        "imap_security": row["imap_security"] or "ssl",
        "oauth_client_id": str(row["oauth_client_id"] or "") if "oauth_client_id" in keys else "",
        "oauth_tenant_id": str(row["oauth_tenant_id"] or "common") if "oauth_tenant_id" in keys else "common",
        "has_password": has_pw,
        "has_oauth_token": has_oauth,
        "token_expires_at": row["token_expires_at"] if "token_expires_at" in keys else None,
        "auth_status": auth_status,
        "is_active": bool(row["is_active"]),
        "last_verified_at": row["last_verified_at"],
        "last_sync_at": row["last_sync_at"],
        "updated_at": row["updated_at"],
    }


def _get_raw_account(user_id: str) -> dict[str, Any] | None:
    with db_session() as conn:
        row = conn.execute(
            "SELECT * FROM user_email_accounts WHERE user_id = ? LIMIT 1",
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


def get_user_email_config(user_id: str) -> dict[str, Any] | None:
    row = _get_raw_account(user_id)
    if not row:
        return None
    return _safe_config_dict(row)


def save_user_email_config(user_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    preset = str(payload.get("provider_preset") or "gmail").lower().strip()
    if preset not in PROVIDER_PRESETS:
        preset = "custom"
    defaults = PROVIDER_PRESETS[preset]

    email_address = str(payload.get("email_address") or "").strip()
    if not email_address or "@" not in email_address:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Valid email_address is required.")

    smtp_host = str(payload.get("smtp_host") or defaults["smtp_host"]).strip()
    smtp_port = int(payload.get("smtp_port") or defaults["smtp_port"])
    smtp_security = str(payload.get("smtp_security") or defaults["smtp_security"]).lower().strip()
    if smtp_security not in ("starttls", "ssl"):
        smtp_security = "starttls"

    imap_host = str(payload.get("imap_host") or defaults["imap_host"]).strip()
    imap_port = int(payload.get("imap_port") or defaults["imap_port"])
    imap_security = str(payload.get("imap_security") or defaults["imap_security"]).lower().strip()
    if imap_security not in ("ssl", "starttls"):
        imap_security = "ssl"

    if preset != "outlook_oauth" and (not smtp_host or not imap_host):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="SMTP host and IMAP host are required.")

    display_name = str(payload.get("display_name") or "").strip()
    raw_password = str(payload.get("password") or "")
    existing = _get_raw_account(user_id)

    if preset == "outlook_oauth":
        encrypted_pw = existing.get("encrypted_password", "") if existing else ""
    elif raw_password:
        encrypted_pw = encrypt_secret(raw_password)
    elif existing and existing.get("encrypted_password"):
        encrypted_pw = str(existing["encrypted_password"])
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email App Password is required.")

    now = utc_now_iso()
    is_active = 1 if payload.get("is_active", True) else 0
    # Reset auth_status to unverified whenever credentials/hosts are saved manually
    with db_session() as conn:
        if existing:
            conn.execute(
                """
                UPDATE user_email_accounts SET
                    email_address = ?, display_name = ?, provider_preset = ?,
                    smtp_host = ?, smtp_port = ?, smtp_security = ?,
                    imap_host = ?, imap_port = ?, imap_security = ?,
                    encrypted_password = ?, auth_status = 'unverified',
                    last_verified_at = NULL, is_active = ?, updated_at = ?
                WHERE user_id = ?
                """,
                (
                    email_address, display_name, preset,
                    smtp_host, smtp_port, smtp_security,
                    imap_host, imap_port, imap_security,
                    encrypted_pw, is_active, now, user_id,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO user_email_accounts (
                    id, user_id, email_address, display_name, provider_preset,
                    smtp_host, smtp_port, smtp_security,
                    imap_host, imap_port, imap_security,
                    encrypted_password, auth_status, is_active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unverified', ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()), user_id, email_address, display_name, preset,
                    smtp_host, smtp_port, smtp_security,
                    imap_host, imap_port, imap_security,
                    encrypted_pw, is_active, now, now,
                ),
            )
        row = conn.execute("SELECT * FROM user_email_accounts WHERE user_id = ?", (user_id,)).fetchone()
    return _safe_config_dict(row)


def delete_user_email_config(user_id: str) -> None:
    with db_session() as conn:
        conn.execute("DELETE FROM user_email_accounts WHERE user_id = ?", (user_id,))


def _set_account_auth_status(user_id: str, auth_status: str, verified: bool = False) -> None:
    now = utc_now_iso()
    with db_session() as conn:
        if verified:
            conn.execute(
                "UPDATE user_email_accounts SET auth_status = ?, last_verified_at = ?, updated_at = ? WHERE user_id = ?",
                (auth_status, now, now, user_id),
            )
        else:
            conn.execute(
                "UPDATE user_email_accounts SET auth_status = ?, updated_at = ? WHERE user_id = ?",
                (auth_status, now, user_id),
            )


# --- Microsoft OAuth 2.0 (PKCE) & Graph API ---


def start_microsoft_oauth(
    user_id: str,
    *,
    client_id: str = "",
    tenant_id: str = "",
    redirect_uri: str = "",
) -> dict[str, str]:
    """Generate PKCE S256 authorize URL for Microsoft identity platform v2.0."""
    _prune_oauth_states()
    cid = (client_id or config.AZURE_CLIENT_ID or "").strip()
    if not cid:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="AZURE_CLIENT_ID is required. Enter your Azure App Registration Client ID or set AZURE_CLIENT_ID env var.",
        )
    tid = (tenant_id or config.AZURE_TENANT_ID or "common").strip() or "common"
    ruri = (redirect_uri or config.AZURE_REDIRECT_URI).strip()

    code_verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(code_verifier.encode("ascii")).digest()
    code_challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    state = secrets.token_urlsafe(24)

    _OAUTH_STATE_STORE[state] = {
        "user_id": user_id,
        "code_verifier": code_verifier,
        "client_id": cid,
        "tenant_id": tid,
        "redirect_uri": ruri,
        "created_at": time.time(),
    }

    params = {
        "client_id": cid,
        "response_type": "code",
        "redirect_uri": ruri,
        "response_mode": "query",
        "scope": MS_GRAPH_SCOPES,
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
        "prompt": "select_account",
    }
    authorize_url = f"https://login.microsoftonline.com/{urllib.parse.quote(tid)}/oauth2/v2.0/authorize?{urllib.parse.urlencode(params)}"
    return {"authorize_url": authorize_url, "state": state, "redirect_uri": ruri}


def complete_microsoft_oauth(code: str, state: str) -> dict[str, Any]:
    """Exchange PKCE auth code for Microsoft Graph tokens and store them Fernet-encrypted."""
    _prune_oauth_states()
    entry = _OAUTH_STATE_STORE.pop(state, None)
    if not entry:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired OAuth state. Please retry Sign in with Microsoft.",
        )

    user_id = str(entry["user_id"])
    cid = str(entry["client_id"])
    tid = str(entry["tenant_id"])
    ruri = str(entry["redirect_uri"])
    verifier = str(entry["code_verifier"])

    token_url = f"https://login.microsoftonline.com/{urllib.parse.quote(tid)}/oauth2/v2.0/token"
    form_data: dict[str, str] = {
        "client_id": cid,
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": ruri,
        "code_verifier": verifier,
        "scope": MS_GRAPH_SCOPES,
    }
    if config.AZURE_CLIENT_SECRET:
        form_data["client_secret"] = config.AZURE_CLIENT_SECRET

    try:
        resp = httpx.post(token_url, data=form_data, timeout=20.0)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Microsoft token exchange failed: {_clean_exception_message(exc)}",
        ) from exc

    if resp.status_code >= 400:
        err_txt = resp.text[:300]
        try:
            err_json = resp.json()
            err_txt = str(err_json.get("error_description") or err_json.get("error") or err_txt)
        except Exception:
            pass
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Microsoft OAuth token error: {err_txt}",
        )

    tok = resp.json()
    access_token = str(tok.get("access_token") or "")
    refresh_token = str(tok.get("refresh_token") or "")
    expires_in = int(tok.get("expires_in") or 3600)
    if not access_token:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Microsoft did not return an access_token.")

    # Resolve mailbox address & display name from Graph /me
    me_resp = httpx.get(
        f"{MS_GRAPH_BASE}/me?$select=mail,userPrincipalName,displayName",
        headers={"Authorization": f"Bearer {access_token}"},
        timeout=15.0,
    )
    if me_resp.status_code >= 400:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Microsoft Graph /me failed ({me_resp.status_code}): {me_resp.text[:200]}",
        )
    me = me_resp.json()
    email_addr = str(me.get("mail") or me.get("userPrincipalName") or "").strip()
    display_name = str(me.get("displayName") or "").strip()
    if not email_addr:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Microsoft profile returned no email address.")

    enc_access = encrypt_secret(access_token)
    enc_refresh = encrypt_secret(refresh_token) if refresh_token else ""
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat()
    now = utc_now_iso()

    existing = _get_raw_account(user_id)
    with db_session() as conn:
        if existing:
            conn.execute(
                """
                UPDATE user_email_accounts SET
                    email_address = ?, display_name = ?, provider_preset = 'outlook_oauth',
                    smtp_host = '', imap_host = '',
                    oauth_client_id = ?, oauth_tenant_id = ?,
                    encrypted_access_token = ?,
                    encrypted_refresh_token = CASE WHEN ? != '' THEN ? ELSE encrypted_refresh_token END,
                    token_expires_at = ?, auth_status = 'verified',
                    last_verified_at = ?, is_active = 1, updated_at = ?
                WHERE user_id = ?
                """,
                (
                    email_addr, display_name,
                    cid, tid,
                    enc_access, enc_refresh, enc_refresh,
                    expires_at, now, now, user_id,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO user_email_accounts (
                    id, user_id, email_address, display_name, provider_preset,
                    smtp_host, smtp_port, smtp_security,
                    imap_host, imap_port, imap_security,
                    encrypted_password, oauth_client_id, oauth_tenant_id,
                    encrypted_access_token, encrypted_refresh_token, token_expires_at,
                    auth_status, is_active, last_verified_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'outlook_oauth', '', 587, 'starttls', '', 993, 'ssl', '', ?, ?, ?, ?, ?, 'verified', 1, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()), user_id, email_addr, display_name,
                    cid, tid, enc_access, enc_refresh, expires_at,
                    now, now, now,
                ),
            )
        row = conn.execute("SELECT * FROM user_email_accounts WHERE user_id = ?", (user_id,)).fetchone()
    return _safe_config_dict(row)


def _ensure_graph_access_token(account: dict[str, Any]) -> str:
    """Return a valid Graph API access token, auto-refreshing via refresh_token when near expiry."""
    enc_access = str(account.get("encrypted_access_token") or "")
    enc_refresh = str(account.get("encrypted_refresh_token") or "")
    expires_raw = str(account.get("token_expires_at") or "").strip()

    needs_refresh = not enc_access
    if expires_raw:
        try:
            exp_dt = datetime.fromisoformat(expires_raw.replace("Z", "+00:00"))
            if exp_dt.tzinfo is None:
                exp_dt = exp_dt.replace(tzinfo=timezone.utc)
            if (exp_dt - datetime.now(timezone.utc)).total_seconds() < 120:
                needs_refresh = True
        except Exception:
            needs_refresh = True

    if not needs_refresh:
        return decrypt_secret(enc_access)

    if not enc_refresh:
        raise RuntimeError("Microsoft OAuth token expired and no refresh token is saved. Please sign in again.")

    cid = str(account.get("oauth_client_id") or config.AZURE_CLIENT_ID or "").strip()
    tid = str(account.get("oauth_tenant_id") or config.AZURE_TENANT_ID or "common").strip() or "common"
    refresh_token = decrypt_secret(enc_refresh)

    token_url = f"https://login.microsoftonline.com/{urllib.parse.quote(tid)}/oauth2/v2.0/token"
    form_data: dict[str, str] = {
        "client_id": cid,
        "grant_type": "refresh_token",
        "refresh_token": refresh_token,
        "scope": MS_GRAPH_SCOPES,
    }
    if config.AZURE_CLIENT_SECRET:
        form_data["client_secret"] = config.AZURE_CLIENT_SECRET

    resp = httpx.post(token_url, data=form_data, timeout=20.0)
    if resp.status_code >= 400:
        raise RuntimeError(f"Microsoft token refresh failed ({resp.status_code}). Please reconnect Outlook OAuth.")

    tok = resp.json()
    new_access = str(tok.get("access_token") or "")
    new_refresh = str(tok.get("refresh_token") or "")
    expires_in = int(tok.get("expires_in") or 3600)
    if not new_access:
        raise RuntimeError("Microsoft token refresh returned empty access_token.")

    new_enc_access = encrypt_secret(new_access)
    new_enc_refresh = encrypt_secret(new_refresh) if new_refresh else enc_refresh
    new_exp = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat()
    with db_session() as conn:
        conn.execute(
            """
            UPDATE user_email_accounts SET
                encrypted_access_token = ?, encrypted_refresh_token = ?,
                token_expires_at = ?, updated_at = ?
            WHERE user_id = ?
            """,
            (new_enc_access, new_enc_refresh, new_exp, utc_now_iso(), account["user_id"]),
        )
    return new_access


def _graph_test_connection(account: dict[str, Any]) -> dict[str, Any]:
    t0 = time.perf_counter()
    try:
        token = _ensure_graph_access_token(account)
        headers = {"Authorization": f"Bearer {token}"}
        me_r = httpx.get(f"{MS_GRAPH_BASE}/me?$select=mail,userPrincipalName", headers=headers, timeout=15.0)
        if me_r.status_code >= 400:
            raise RuntimeError(f"Graph /me HTTP {me_r.status_code}: {me_r.text[:160]}")
        mb_r = httpx.get(
            f"{MS_GRAPH_BASE}/me/mailFolders/inbox?$select=totalItemCount",
            headers=headers,
            timeout=15.0,
        )
        inbox_count = 0
        if mb_r.status_code == 200:
            inbox_count = int(mb_r.json().get("totalItemCount") or 0)
        ms = int((time.perf_counter() - t0) * 1000)
        _set_account_auth_status(account["user_id"], "verified", verified=True)
        return {
            "smtp_ok": True,
            "smtp_ms": ms,
            "smtp_error": "",
            "imap_ok": True,
            "imap_ms": ms,
            "imap_error": "",
            "inbox_message_count": inbox_count,
            "transport": "microsoft_graph",
        }
    except Exception as exc:
        ms = int((time.perf_counter() - t0) * 1000)
        err = _clean_exception_message(exc)[:220]
        _set_account_auth_status(account["user_id"], "failed", verified=False)
        return {
            "smtp_ok": False,
            "smtp_ms": ms,
            "smtp_error": err,
            "imap_ok": False,
            "imap_ms": ms,
            "imap_error": err,
            "inbox_message_count": 0,
            "transport": "microsoft_graph",
        }


def _graph_send_mail(
    account: dict[str, Any],
    *,
    to_list: list[str],
    cc_list: list[str],
    subject: str,
    body_text: str,
    rfc_msg_id: str,
) -> None:
    token = _ensure_graph_access_token(account)
    msg_obj: dict[str, Any] = {
        "subject": subject,
        "body": {"contentType": "Text", "content": body_text},
        "toRecipients": [{"emailAddress": {"address": a}} for a in to_list],
        "internetMessageHeaders": [{"name": "X-Siyaj-Tracking-Id", "value": rfc_msg_id}],
    }
    if cc_list:
        msg_obj["ccRecipients"] = [{"emailAddress": {"address": a}} for a in cc_list]

    resp = httpx.post(
        f"{MS_GRAPH_BASE}/me/sendMail",
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"message": msg_obj, "saveToSentItems": True},
        timeout=20.0,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"Microsoft Graph sendMail HTTP {resp.status_code}: {resp.text[:220]}")


def _graph_fetch_inbox(account: dict[str, Any], limit: int = 15, query: str = "") -> list[dict[str, Any]]:
    token = _ensure_graph_access_token(account)
    scan_limit = max(limit, 40) if query.strip() else limit
    params = {
        "$top": str(scan_limit),
        "$orderby": "receivedDateTime desc",
        "$select": "id,internetMessageId,conversationId,subject,from,receivedDateTime,bodyPreview,body",
    }
    resp = httpx.get(
        f"{MS_GRAPH_BASE}/me/mailFolders/inbox/messages",
        headers={"Authorization": f"Bearer {token}"},
        params=params,
        timeout=20.0,
    )
    if resp.status_code >= 400:
        raise RuntimeError(f"Microsoft Graph messages HTTP {resp.status_code}: {resp.text[:220]}")

    items = resp.json().get("value") or []
    q_low = query.strip().lower()
    messages: list[dict[str, Any]] = []
    for it in items:
        subj = str(it.get("subject") or "")
        from_obj = ((it.get("from") or {}).get("emailAddress") or {})
        from_addr = str(from_obj.get("address") or "").strip().lower()
        from_name = str(from_obj.get("name") or "").strip()
        from_raw = f"{from_name} <{from_addr}>" if from_name and from_addr else (from_addr or from_name)
        body_obj = it.get("body") or {}
        body_raw = str(body_obj.get("content") or it.get("bodyPreview") or "")
        if str(body_obj.get("contentType") or "").lower() == "html":
            body_clean = _strip_html(body_raw)
        else:
            body_clean = body_raw.strip()

        if q_low and q_low not in f"{subj} {from_raw} {body_clean}".lower():
            continue

        messages.append(
            {
                "uid": str(it.get("id") or ""),
                "message_id": str(it.get("internetMessageId") or it.get("id") or ""),
                "in_reply_to": str(it.get("conversationId") or ""),
                "references": str(it.get("conversationId") or ""),
                "from": from_raw,
                "from_address": from_addr,
                "subject": subj,
                "date": str(it.get("receivedDateTime") or ""),
                "preview": str(it.get("bodyPreview") or body_clean)[:400],
                "body": body_clean[:4000],
            }
        )
        if len(messages) >= limit:
            break
    return messages


# --- Classic SMTP / IMAP ---


def _is_local_host(host: str) -> bool:
    return host.lower().strip() in ("127.0.0.1", "localhost", "::1")


def _open_smtp(cfg: dict[str, Any], password: str, timeout: float = 15.0) -> smtplib.SMTP:
    host = str(cfg["smtp_host"])
    port = int(cfg["smtp_port"])
    sec = str(cfg["smtp_security"]).lower()
    use_unverified = _is_local_host(host)
    ctx = ssl._create_unverified_context() if use_unverified else ssl.create_default_context()

    if sec == "ssl":
        server: smtplib.SMTP = smtplib.SMTP_SSL(host, port, timeout=timeout, context=ctx)
    else:
        server = smtplib.SMTP(host, port, timeout=timeout)
        server.ehlo()
        if server.has_extn("starttls"):
            server.starttls(context=ctx)
            server.ehlo()
    if server.has_extn("auth") or not _is_local_host(host):
        server.login(str(cfg["email_address"]), password)
    return server


def _open_imap(cfg: dict[str, Any], password: str, timeout: float = 15.0) -> imaplib.IMAP4:
    host = str(cfg["imap_host"])
    port = int(cfg["imap_port"])
    sec = str(cfg["imap_security"]).lower()
    use_unverified = _is_local_host(host)
    ctx = ssl._create_unverified_context() if use_unverified else ssl.create_default_context()

    if sec == "ssl":
        client: imaplib.IMAP4 = imaplib.IMAP4_SSL(host, port, ssl_context=ctx, timeout=timeout)
    else:
        client = imaplib.IMAP4(host, port, timeout=timeout)
        try:
            client.starttls(ssl_context=ctx)
        except Exception:
            if not use_unverified:
                raise
    client.login(str(cfg["email_address"]), password)
    return client


def test_email_connection(user_id: str, override_payload: dict[str, Any] | None = None) -> dict[str, Any]:
    existing = _get_raw_account(user_id)
    if not override_payload and existing and existing.get("provider_preset") == "outlook_oauth":
        return _graph_test_connection(existing)

    if override_payload:
        preset = str(override_payload.get("provider_preset") or "gmail").lower()
        if preset == "outlook_oauth" and existing and existing.get("provider_preset") == "outlook_oauth":
            return _graph_test_connection(existing)
        defaults = PROVIDER_PRESETS.get(preset, PROVIDER_PRESETS["custom"])
        cfg = {
            "email_address": str(override_payload.get("email_address") or (existing or {}).get("email_address") or ""),
            "smtp_host": str(override_payload.get("smtp_host") or defaults["smtp_host"]),
            "smtp_port": int(override_payload.get("smtp_port") or defaults["smtp_port"]),
            "smtp_security": str(override_payload.get("smtp_security") or defaults["smtp_security"]),
            "imap_host": str(override_payload.get("imap_host") or defaults["imap_host"]),
            "imap_port": int(override_payload.get("imap_port") or defaults["imap_port"]),
            "imap_security": str(override_payload.get("imap_security") or defaults["imap_security"]),
        }
        raw_pw = str(override_payload.get("password") or "")
        password = raw_pw if raw_pw else (decrypt_secret(existing["encrypted_password"]) if existing and existing.get("encrypted_password") else "")
    else:
        if not existing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No email account configured.")
        cfg = existing
        password = decrypt_secret(existing["encrypted_password"]) if existing.get("encrypted_password") else ""

    if not cfg.get("email_address") or not password:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email address and password are required.")

    smtp_ok = False
    smtp_err = ""
    t0 = time.perf_counter()
    try:
        srv = _open_smtp(cfg, password, timeout=15.0)
        try:
            srv.noop()
        finally:
            try:
                srv.quit()
            except Exception:
                pass
        smtp_ok = True
    except Exception as exc:
        smtp_err = _friendly_email_error(exc, "SMTP")
    smtp_ms = int((time.perf_counter() - t0) * 1000)

    imap_ok = False
    imap_err = ""
    inbox_count = 0
    t1 = time.perf_counter()
    try:
        cli = _open_imap(cfg, password, timeout=15.0)
        try:
            typ, data = cli.select("INBOX", readonly=True)
            if typ == "OK" and data and data[0]:
                inbox_count = int(data[0].decode(errors="ignore").strip() or 0)
            imap_ok = True
        finally:
            try:
                cli.logout()
            except Exception:
                pass
    except Exception as exc:
        imap_err = _friendly_email_error(exc, "IMAP")
    imap_ms = int((time.perf_counter() - t1) * 1000)

    # Persist real auth_status whenever testing saved account
    if existing and (not override_payload or override_payload.get("email_address") == existing.get("email_address")):
        if smtp_ok and imap_ok:
            _set_account_auth_status(user_id, "verified", verified=True)
        else:
            _set_account_auth_status(user_id, "failed", verified=False)

    return {
        "smtp_ok": smtp_ok,
        "smtp_ms": smtp_ms,
        "smtp_error": smtp_err,
        "imap_ok": imap_ok,
        "imap_ms": imap_ms,
        "imap_error": imap_err,
        "inbox_message_count": inbox_count,
        "transport": "smtp_imap",
    }


def _draft_row_to_dict(row: Any) -> dict[str, Any]:
    try:
        to_list = json.loads(row["to_addresses"] or "[]")
    except json.JSONDecodeError:
        to_list = []
    try:
        cc_list = json.loads(row["cc_addresses"] or "[]")
    except json.JSONDecodeError:
        cc_list = []
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "conversation_id": row["conversation_id"] or "",
        "message_id": row["message_id"] or "",
        "status": row["status"],
        "to_addresses": to_list,
        "cc_addresses": cc_list,
        "subject": row["subject"] or "",
        "body_text": row["body_text"] or "",
        "in_reply_to_message_id": row["in_reply_to_message_id"],
        "sent_message_id": row["sent_message_id"],
        "error_message": row["error_message"] or "",
        "created_at": row["created_at"],
        "approved_at": row["approved_at"],
        "sent_at": row["sent_at"],
    }


def create_email_draft(
    user_id: str,
    *,
    to_addresses: list[str],
    subject: str,
    body_text: str,
    cc_addresses: list[str] | None = None,
    conversation_id: str = "",
    message_id: str = "",
    in_reply_to_message_id: str | None = None,
) -> dict[str, Any]:
    """Create a pending_approval email draft. AI can ONLY call this — NEVER direct SMTP/Graph send."""
    draft_id = str(uuid.uuid4())
    now = utc_now_iso()
    clean_to = [str(a).strip() for a in (to_addresses or []) if str(a).strip()]
    clean_cc = [str(a).strip() for a in (cc_addresses or []) if str(a).strip()]
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO email_drafts (
                id, user_id, conversation_id, message_id, status,
                to_addresses, cc_addresses, subject, body_text,
                in_reply_to_message_id, created_at
            ) VALUES (?, ?, ?, ?, 'pending_approval', ?, ?, ?, ?, ?, ?)
            """,
            (
                draft_id,
                user_id,
                conversation_id,
                message_id,
                json.dumps(clean_to, ensure_ascii=False),
                json.dumps(clean_cc, ensure_ascii=False),
                subject.strip(),
                body_text,
                in_reply_to_message_id or None,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM email_drafts WHERE id = ?", (draft_id,)).fetchone()
    return _draft_row_to_dict(row)


def parse_and_strip_email_drafts(text: str) -> tuple[str, list[dict[str, Any]]]:
    drafts: list[dict[str, Any]] = []

    def _collect(match: re.Match[str]) -> str:
        raw_json = match.group(1).strip()
        try:
            obj = json.loads(raw_json)
            if isinstance(obj, dict):
                to_val = obj.get("to") or obj.get("to_addresses") or []
                if isinstance(to_val, str):
                    to_val = [to_val]
                cc_val = obj.get("cc") or obj.get("cc_addresses") or []
                if isinstance(cc_val, str):
                    cc_val = [cc_val]
                drafts.append(
                    {
                        "to_addresses": [str(x).strip() for x in to_val if str(x).strip()],
                        "cc_addresses": [str(x).strip() for x in cc_val if str(x).strip()],
                        "subject": str(obj.get("subject") or "").strip(),
                        "body_text": str(obj.get("body") or obj.get("body_text") or "").strip(),
                        "in_reply_to_message_id": obj.get("in_reply_to") or obj.get("in_reply_to_message_id") or None,
                    }
                )
        except Exception:
            pass
        return ""

    cleaned = _DRAFT_TAG_RE.sub(_collect, text or "")
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
    return cleaned, drafts


def list_user_drafts(user_id: str, limit: int = 50) -> list[dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM email_drafts WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
            (user_id, limit),
        ).fetchall()
    return [_draft_row_to_dict(r) for r in rows]


def get_drafts_for_conversation(user_id: str, conversation_id: str) -> dict[str, list[dict[str, Any]]]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM email_drafts WHERE user_id = ? AND conversation_id = ? ORDER BY created_at ASC",
            (user_id, conversation_id),
        ).fetchall()
    by_msg: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        d = _draft_row_to_dict(r)
        key = d["message_id"] or "__conv__"
        by_msg.setdefault(key, []).append(d)
    return by_msg


def approve_and_send_draft(
    user_id: str,
    username: str,
    draft_id: str,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    overrides = overrides or {}
    with db_session() as conn:
        row = conn.execute("SELECT * FROM email_drafts WHERE id = ?", (draft_id,)).fetchone()
        if not row or row["user_id"] != user_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Email draft not found.")
        cur = conn.execute(
            "UPDATE email_drafts SET status = 'sending' WHERE id = ? AND user_id = ? AND status = 'pending_approval'",
            (draft_id, user_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Draft cannot be sent (current status: {row['status']}).",
            )
        draft = dict(row)

    account = _get_raw_account(user_id)
    if not account or not account.get("is_active"):
        with db_session() as conn:
            conn.execute(
                "UPDATE email_drafts SET status = 'pending_approval' WHERE id = ? AND user_id = ?",
                (draft_id, user_id),
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Connect your personal email account first before sending.",
        )

    to_list = overrides.get("to_addresses")
    if to_list is None:
        to_list = json.loads(draft["to_addresses"] or "[]")
    cc_list = overrides.get("cc_addresses")
    if cc_list is None:
        cc_list = json.loads(draft["cc_addresses"] or "[]")
    to_list = [str(a).strip() for a in to_list if str(a).strip()]
    cc_list = [str(a).strip() for a in cc_list if str(a).strip()]
    subject = str(overrides.get("subject") if overrides.get("subject") is not None else draft["subject"]).strip()
    body_text = str(overrides.get("body_text") if overrides.get("body_text") is not None else draft["body_text"])

    if not to_list:
        with db_session() as conn:
            conn.execute(
                "UPDATE email_drafts SET status = 'pending_approval' WHERE id = ? AND user_id = ?",
                (draft_id, user_id),
            )
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="At least one recipient (To) is required.")

    sender_email = str(account["email_address"])
    sender_name = str(account.get("display_name") or "").strip()
    domain = sender_email.split("@")[-1] if "@" in sender_email else "sijaj.local"
    rfc_msg_id = make_msgid(domain=domain)
    now = utc_now_iso()

    try:
        if account.get("provider_preset") == "outlook_oauth":
            _graph_send_mail(
                account,
                to_list=to_list,
                cc_list=cc_list,
                subject=subject,
                body_text=body_text,
                rfc_msg_id=rfc_msg_id,
            )
        else:
            mime = EmailMessage()
            mime["From"] = f"{sender_name} <{sender_email}>" if sender_name else sender_email
            mime["To"] = ", ".join(to_list)
            if cc_list:
                mime["Cc"] = ", ".join(cc_list)
            mime["Subject"] = subject
            mime["Message-ID"] = rfc_msg_id
            if draft.get("in_reply_to_message_id"):
                mime["In-Reply-To"] = str(draft["in_reply_to_message_id"])
                mime["References"] = str(draft["in_reply_to_message_id"])
            mime.set_content(body_text, charset="utf-8")

            password = decrypt_secret(account["encrypted_password"])
            srv = _open_smtp(account, password, timeout=15.0)
            try:
                srv.send_message(mime)
            finally:
                try:
                    srv.quit()
                except Exception:
                    pass
    except Exception as exc:
        err_msg = _friendly_email_error(exc, "Graph" if account.get("provider_preset") == "outlook_oauth" else "SMTP")
        with db_session() as conn:
            conn.execute(
                "UPDATE email_drafts SET status = 'failed', error_message = ? WHERE id = ? AND user_id = ?",
                (err_msg, draft_id, user_id),
            )
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=err_msg) from exc

    recipient_domains = sorted({a.split("@")[-1].lower() for a in to_list if "@" in a})
    with db_session() as conn:
        conn.execute(
            """
            UPDATE email_drafts SET
                status = 'approved_sent',
                to_addresses = ?, cc_addresses = ?, subject = ?, body_text = ?,
                sent_message_id = ?, error_message = '',
                approved_at = ?, sent_at = ?
            WHERE id = ? AND user_id = ?
            """,
            (
                json.dumps(to_list, ensure_ascii=False),
                json.dumps(cc_list, ensure_ascii=False),
                subject,
                body_text,
                rfc_msg_id,
                now,
                now,
                draft_id,
                user_id,
            ),
        )
        thread_id = str(uuid.uuid4())
        conn.execute(
            """
            INSERT INTO tracked_email_threads (
                id, user_id, draft_id, subject, recipient_email, rfc_message_id,
                status, reply_count, has_unread_reply, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'awaiting_reply', 0, 0, ?)
            """,
            (thread_id, user_id, draft_id, subject, to_list[0], rfc_msg_id, now),
        )
        updated_row = conn.execute("SELECT * FROM email_drafts WHERE id = ?", (draft_id,)).fetchone()

    log_audit_event(
        action="EMAIL_SENT",
        user_id=user_id,
        username=username,
        route_path="LOCAL_LAN",
        status="ok",
        detail_safe=f"draft_id={draft_id} | transport={account.get('provider_preset')} | recipients={len(to_list)} | domains={','.join(recipient_domains)}",
    )
    try:
        from gateway.app.services import audit_replay

        orig_to = json.loads(draft.get("to_addresses") or "[]")
        orig_cc = json.loads(draft.get("cc_addresses") or "[]")
        was_edited = (
            to_list != orig_to
            or cc_list != orig_cc
            or subject != str(draft.get("subject") or "").strip()
            or body_text != str(draft.get("body_text") or "")
        )
        audit_replay.record_hitl_decision(
            draft_id=draft_id,
            decision="EDITED" if was_edited else "APPROVED_SENT",
            actor=username,
            user_id=user_id,
            edited=was_edited,
            subject_hint=subject,
        )
    except Exception:
        pass
    return _draft_row_to_dict(updated_row)


def edit_draft(
    user_id: str,
    username: str,
    draft_id: str,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Save edits to a pending HITL draft and immediately record EDITED in Audit Replay."""
    overrides = overrides or {}
    with db_session() as conn:
        row = conn.execute("SELECT * FROM email_drafts WHERE id = ?", (draft_id,)).fetchone()
        if not row or row["user_id"] != user_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Email draft not found.")
        if row["status"] != "pending_approval":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot edit draft with status '{row['status']}'.",
            )
        to_list = overrides.get("to_addresses")
        if to_list is None:
            to_list = json.loads(row["to_addresses"] or "[]")
        cc_list = overrides.get("cc_addresses")
        if cc_list is None:
            cc_list = json.loads(row["cc_addresses"] or "[]")
        to_list = [str(a).strip() for a in to_list if str(a).strip()]
        cc_list = [str(a).strip() for a in cc_list if str(a).strip()]
        subject = str(overrides.get("subject") if overrides.get("subject") is not None else row["subject"]).strip()
        body_text = str(overrides.get("body_text") if overrides.get("body_text") is not None else row["body_text"])
        conn.execute(
            """
            UPDATE email_drafts
            SET to_addresses = ?, cc_addresses = ?, subject = ?, body_text = ?
            WHERE id = ? AND user_id = ?
            """,
            (
                json.dumps(to_list, ensure_ascii=False),
                json.dumps(cc_list, ensure_ascii=False),
                subject,
                body_text,
                draft_id,
                user_id,
            ),
        )
        updated = conn.execute("SELECT * FROM email_drafts WHERE id = ?", (draft_id,)).fetchone()
    try:
        from gateway.app.services import audit_replay

        audit_replay.record_hitl_decision(
            draft_id=draft_id,
            decision="EDITED",
            actor=username or user_id,
            user_id=user_id,
            edited=True,
            subject_hint=subject,
        )
    except Exception:
        pass
    return _draft_row_to_dict(updated)


def reject_draft(user_id: str, draft_id: str, actor: str = "") -> dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM email_drafts WHERE id = ?", (draft_id,)).fetchone()
        if not row or row["user_id"] != user_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Email draft not found.")
        if row["status"] != "pending_approval":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Cannot reject draft with status '{row['status']}'.",
            )
        conn.execute(
            "UPDATE email_drafts SET status = 'rejected' WHERE id = ? AND user_id = ?",
            (draft_id, user_id),
        )
        updated = conn.execute("SELECT * FROM email_drafts WHERE id = ?", (draft_id,)).fetchone()
    try:
        from gateway.app.services import audit_replay

        audit_replay.record_hitl_decision(
            draft_id=draft_id,
            decision="REJECTED",
            actor=actor or user_id,
            user_id=user_id,
            edited=False,
            subject_hint=str(row["subject"] or ""),
        )
    except Exception:
        pass
    return _draft_row_to_dict(updated)


def fetch_inbox_messages(user_id: str, limit: int = 15, query: str = "") -> list[dict[str, Any]]:
    account = _get_raw_account(user_id)
    if not account:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No email account configured.")

    if account.get("provider_preset") == "outlook_oauth":
        try:
            return _graph_fetch_inbox(account, limit=limit, query=query)
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail=_friendly_email_error(exc, "Graph"),
            ) from exc

    password = decrypt_secret(account["encrypted_password"])
    try:
        cli = _open_imap(account, password, timeout=15.0)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=_friendly_email_error(exc, "IMAP")) from exc

    messages: list[dict[str, Any]] = []
    q_low = (query or "").strip().lower()
    try:
        cli.select("INBOX", readonly=True)
        typ, data = cli.search(None, "ALL")
        if typ != "OK" or not data or not data[0]:
            return []
        ids = data[0].split()
        scan_limit = max(limit, 40) if q_low else limit
        recent_ids = list(reversed(ids[-scan_limit:]))
        for msg_num in recent_ids:
            ftyp, fdata = cli.fetch(msg_num, "(RFC822)")
            if ftyp != "OK" or not fdata:
                continue
            raw_bytes = b""
            for part in fdata:
                if isinstance(part, tuple) and len(part) >= 2:
                    raw_bytes = part[1]
                    break
            if not raw_bytes:
                continue
            parsed = email.message_from_bytes(raw_bytes)
            subj = _decode_mime_header(parsed.get("Subject"))
            from_raw = _decode_mime_header(parsed.get("From"))
            _, from_addr = parseaddr(from_raw)
            date_hdr = str(parsed.get("Date") or "")
            msg_id_hdr = str(parsed.get("Message-ID") or "").strip()
            in_reply_to = str(parsed.get("In-Reply-To") or "").strip()
            references = str(parsed.get("References") or "").strip()
            body = _extract_email_body(parsed)

            if q_low and q_low not in f"{subj} {from_raw} {body}".lower():
                continue

            messages.append(
                {
                    "uid": msg_num.decode(errors="ignore"),
                    "message_id": msg_id_hdr,
                    "in_reply_to": in_reply_to,
                    "references": references,
                    "from": from_raw,
                    "from_address": from_addr.lower(),
                    "subject": subj,
                    "date": date_hdr,
                    "preview": body[:400],
                    "body": body[:4000],
                }
            )
            if len(messages) >= limit:
                break
    finally:
        try:
            cli.logout()
        except Exception:
            pass
    return messages


def _tracked_row_to_dict(row: Any) -> dict[str, Any]:
    enc_prev = row["latest_reply_preview_encrypted"] or ""
    preview = ""
    if enc_prev:
        try:
            preview = decrypt_secret(enc_prev)
        except Exception:
            preview = ""
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "draft_id": row["draft_id"] or "",
        "subject": row["subject"] or "",
        "recipient_email": row["recipient_email"] or "",
        "rfc_message_id": row["rfc_message_id"] or "",
        "status": row["status"],
        "reply_count": int(row["reply_count"] or 0),
        "has_unread_reply": bool(row["has_unread_reply"]),
        "latest_reply_from": row["latest_reply_from"] or "",
        "latest_reply_date": row["latest_reply_date"] or "",
        "latest_reply_preview": preview,
        "last_checked_at": row["last_checked_at"],
        "created_at": row["created_at"],
    }


def list_tracked_threads(user_id: str) -> list[dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT * FROM tracked_email_threads WHERE user_id = ? ORDER BY created_at DESC",
            (user_id,),
        ).fetchall()
    return [_tracked_row_to_dict(r) for r in rows]


def mark_thread_read(user_id: str, thread_id: str) -> None:
    with db_session() as conn:
        conn.execute(
            "UPDATE tracked_email_threads SET has_unread_reply = 0 WHERE id = ? AND user_id = ?",
            (thread_id, user_id),
        )


def sync_inbox_and_replies(user_id: str) -> dict[str, Any]:
    inbox = fetch_inbox_messages(user_id, limit=40)
    now = utc_now_iso()
    matched_threads = 0

    with db_session() as conn:
        threads = conn.execute(
            "SELECT * FROM tracked_email_threads WHERE user_id = ? AND status != 'closed'",
            (user_id,),
        ).fetchall()

        for th in threads:
            rfc_id = (th["rfc_message_id"] or "").strip()
            norm_subj = _normalize_subject(th["subject"] or "")
            recip = (th["recipient_email"] or "").strip().lower()

            replies: list[dict[str, Any]] = []
            for m in inbox:
                in_rep = (m.get("in_reply_to") or "").strip()
                refs = (m.get("references") or "").strip()
                m_subj = _normalize_subject(m.get("subject") or "")
                m_from = (m.get("from_address") or "").strip().lower()

                header_match = bool(rfc_id and (rfc_id in in_rep or rfc_id in refs))
                subj_sender_match = bool(norm_subj and m_subj == norm_subj and recip and m_from == recip)
                if header_match or subj_sender_match:
                    replies.append(m)

            if replies:
                latest = replies[0]
                prev_enc = encrypt_secret((latest.get("preview") or "")[:500])
                prev_count = int(th["reply_count"] or 0)
                new_count = len(replies)
                unread = 1 if new_count > prev_count or th["has_unread_reply"] else 0
                conn.execute(
                    """
                    UPDATE tracked_email_threads SET
                        status = 'replied',
                        reply_count = ?,
                        has_unread_reply = ?,
                        latest_reply_from = ?,
                        latest_reply_date = ?,
                        latest_reply_preview_encrypted = ?,
                        last_checked_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (
                        new_count,
                        unread,
                        latest.get("from") or "",
                        latest.get("date") or "",
                        prev_enc,
                        now,
                        th["id"],
                        user_id,
                    ),
                )
                matched_threads += 1
            else:
                conn.execute(
                    "UPDATE tracked_email_threads SET last_checked_at = ? WHERE id = ? AND user_id = ?",
                    (now, th["id"], user_id),
                )

        conn.execute(
            "UPDATE user_email_accounts SET last_sync_at = ? WHERE user_id = ?",
            (now, user_id),
        )
        updated_rows = conn.execute(
            "SELECT * FROM tracked_email_threads WHERE user_id = ? ORDER BY created_at DESC",
            (user_id,),
        ).fetchall()

    return {
        "synced_at": now,
        "scanned_messages": len(inbox),
        "matched_threads": matched_threads,
        "threads": [_tracked_row_to_dict(r) for r in updated_rows],
    }


def search_user_inbox(user_id: str, query: str = "", limit: int = 8) -> str:
    account = _get_raw_account(user_id)
    if not account or not account.get("is_active"):
        return ""
    lines = [f'<USER_INBOX_CONTEXT account="{account["email_address"]}">']
    try:
        tracked = list_tracked_threads(user_id)[:10]
        if tracked:
            lines.append("[Tracked Sent Threads]")
            for th in tracked:
                lines.append(
                    f"- To: {th['recipient_email']} | Subject: {th['subject']} | "
                    f"Status: {th['status']} (replies={th['reply_count']}) | "
                    f"Latest: {th['latest_reply_from']} {th['latest_reply_preview'][:180]}"
                )
    except Exception:
        pass
    try:
        msgs = fetch_inbox_messages(user_id, limit=limit, query=query)
        if not msgs and query:
            msgs = fetch_inbox_messages(user_id, limit=min(5, limit), query="")
        if msgs:
            lines.append("[Recent Inbox Messages]")
            for m in msgs:
                lines.append(
                    f"- From: {m['from']} | Date: {m['date']} | Subject: {m['subject']} | "
                    f"Message-ID: {m['message_id']}\n  Snippet: {m['preview'][:300]}"
                )
    except Exception as exc:
        lines.append(f"[Inbox unavailable: {_clean_exception_message(exc)[:120]}]")
    lines.append("</USER_INBOX_CONTEXT>")
    return "\n".join(lines)
