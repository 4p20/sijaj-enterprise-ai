from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock, patch

import bcrypt
from fastapi.testclient import TestClient

from gateway.app.db import db_session, init_db, load_all_policies, utc_now_iso
from gateway.app.main import app
from gateway.app.security import create_access_token
from gateway.app.services import email_agent
from gateway.app.services.pii_engine import assert_no_raw_leaks
from gateway.app.services.privacy_router import prepare_masked_payload


def _create_user() -> tuple[str, str]:
    uid = str(uuid.uuid4())
    uname = f"oauth_user_{uid[:6]}"
    with db_session() as conn:
        conn.execute(
            "INSERT INTO users (id, username, display_name, password_hash, role, is_active, created_at) "
            "VALUES (?, ?, ?, ?, 'employee', 1, ?)",
            (uid, uname, uname, bcrypt.hashpw(b"Pass12345!", bcrypt.gensalt()).decode(), utc_now_iso()),
        )
    return uid, create_access_token(uid, uname, "employee")


def test_clean_error_decoding_no_bytes_or_duplicate_prefix():
    exc_imap = Exception(b"Basic authentication is disabled.")
    msg = email_agent._friendly_email_error(exc_imap, "IMAP")
    assert "b'" not in msg and 'b"' not in msg
    assert "IMAP IMAP" not in msg
    assert "OAuth 2.0" in msg

    exc_smtp = Exception("SMTP SMTP authentication failed (535)")
    msg2 = email_agent._friendly_email_error(exc_smtp, "SMTP")
    assert not msg2.upper().startswith("SMTP")
    assert "Authentication failed" in msg2


def test_microsoft_oauth_pkce_graph_send_refresh_and_masking():
    init_db()
    uid, token = _create_user()
    hdr = {"Authorization": f"Bearer {token}"}
    client = TestClient(app)

    try:
        # 1. Start PKCE flow
        start = client.post(
            "/api/v1/user/email/oauth/microsoft/start",
            headers=hdr,
            json={"client_id": "11111111-2222-3333-4444-555555555555", "tenant_id": "common"},
        )
        assert start.status_code == 200, start.text
        data = start.json()
        assert "code_challenge_method=S256" in data["authorize_url"]
        assert "Mail.ReadWrite" in data["authorize_url"]
        assert "Mail.Send" in data["authorize_url"]
        assert "offline_access" in data["authorize_url"]
        state = data["state"]

        # Bad state rejected
        bad_cb = client.get("/api/v1/user/email/oauth/microsoft/callback?code=abc&state=invalid-state")
        assert bad_cb.status_code == 400

        # 2. Mock Microsoft token endpoint + Graph /me for callback
        def _fake_post(url: str, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            if "oauth2/v2.0/token" in url:
                gt = (kwargs.get("data") or {}).get("grant_type")
                if gt == "authorization_code":
                    resp.json.return_value = {
                        "access_token": "RAW_ACCESS_TOKEN_SECRET_1",
                        "refresh_token": "RAW_REFRESH_TOKEN_SECRET_1",
                        "expires_in": 3600,
                    }
                else:
                    resp.json.return_value = {
                        "access_token": "RAW_ACCESS_TOKEN_REFRESHED_2",
                        "refresh_token": "RAW_REFRESH_TOKEN_ROTATED_2",
                        "expires_in": 3600,
                    }
            elif "/me/sendMail" in url:
                resp.status_code = 202
                resp.json.return_value = {}
            return resp

        def _fake_get(url: str, **kwargs):
            resp = MagicMock()
            resp.status_code = 200
            if "/me/mailFolders/inbox/messages" in url:
                resp.json.return_value = {
                    "value": [
                        {
                            "id": "graph-msg-1",
                            "internetMessageId": "<reply-graph@example.com>",
                            "conversationId": "conv-1",
                            "subject": "Re: طلب عرض سعر — PO-99",
                            "from": {"emailAddress": {"name": "Vendor", "address": "vendor@example.com"}},
                            "receivedDateTime": "2026-12-24T13:50:00Z",
                            "bodyPreview": "رقم الهوية 1084729361 والآيبان SA4420000001234567890123",
                            "body": {
                                "contentType": "text",
                                "content": "تم التأكيد. رقم الهوية 1084729361 والآيبان SA4420000001234567890123",
                            },
                        }
                    ]
                }
            elif "/me/mailFolders/inbox" in url:
                resp.json.return_value = {"totalItemCount": 42}
            elif "/me" in url:
                resp.json.return_value = {"mail": "h6gth6@outlook.com", "displayName": "Outlook User"}
            return resp

        with patch("gateway.app.services.email_agent.httpx.post", side_effect=_fake_post) as mock_post, patch(
            "gateway.app.services.email_agent.httpx.get", side_effect=_fake_get
        ):
            cb = client.get(f"/api/v1/user/email/oauth/microsoft/callback?code=AUTH_CODE_123&state={state}")
            assert cb.status_code == 200
            assert "h6gth6@outlook.com" in cb.text

            # Verify Fernet encryption at rest & zero leakage in /config
            cfg_res = client.get("/api/v1/user/email/config", headers=hdr)
            assert cfg_res.status_code == 200
            cfg_txt = cfg_res.text
            assert "RAW_ACCESS_TOKEN_SECRET_1" not in cfg_txt
            assert "RAW_REFRESH_TOKEN_SECRET_1" not in cfg_txt
            cfg = cfg_res.json()["config"]
            assert cfg["provider_preset"] == "outlook_oauth"
            assert cfg["auth_status"] == "verified"
            assert cfg["has_oauth_token"] is True

            with db_session() as conn:
                raw_row = conn.execute(
                    "SELECT encrypted_access_token, encrypted_refresh_token FROM user_email_accounts WHERE user_id = ?",
                    (uid,),
                ).fetchone()
                assert "RAW_ACCESS_TOKEN_SECRET_1" not in raw_row["encrypted_access_token"]
                assert "RAW_REFRESH_TOKEN_SECRET_1" not in raw_row["encrypted_refresh_token"]

            # 3. Graph connection test
            tr = client.post("/api/v1/user/email/test", headers=hdr)
            assert tr.status_code == 200
            assert tr.json()["smtp_ok"] is True
            assert tr.json()["inbox_message_count"] == 42
            assert tr.json()["transport"] == "microsoft_graph"

            # 4. Expire token and verify auto-refresh fires cleanly
            expired_iso = (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()
            with db_session() as conn:
                conn.execute(
                    "UPDATE user_email_accounts SET token_expires_at = ? WHERE user_id = ?",
                    (expired_iso, uid),
                )

            # 5. HITL draft -> approve via Graph /me/sendMail -> duplicate returns 409
            draft = email_agent.create_email_draft(
                uid,
                to_addresses=["vendor@example.com"],
                subject="طلب عرض سعر — PO-99",
                body_text="نرجو إرسال العرض النهائي.",
            )
            ap = client.post(f"/api/v1/user/email/drafts/{draft['id']}/approve", headers=hdr)
            assert ap.status_code == 200, ap.text
            assert ap.json()["status"] == "approved_sent"
            assert any("/me/sendMail" in str(c.args[0]) for c in mock_post.call_args_list)
            assert any(
                (c.kwargs.get("data") or {}).get("grant_type") == "refresh_token"
                for c in mock_post.call_args_list
            )

            dup = client.post(f"/api/v1/user/email/drafts/{draft['id']}/approve", headers=hdr)
            assert dup.status_code == 409

            # 6. Reply sync via Graph API + MASKED_CLOUD_PROXY privacy verification
            sync = client.post("/api/v1/user/email/tracked/sync", headers=hdr)
            assert sync.status_code == 200
            threads = sync.json()["threads"]
            assert len(threads) == 1
            assert threads[0]["status"] == "replied"
            assert threads[0]["reply_count"] == 1

            with db_session() as conn:
                policies = load_all_policies(conn)
            inbox_ctx = email_agent.search_user_inbox(uid, limit=5)
            masked, vault = prepare_masked_payload(inbox_ctx, policies)
            assert "1084729361" not in masked
            assert "SA4420000001234567890123" not in masked
            assert "vendor@example.com" not in masked
            assert_no_raw_leaks(masked, vault)
            vault.wipe()
    finally:
        with db_session() as conn:
            conn.execute("DELETE FROM users WHERE id = ?", (uid,))
            conn.execute("DELETE FROM audit_logs WHERE user_id = ?", (uid,))
