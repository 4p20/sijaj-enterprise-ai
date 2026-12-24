from __future__ import annotations

import email
import socket
import threading
import uuid
from email.header import decode_header
from email.message import EmailMessage

import bcrypt
import pytest
from fastapi.testclient import TestClient

from gateway.app.db import db_session, init_db, load_all_policies, utc_now_iso
from gateway.app.main import app
from gateway.app.security import create_access_token
from gateway.app.services import email_agent
from gateway.app.services.pii_engine import assert_no_raw_leaks
from gateway.app.services.privacy_router import prepare_masked_payload
from gateway.app.services.stream_rehydrator import StreamRehydrator


class _MiniSMTPServer:
    """Real local TCP SMTP server supporting EHLO, AUTH PLAIN/LOGIN, MAIL, RCPT, DATA, NOOP, QUIT."""

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.sock.listen(5)
        self.received: list[bytes] = []
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        self.sock.settimeout(0.5)
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        with conn:
            conn.sendall(b"220 localhost MiniSMTP Ready\r\n")
            buf = b""
            in_data = False
            data_lines: list[bytes] = []
            while True:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf += chunk
                while b"\r\n" in buf:
                    line, buf = buf.split(b"\r\n", 1)
                    if in_data:
                        if line == b".":
                            in_data = False
                            self.received.append(b"\r\n".join(data_lines))
                            data_lines = []
                            conn.sendall(b"250 2.0.0 OK queued\r\n")
                        else:
                            if line.startswith(b".."):
                                line = line[1:]
                            data_lines.append(line)
                        continue
                    cmd = line.decode("utf-8", errors="ignore")
                    up = cmd.upper()
                    if up.startswith("EHLO") or up.startswith("HELO"):
                        conn.sendall(b"250-localhost\r\n250-AUTH PLAIN LOGIN\r\n250 OK\r\n")
                    elif up.startswith("AUTH PLAIN"):
                        conn.sendall(b"235 2.7.0 Authentication successful\r\n")
                    elif up.startswith("NOOP"):
                        conn.sendall(b"250 OK\r\n")
                    elif up.startswith("MAIL FROM:") or up.startswith("RCPT TO:") or up.startswith("RSET"):
                        conn.sendall(b"250 OK\r\n")
                    elif up == "DATA":
                        in_data = True
                        conn.sendall(b"354 End data with <CR><LF>.<CR><LF>\r\n")
                    elif up == "QUIT":
                        conn.sendall(b"221 Bye\r\n")
                        return
                    else:
                        conn.sendall(b"250 OK\r\n")

    def close(self) -> None:
        self._stop.set()
        try:
            self.sock.close()
        except OSError:
            pass


class _MiniIMAPServer:
    """Real local TCP IMAP4rev1 server supporting LOGIN, SELECT, SEARCH, FETCH RFC822, LOGOUT."""

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.sock.listen(5)
        self.messages: list[bytes] = []
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.thread.start()

    def _serve(self) -> None:
        self.sock.settimeout(0.5)
        while not self._stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        with conn:
            conn.sendall(b"* OK [CAPABILITY IMAP4rev1] MiniIMAP Ready\r\n")
            buf = b""
            while True:
                chunk = conn.recv(4096)
                if not chunk:
                    break
                buf += chunk
                while b"\r\n" in buf:
                    line, buf = buf.split(b"\r\n", 1)
                    text = line.decode("utf-8", errors="ignore").strip()
                    if not text:
                        continue
                    parts = text.split(" ", 2)
                    tag = parts[0]
                    cmd = parts[1].upper() if len(parts) > 1 else ""
                    if cmd == "CAPABILITY":
                        conn.sendall(f"* CAPABILITY IMAP4rev1\r\n{tag} OK CAPABILITY completed\r\n".encode())
                    elif cmd == "LOGIN":
                        conn.sendall(f"{tag} OK LOGIN completed\r\n".encode())
                    elif cmd == "SELECT" or cmd == "EXAMINE":
                        cnt = len(self.messages)
                        conn.sendall(f"* {cnt} EXISTS\r\n* 0 RECENT\r\n{tag} OK [READ-ONLY] SELECT completed\r\n".encode())
                    elif cmd == "SEARCH":
                        nums = " ".join(str(i + 1) for i in range(len(self.messages)))
                        conn.sendall(f"* SEARCH {nums}\r\n{tag} OK SEARCH completed\r\n".encode())
                    elif cmd == "FETCH":
                        arg = parts[2] if len(parts) > 2 else "1"
                        idx = max(0, int(arg.split(" ")[0]) - 1)
                        if idx < len(self.messages):
                            raw = self.messages[idx]
                            conn.sendall(
                                f"* {idx + 1} FETCH (RFC822 {{{len(raw)}}}\r\n".encode()
                                + raw
                                + f")\r\n{tag} OK FETCH completed\r\n".encode()
                            )
                        else:
                            conn.sendall(f"{tag} NO Message not found\r\n".encode())
                    elif cmd == "LOGOUT":
                        conn.sendall(f"* BYE MiniIMAP logging out\r\n{tag} OK LOGOUT completed\r\n".encode())
                        return
                    else:
                        conn.sendall(f"{tag} OK completed\r\n".encode())

    def close(self) -> None:
        self._stop.set()
        try:
            self.sock.close()
        except OSError:
            pass


def _create_user(username: str) -> tuple[str, str]:
    uid = str(uuid.uuid4())
    with db_session() as conn:
        conn.execute(
            "INSERT INTO users (id, username, display_name, password_hash, role, is_active, created_at) "
            "VALUES (?, ?, ?, ?, 'employee', 1, ?)",
            (uid, username, username, bcrypt.hashpw(b"Pass12345!", bcrypt.gensalt()).decode(), utc_now_iso()),
        )
    token = create_access_token(uid, username, "employee")
    return uid, token


def test_email_agent_real_smtp_imap_encryption_isolation_hitl_and_reply_tracking():
    init_db()
    smtp_srv = _MiniSMTPServer()
    imap_srv = _MiniIMAPServer()
    try:
        user_a_id, token_a = _create_user(f"alice_{uuid.uuid4().hex[:6]}")
        user_b_id, token_b = _create_user(f"bob_{uuid.uuid4().hex[:6]}")
        client = TestClient(app)
        hdr_a = {"Authorization": f"Bearer {token_a}"}
        hdr_b = {"Authorization": f"Bearer {token_b}"}

        secret_pw = "MySuperSecretAppPass-16"
        # 1. Save User A email config & verify Fernet encryption at rest + never returned
        r = client.put(
            "/api/v1/user/email/config",
            headers=hdr_a,
            json={
                "provider_preset": "custom",
                "email_address": "alice@almarsa.sa",
                "display_name": "أليس المرسى",
                "password": secret_pw,
                "smtp_host": "127.0.0.1",
                "smtp_port": smtp_srv.port,
                "smtp_security": "starttls",
                "imap_host": "127.0.0.1",
                "imap_port": imap_srv.port,
                "imap_security": "starttls",
            },
        )
        assert r.status_code == 200, r.text
        assert secret_pw not in r.text
        assert r.json()["config"]["has_password"] is True

        with db_session() as conn:
            raw_row = conn.execute(
                "SELECT encrypted_password FROM user_email_accounts WHERE user_id = ?", (user_a_id,)
            ).fetchone()
            assert raw_row is not None
            assert secret_pw not in raw_row["encrypted_password"]

        # 2. Live SMTP + IMAP connection test
        tr = client.post("/api/v1/user/email/test", headers=hdr_a)
        assert tr.status_code == 200, tr.text
        assert tr.json()["smtp_ok"] is True
        assert tr.json()["imap_ok"] is True

        # 3. Strict per-user isolation: User B CANNOT see User A's config/drafts/tracked
        rb_cfg = client.get("/api/v1/user/email/config", headers=hdr_b)
        assert rb_cfg.status_code == 200 and rb_cfg.json()["configured"] is False

        # 4. HITL gate: AI creates draft -> 0 emails sent over SMTP
        draft = email_agent.create_email_draft(
            user_a_id,
            to_addresses=["supplier@example.com"],
            subject="عرض سعر شحنة جدة — PO-2026-09",
            body_text="السلام عليكم، نرجو تأكيد الشحنة بقيمة 4,000,000 SAR.",
        )
        assert draft["status"] == "pending_approval"
        assert len(smtp_srv.received) == 0

        # User B trying to approve User A's draft -> 404
        rb_app = client.post(f"/api/v1/user/email/drafts/{draft['id']}/approve", headers=hdr_b)
        assert rb_app.status_code in (403, 404)
        assert len(smtp_srv.received) == 0

        # 5. User A approves -> 1 REAL UTF-8 Arabic+EN MIME email sent with RFC Message-ID
        ra_app = client.post(f"/api/v1/user/email/drafts/{draft['id']}/approve", headers=hdr_a)
        assert ra_app.status_code == 200, ra_app.text
        sent_draft = ra_app.json()
        assert sent_draft["status"] == "approved_sent"
        assert sent_draft["sent_message_id"]
        assert len(smtp_srv.received) == 1

        parsed_sent = email.message_from_bytes(smtp_srv.received[0])
        subj_parts = decode_header(parsed_sent["Subject"])
        decoded_subj = "".join(
            p.decode(cs or "utf-8") if isinstance(p, bytes) else p for p, cs in subj_parts
        )
        assert "عرض سعر شحنة جدة" in decoded_subj
        assert parsed_sent["Message-ID"] == sent_draft["sent_message_id"]

        # 6. Double-send guard -> 409 Conflict
        ra_dup = client.post(f"/api/v1/user/email/drafts/{draft['id']}/approve", headers=hdr_a)
        assert ra_dup.status_code == 409
        assert len(smtp_srv.received) == 1

        # 7. Reply tracking via In-Reply-To header
        reply = EmailMessage()
        reply["From"] = "supplier@example.com"
        reply["To"] = "alice@almarsa.sa"
        reply["Subject"] = "Re: عرض سعر شحنة جدة — PO-2026-09"
        reply["Message-ID"] = "<reply-001@example.com>"
        reply["In-Reply-To"] = sent_draft["sent_message_id"]
        reply["Date"] = "Thu, 24 Dec 2026 14:00:00 +0300"
        reply.set_content("تم تأكيد الشحنة ورقم الهوية 1084729361 والآيبان SA4420000001234567890123.", charset="utf-8")
        imap_srv.messages.append(reply.as_bytes())

        sync_res = client.post("/api/v1/user/email/tracked/sync", headers=hdr_a)
        assert sync_res.status_code == 200, sync_res.text
        threads = sync_res.json()["threads"]
        assert len(threads) == 1
        assert threads[0]["status"] == "replied"
        assert threads[0]["reply_count"] == 1
        assert threads[0]["has_unread_reply"] is True

        # Verify reply preview is Fernet-encrypted at rest in SQLite
        with db_session() as conn:
            t_row = conn.execute(
                "SELECT latest_reply_preview_encrypted FROM tracked_email_threads WHERE id = ?",
                (threads[0]["id"],),
            ).fetchone()
            assert "1084729361" not in t_row["latest_reply_preview_encrypted"]

        # 8. Privacy Proxy compatibility: Inbox context containing Saudi ID/IBAN -> 0 raw leaks outbound + clean draft rehydration
        with db_session() as conn:
            policies = load_all_policies(conn)
        inbox_ctx = email_agent.search_user_inbox(user_a_id, limit=5)
        masked_ctx, vault = prepare_masked_payload(inbox_ctx, policies)
        assert "1084729361" not in masked_ctx
        assert "SA4420000001234567890123" not in masked_ctx
        assert "supplier@example.com" not in masked_ctx
        assert_no_raw_leaks(masked_ctx, vault)

        # Simulate Cloud LLM returning <SIYAJ_EMAIL_DRAFT> with placeholders
        email_tok = next(k for k, v in vault.token_to_raw.items() if v == "supplier@example.com")
        simulated_cloud = (
            f'تجهيز الرد:\n<SIYAJ_EMAIL_DRAFT>\n{{"to": ["{email_tok}"], "cc": [], '
            f'"subject": "تأكيد الشحنة", "body": "نؤكد استلام ردكم."}}\n</SIYAJ_EMAIL_DRAFT>'
        )
        rehyd = StreamRehydrator(vault)
        restored = rehyd.feed(simulated_cloud) + rehyd.flush()
        clean_prose, drafts = email_agent.parse_and_strip_email_drafts(restored)
        assert "<SIYAJ_EMAIL_DRAFT>" not in clean_prose
        assert len(drafts) == 1
        assert drafts[0]["to_addresses"] == ["supplier@example.com"]
        vault.wipe()
    finally:
        smtp_srv.close()
        imap_srv.close()
