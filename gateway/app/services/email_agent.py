from __future__ import annotations

import email
import html
import imaplib
import json
import re
import smtplib
import ssl
import time
import uuid
from email.header import decode_header
from email.message import EmailMessage
from email.utils import make_msgid, parseaddr
from typing import Any

from fastapi import HTTPException, status

from gateway.app.db import db_session, utc_now_iso
from gateway.app.security import decrypt_secret, encrypt_secret
from gateway.app.services.audit import log_audit_event

PROVIDER_PRESETS: dict[str, dict[str, Any]] = {
    "gmail": {
        "smtp_host": "smtp.gmail.com",
        "smtp_port": 587,
        "smtp_security": "starttls",
        "imap_host": "imap.gmail.com",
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


def _friendly_email_error(exc: Exception, proto: str) -> str:
    msg = str(exc)
    low = msg.lower()
    if "authenticationfailed" in low or "535" in low or "username and password not accepted" in low or "invalid credentials" in low or "bad" in low and "login" in low:
        return f"{proto} authentication failed (check Email & 16-char App Password). / فشل تسجيل الدخول إلى {proto} (تأكد من الإيميل وكلمة مرور التطبيقات)."
    if "timed out" in low or "timeout" in low:
        return f"{proto} connection timed out (host/port may be blocked). / انتهت مهلة الاتصال بـ {proto}."
    if "connection refused" in low or "10061" in low:
        return f"{proto} connection refused by server. / تم رفض الاتصال بخادم {proto}."
    return f"{proto} error: {msg[:180]}"


def _safe_config_dict(row: Any) -> dict[str, Any]:
    return {
        "id": row["id"],
        "user_id": row["user_id"],
        "email_address": row["email_address"],
        "display_name": row["display_name"] or "",
        "provider_preset": row["provider_preset"],
        "smtp_host": row["smtp_host"],
        "smtp_port": int(row["smtp_port"]),
        "smtp_security": row["smtp_security"],
        "imap_host": row["imap_host"],
        "imap_port": int(row["imap_port"]),
        "imap_security": row["imap_security"],
        "has_password": bool(row["encrypted_password"]),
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

    if not smtp_host or not imap_host:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="SMTP host and IMAP host are required.")

    display_name = str(payload.get("display_name") or "").strip()
    raw_password = str(payload.get("password") or "")
    existing = _get_raw_account(user_id)

    if raw_password:
        encrypted_pw = encrypt_secret(raw_password)
    elif existing and existing.get("encrypted_password"):
        encrypted_pw = str(existing["encrypted_password"])
    else:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email App Password is required.")

    now = utc_now_iso()
    is_active = 1 if payload.get("is_active", True) else 0
    with db_session() as conn:
        if existing:
            conn.execute(
                """
                UPDATE user_email_accounts SET
                    email_address = ?, display_name = ?, provider_preset = ?,
                    smtp_host = ?, smtp_port = ?, smtp_security = ?,
                    imap_host = ?, imap_port = ?, imap_security = ?,
                    encrypted_password = ?, is_active = ?, updated_at = ?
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
                    encrypted_password, is_active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
    if override_payload:
        preset = str(override_payload.get("provider_preset") or "gmail").lower()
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
        password = raw_pw if raw_pw else (decrypt_secret(existing["encrypted_password"]) if existing else "")
    else:
        if not existing:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No email account configured.")
        cfg = existing
        password = decrypt_secret(existing["encrypted_password"])

    if not cfg.get("email_address") or not password:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email address and password are required.")

    smtp_ok = False
    smtp_ms = 0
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
    imap_ms = 0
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

    if smtp_ok and imap_ok and existing and not override_payload:
        with db_session() as conn:
            conn.execute(
                "UPDATE user_email_accounts SET last_verified_at = ? WHERE user_id = ?",
                (utc_now_iso(), user_id),
            )

    return {
        "smtp_ok": smtp_ok,
        "smtp_ms": smtp_ms,
        "smtp_error": smtp_err,
        "imap_ok": imap_ok,
        "imap_ms": imap_ms,
        "imap_error": imap_err,
        "inbox_message_count": inbox_count,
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
    """Create a pending_approval email draft. AI can ONLY call this — NEVER direct SMTP send."""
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
    """Extract <SIYAJ_EMAIL_DRAFT>{...}</SIYAJ_EMAIL_DRAFT> JSON blocks and strip tags from display text."""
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
    """
    Human-in-the-Loop atomic send:
      - Strict ownership check (user_id)
      - Atomic pending_approval -> sending transition (409 Conflict prevents double-sends)
      - Real UTF-8 MIME email sent via user's own SMTP server
      - Creates tracked_email_threads record + metadata-only EMAIL_SENT audit log
    """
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
    now = utc_now_iso()
    try:
        srv = _open_smtp(account, password, timeout=15.0)
        try:
            srv.send_message(mime)
        finally:
            try:
                srv.quit()
            except Exception:
                pass
    except Exception as exc:
        err_msg = _friendly_email_error(exc, "SMTP")
        with db_session() as conn:
            conn.execute(
                "UPDATE email_drafts SET status = 'failed', error_message = ?, updated_at = ? WHERE id = ?"
                if False
                else "UPDATE email_drafts SET status = 'failed', error_message = ? WHERE id = ? AND user_id = ?",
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
        detail_safe=f"draft_id={draft_id} | recipients={len(to_list)} | domains={','.join(recipient_domains)}",
    )
    return _draft_row_to_dict(updated_row)


def reject_draft(user_id: str, draft_id: str) -> dict[str, Any]:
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
    return _draft_row_to_dict(updated)


def fetch_inbox_messages(user_id: str, limit: int = 15, query: str = "") -> list[dict[str, Any]]:
    account = _get_raw_account(user_id)
    if not account:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No email account configured.")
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
        # Fetch newest first (up to 40 scanned if filtering)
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
    """Scan user's IMAP INBOX and match replies against tracked_email_threads via headers or subject+sender."""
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
    """Format recent user inbox + tracked replies as XML context for Chat Agent."""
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
        lines.append(f"[Inbox unavailable: {str(exc)[:120]}]")
    lines.append("</USER_INBOX_CONTEXT>")
    return "\n".join(lines)
