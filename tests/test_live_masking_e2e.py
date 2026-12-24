from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_TMP_DIR = Path(tempfile.mkdtemp(prefix="sijaj_mask_e2e_"))
os.environ["SIYAJ_DATA_DIR"] = str(_TMP_DIR)
os.environ["SIYAJ_DB_PATH"] = str(_TMP_DIR / "mask_e2e.db")
os.environ["SIYAJ_DISABLE_LOCAL_SELF"] = "1"

from gateway.app.db import init_db  # noqa: E402
from gateway.app.main import app  # noqa: E402


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    events = []
    for block in raw_text.strip().split("\n\n"):
        ev_name = "message"
        data_str = ""
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_str += line[5:].strip()
        if data_str:
            events.append((ev_name, json.loads(data_str)))
    return events


def test_masked_cloud_proxy_outbound_zero_leaks_and_rehydration():
    db_file = Path(os.environ["SIYAJ_DB_PATH"])
    for p in (db_file, Path(str(db_file) + "-wal"), Path(str(db_file) + "-shm")):
        p.unlink(missing_ok=True)
    init_db(db_file)

    captured_payloads: list[str] = []

    class MockOpenAIHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            body = self.rfile.read(length).decode("utf-8")
            captured_payloads.append(body)
            parsed = json.loads(body)
            user_text = next((m["content"] for m in reversed(parsed["messages"]) if m["role"] == "user"), "")
            amts = re.findall(r"\[AMT:([0-9.]+)\]", user_text)
            sum_val = float(amts[0]) + float(amts[1]) if len(amts) >= 2 else 0.0
            reply = (
                f"ملخص العقد مع [ORG_1] (هوية: [ID_1], سجل: [CR_1], آيبان: [IBAN_1]). "
                f"إجمالي المبلغ: [AMT:{sum_val:.6f}] ريال."
            )
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            # Split deliberately into 2-char chunks to stress StreamRehydrator
            for i in range(0, len(reply), 2):
                piece = reply[i : i + 2]
                chunk = json.dumps({"choices": [{"delta": {"content": piece}}]}, ensure_ascii=False)
                self.wfile.write(f"data: {chunk}\n\n".encode("utf-8"))
            self.wfile.write(b"data: [DONE]\n\n")

        def log_message(self, format, *args):  # noqa: A002
            return

    server = HTTPServer(("127.0.0.1", 0), MockOpenAIHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        with TestClient(app) as client:
            setup = client.post(
                "/api/v1/auth/setup",
                json={"username": "maskadmin", "display_name": "Mask Admin", "password": "StrongPassword123!"},
            )
            assert setup.status_code == 201
            hdr = {"Authorization": f"Bearer {setup.json()['access_token']}"}

            prov = client.post(
                "/api/v1/admin/providers",
                headers=hdr,
                json={
                    "name": "Local Capturing Mock Cloud",
                    "provider_type": "openai_compatible",
                    "base_url": f"http://127.0.0.1:{port}/v1",
                    "model_name": "mock-gpt",
                    "api_key": "sk-mock-secret-1234567890",
                    "is_default": True,
                    "is_enabled": True,
                },
            )
            assert prov.status_code == 201

            conv = client.post("/api/v1/chat/conversations", headers=hdr, json={"title": "Masking E2E"})
            conv_id = conv.json()["id"]

            sensitive_prompt = (
                "عقد مع شركة المرسى للخدمات اللوجستية، هوية المفوض: 1084729361، "
                "سجل تجاري: 4030284910، آيبان: SA4420000001234567890123. "
                "الدفعة الأولى 4,000,000 SAR والدفعة الثانية 3,000,000 SAR."
            )
            resp = client.post(
                "/api/v1/chat/send",
                headers=hdr,
                json={
                    "conversation_id": conv_id,
                    "content": sensitive_prompt,
                    "routing_mode": "cloud",
                    "domain_mode": "finance",
                },
            )
            assert resp.status_code == 200
            events = _parse_sse(resp.text)
            meta = next(d for n, d in events if n == "meta")
            done = next(d for n, d in events if n == "done")
            full_reply = "".join(d.get("text", "") for n, d in events if n == "delta")

            assert meta["route_path"] == "MASKED_CLOUD_PROXY"
            assert done["route_path"] == "MASKED_CLOUD_PROXY"
            assert len(captured_payloads) == 1
            outbound = captured_payloads[0]

            # 0 raw secrets allowed in outbound payload
            for secret in [
                "1084729361",
                "SA4420000001234567890123",
                "4030284910",
                "شركة المرسى للخدمات اللوجستية",
                "4,000,000",
                "3,000,000",
            ]:
                assert secret not in outbound, f"RAW SECRET LEAKED OUTBOUND: {secret}"

            # Lossless re-hydration: 0 leftover SIYAJ tags, exact sum 7,000,000 restored!
            assert "[ORG_1]" not in full_reply
            assert "[ID_1]" not in full_reply
            assert "[CR_1]" not in full_reply
            assert "[IBAN_1]" not in full_reply
            assert "[AMT:" not in full_reply
            assert "شركة المرسى للخدمات اللوجستية" in full_reply
            assert "1084729361" in full_reply
            assert "4030284910" in full_reply
            assert "SA4420000001234567890123" in full_reply
            assert "7,000,000" in full_reply

            # Zero-plaintext audit log check
            audits = client.get("/api/v1/admin/audit", headers=hdr).json()
            audit_blob = json.dumps(audits, ensure_ascii=False)
            assert "1084729361" not in audit_blob
            assert "SA4420000001234567890123" not in audit_blob
            assert "شركة المرسى للخدمات اللوجستية" not in audit_blob
    finally:
        server.shutdown()
