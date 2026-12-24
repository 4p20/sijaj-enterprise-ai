from __future__ import annotations

import io
import os
import re
import tempfile
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# Configure isolated temporary data dir before importing app modules
_TMP_DIR = Path(tempfile.mkdtemp(prefix="sijaj_test_"))
os.environ["SIYAJ_DATA_DIR"] = str(_TMP_DIR)
os.environ["SIYAJ_DB_PATH"] = str(_TMP_DIR / "test_sijaj.db")
os.environ["SIYAJ_DISABLE_LOCAL_SELF"] = "1"

from gateway.app.db import DEFAULT_POLICIES, db_session, init_db, utc_now_iso  # noqa: E402
from gateway.app.main import app  # noqa: E402
from gateway.app.security import encrypt_secret, hash_token  # noqa: E402
from gateway.app.services.linear_scaler import scale_financial_payload  # noqa: E402
from gateway.app.services.pii_engine import (  # noqa: E402
    LeakDetectedError,
    RedactionVault,
    assert_no_raw_leaks,
    redact_pii,
)
from gateway.app.services.privacy_router import decide_route, prepare_masked_payload  # noqa: E402
from gateway.app.services.scheduler import ClusterScheduler  # noqa: E402
from gateway.app.services.stream_rehydrator import StreamRehydrator  # noqa: E402


@pytest.fixture(autouse=True)
def reset_database():
    db_file = Path(os.environ["SIYAJ_DB_PATH"])
    for p in (db_file, Path(str(db_file) + "-wal"), Path(str(db_file) + "-shm")):
        if p.exists():
            p.unlink(missing_ok=True)
    init_db(db_file)
    yield


def test_saudi_pii_patterns_and_deduplication():
    sample = (
        "المفوض في شركة النخبة للتقنية (سجل تجاري: 1010456789) يحمل الهوية 1098765432 "
        "والجوال +966 55 123 4567 والبريد ceo@elite.sa. "
        "حساب الآيبان SA03 8000 0000 6080 1016 7519 والرقم الضريبي 310123456700003. "
        "تكرار نفس الهوية 1098765432 وكلمة سرى سرية: راتب الموظف السري في Acme Corp Holdings."
    )
    policies = dict(DEFAULT_POLICIES)
    masked, vault = redact_pii(sample, policies)

    # All raw secrets must be absent from masked output
    for raw_secret in [
        "1010456789",
        "1098765432",
        "+966 55 123 4567",
        "ceo@elite.sa",
        "SA03 8000 0000 6080 1016 7519",
        "310123456700003",
        "شركة النخبة للتقنية",
        "Acme Corp Holdings",
    ]:
        assert raw_secret not in masked

    # Deduplication: repeated ID maps to same [ID_1]
    assert masked.count("[ID_1]") == 2
    assert "[IBAN_1]" in masked
    assert "[VAT_1]" in masked
    assert "[CR_1]" in masked
    assert "[PHONE_1]" in masked
    assert "[EMAIL_1]" in masked
    assert "[ORG_1]" in masked
    assert "[TERM_1]" in masked

    # Fail-closed leak check must pass cleanly
    assert_no_raw_leaks(masked, vault)
    vault.wipe()


def test_linear_scaling_roundtrip_precision_and_exclusions():
    csv_payload = (
        "Year,Units,Margin%,Revenue_SAR,Cost_SAR\n"
        "2025,120,18.5%,1250000,750000\n"
        "2026,150,21.0%,1500000.50,820000.25\n"
        "Inline contract total: 500,000 ريال سعودي with 15% VAT in 2025."
    )
    vault = RedactionVault()
    scaled_text, count = scale_financial_payload(csv_payload, vault, enabled=True)

    assert vault.scaling_applied is True
    assert vault.k_factor is not None
    assert 0.173 <= vault.k_factor <= 0.887
    for bad in (0.25, 0.50, 0.75):
        assert abs(vault.k_factor - bad) > 0.02
    assert count == 5  # 4 CSV financial cells + 1 inline SAR figure

    # Years, quantities, percentages MUST NOT be scaled
    assert "2025,120,18.5%," in scaled_text
    assert "2026,150,21.0%," in scaled_text
    assert "15% VAT in 2025." in scaled_text

    # Raw monetary amounts MUST NOT appear unscaled
    assert "1250000" not in scaled_text
    assert "750000" not in scaled_text
    assert "500,000" not in scaled_text

    # Simulate Cloud computing total Revenue (Q1 + Q2) directly on scaled numbers
    amt_matches = re.findall(r"\[AMT:([0-9.]+)\]", scaled_text)
    assert len(amt_matches) == 5
    scaled_rev1 = float(amt_matches[0])
    scaled_rev2 = float(amt_matches[2])
    cloud_computed_sum = scaled_rev1 + scaled_rev2
    expected_true_sum = 1250000.0 + 1500000.50

    rehydrator = StreamRehydrator(vault)
    restored = rehydrator.feed(f"Total Revenue: [AMT:{cloud_computed_sum:.6f}] SAR") + rehydrator.flush()
    num_match = re.search(r"Total Revenue:\s*([0-9,]+\.\d+|[0-9,]+)\s*SAR", restored)
    assert num_match is not None
    restored_val = float(num_match.group(1).replace(",", ""))
    rel_err = abs(restored_val - expected_true_sum) / expected_true_sum
    assert rel_err < 0.0001  # Way below 0.01% precision threshold
    vault.wipe()


def test_stream_rehydrator_adversarial_1_char_chunks():
    policies = dict(DEFAULT_POLICIES)
    text = "تحويل مبلغ 950,000 ريال إلى شركة الرياض القابضة عبر الآيبان SA0380000000608010167519."
    masked, vault = prepare_masked_payload(text, policies)

    amt_tag = re.search(r"\[AMT:[0-9.]+\]", masked)
    assert amt_tag is not None

    cloud_reply = (
        f"تمت مراجعة [ORG_1] على الحساب [IBAN_1] بمبلغ {amt_tag.group(0)} ريال "
        "ورابط مرجعي [تقرير مالي](https://internal.local) بنجاح."
    )

    rehydrator = StreamRehydrator(vault)
    reconstructed = []
    # Adversarial 1-character SSE chunk stream
    for ch in cloud_reply:
        reconstructed.append(rehydrator.feed(ch))
    reconstructed.append(rehydrator.flush())
    final_output = "".join(reconstructed)

    # Zero leaked SIYAJ tags
    assert "[ORG_1]" not in final_output
    assert "[IBAN_1]" not in final_output
    assert "[AMT:" not in final_output

    # Exact values restored + normal Markdown brackets preserved
    assert "شركة الرياض القابضة" in final_output
    assert "SA0380000000608010167519" in final_output
    assert "950,000" in final_output
    assert "[تقرير مالي](https://internal.local)" in final_output
    vault.wipe()


def test_fail_closed_leak_gate_aborts_cloud():
    policies = dict(DEFAULT_POLICIES)
    text = "National ID: 1098765432 and IBAN SA0380000000608010167519"

    # Inject adversarial hook simulating an unmasked secret surviving into outbound payload
    def _inject_leak(masked: str, vault: RedactionVault) -> str:
        return masked + " LEAKED=1098765432"

    with pytest.raises(LeakDetectedError) as exc_info:
        prepare_masked_payload(text, policies, post_mask_hook=_inject_leak)
    assert "ID" in exc_info.value.leaked_categories

    # Also verify route decision respects global airgap -> LOCAL_LAN
    airgap_pol = dict(DEFAULT_POLICIES, global_airgap=True)
    dec = decide_route("Hello world", airgap_pol, local_nodes_online=1, cloud_provider_ready=True)
    assert dec.route_path == "LOCAL_LAN"


def test_four_laptop_idle_first_concurrent_scheduler():
    now = utc_now_iso()
    tok_hash = hash_token("dummy-token")
    tok_enc = encrypt_secret("dummy-token")

    laptops = [
        # 2 busy laptops (idle_seconds = 5, high CPU)
        ("node-busy-1", "Busy-Laptop-1", "192.168.1.11", 5, 65.0, "busy_user"),
        ("node-busy-2", "Busy-Laptop-2", "192.168.1.12", 10, 58.0, "busy_user"),
        # 2 idle laptops (idle_seconds = 300, low CPU)
        ("node-idle-3", "Idle-Laptop-3", "192.168.1.13", 300, 4.0, "idle_ready"),
        ("node-idle-4", "Idle-Laptop-4", "192.168.1.14", 320, 5.0, "idle_ready"),
    ]
    with db_session() as conn:
        for nid, name, ip, idle_s, cpu, st in laptops:
            conn.execute(
                """
                INSERT INTO nodes (
                    id, hostname, display_name, lan_ip, worker_port, token_hash, token_encrypted,
                    gpu_name, gpu_vendor, backend, vram_total_mb, vram_free_mb,
                    ram_total_mb, ram_free_mb, cpu_percent, disk_free_gb, idle_seconds,
                    status, active_jobs, loaded_model, recommended_ngl, recommended_ctx,
                    tokens_per_sec_avg, ewma_latency_ms, is_drained, auto_unload_minutes,
                    last_heartbeat_at, created_at
                ) VALUES (?, ?, ?, ?, 7701, ?, ?, 'RTX 4060', 'nvidia', 'cuda', 8192, 7500,
                          16384, 12000, ?, 120.0, ?, ?, 0, 'qwen2.5-3b-instruct-q4_k_m.gguf',
                          99, 8192, 42.0, 120.0, 0, 5, ?, ?)
                """,
                (nid, name, name, ip, tok_hash, tok_enc, cpu, idle_s, st, now, now),
            )

    sched = ClusterScheduler()
    # Two simultaneous prompts from Busy 1 & Busy 2 MUST land concurrently on Idle 3 & Idle 4
    first = sched.select_and_reserve_node(requested_model="qwen2.5-3b-instruct-q4_k_m.gguf")
    second = sched.select_and_reserve_node(requested_model="qwen2.5-3b-instruct-q4_k_m.gguf")

    assert first is not None and second is not None
    picked_ids = {first["id"], second["id"]}
    assert picked_ids == {"node-idle-3", "node-idle-4"}

    sched.release_node(first["id"], latency_ms=250, tokens_per_sec=45.0)
    sched.release_node(second["id"], latency_ms=280, tokens_per_sec=44.0)


def test_rbac_enforcement_and_worker_zip_packaging():
    with TestClient(app) as client:
        # 1. Health check
        h = client.get("/api/v1/health")
        assert h.status_code == 200
        assert h.json()["status"] == "ok"

        # 2. Initial admin setup
        setup_resp = client.post(
            "/api/v1/auth/setup",
            json={"username": "rootadmin", "display_name": "Root Admin", "password": "StrongPassword123!"},
        )
        assert setup_resp.status_code == 201
        admin_token = setup_resp.json()["access_token"]
        admin_hdr = {"Authorization": f"Bearer {admin_token}"}

        # 3. Create employee account
        emp_resp = client.post(
            "/api/v1/admin/users",
            headers=admin_hdr,
            json={
                "username": "analyst1",
                "display_name": "Analyst One",
                "password": "EmpPassword123!",
                "role": "employee",
            },
        )
        assert emp_resp.status_code == 201

        # 4. Login as employee -> verify strict 403 Forbidden on ALL admin endpoints
        login_emp = client.post(
            "/api/v1/auth/login",
            json={"username": "analyst1", "password": "EmpPassword123!"},
        )
        assert login_emp.status_code == 200
        emp_hdr = {"Authorization": f"Bearer {login_emp.json()['access_token']}"}

        for admin_path in [
            "/api/v1/admin/overview",
            "/api/v1/admin/nodes",
            "/api/v1/admin/policies",
            "/api/v1/admin/providers",
            "/api/v1/admin/audit",
            "/api/v1/admin/users",
        ]:
            r = client.get(admin_path, headers=emp_hdr)
            assert r.status_code == 403, f"Expected 403 for employee on {admin_path}, got {r.status_code}"

        # 5. Verify Fernet provider encryption never returns raw API key
        prov_resp = client.post(
            "/api/v1/admin/providers",
            headers=admin_hdr,
            json={
                "name": "Test OpenAI",
                "provider_type": "openai_compatible",
                "base_url": "https://api.openai.com/v1",
                "model_name": "gpt-4o-mini",
                "api_key": "sk-proj-supersecretkey99887766",
                "is_default": True,
            },
        )
        assert prov_resp.status_code == 201
        prov_json = prov_resp.json()
        assert "sk-proj-supersecretkey99887766" not in str(prov_json)
        assert prov_json["api_key_hint"].startswith("sk-p")

        # 6. Verify /download/worker.zip packaging integrity & pre-filled Gateway URL
        zip_resp = client.get("/download/worker.zip?code=654321&gateway_url=http://192.168.1.50:7700")
        assert zip_resp.status_code == 200
        assert zip_resp.headers["content-type"] == "application/zip"
        with zipfile.ZipFile(io.BytesIO(zip_resp.content)) as zf:
            names = set(zf.namelist())
            assert "sijaj-worker/worker/agent.py" in names
            assert "sijaj-worker/worker/hardware.py" in names
            assert "sijaj-worker/worker/llama_manager.py" in names
            assert "sijaj-worker/setup-worker.ps1" in names
            assert "sijaj-worker/Connect-SIYAJ-Worker.bat" in names
            ps1_body = zf.read("sijaj-worker/setup-worker.ps1").decode("utf-8")
            assert "http://192.168.1.50:7700" in ps1_body
            assert "654321" in ps1_body

        # 7. Verify /download/app.zip full standalone Windows package
        app_zip_resp = client.get("/download/app.zip")
        assert app_zip_resp.status_code == 200
        with zipfile.ZipFile(io.BytesIO(app_zip_resp.content)) as zf:
            app_names = set(zf.namelist())
            assert "SIYAJ/Start-SIYAJ.bat" in app_names
            assert "SIYAJ/gateway/app/main.py" in app_names
            assert "SIYAJ/scripts/start-gateway.ps1" in app_names


def test_local_gguf_import_and_self_node_registration():
    from gateway.app.services.local_runtime import SELF_NODE_ID, local_runtime

    fake_gguf = _TMP_DIR / "sample-mini-q4_k_m.gguf"
    fake_gguf.write_bytes(b"GGUF" + b"\x00" * 1024)

    imported = local_runtime.import_local_gguf(str(fake_gguf), display_name="Sample Mini Q4")
    assert imported["is_cached"] is True
    assert imported["filename"] == "sample-mini-q4_k_m.gguf"
    resolved, label = local_runtime.resolve_gguf_path("sample-mini-q4_k_m.gguf")
    assert resolved is not None and resolved.exists()
    assert label == "sample-mini-q4_k_m.gguf"

    # Temporarily enable self node registration to verify local-self upsert
    os.environ["SIYAJ_DISABLE_LOCAL_SELF"] = "0"
    try:
        local_runtime.register_and_heartbeat_self_node()
        with db_session() as conn:
            row = conn.execute("SELECT id, transport, status FROM nodes WHERE id = ?", (SELF_NODE_ID,)).fetchone()
        assert row is not None
        assert row["transport"] == "local"
        assert row["status"] == "idle_ready"
    finally:
        os.environ["SIYAJ_DISABLE_LOCAL_SELF"] = "1"


def test_websocket_peer_node_and_relay_room():
    import json
    import threading
    import time

    with TestClient(app) as client:
        # Setup admin + pairing code + pair peer node
        setup = client.post(
            "/api/v1/auth/setup",
            json={"username": "wsadmin", "display_name": "WS Admin", "password": "StrongPassword123!"},
        )
        assert setup.status_code == 201
        admin_hdr = {"Authorization": f"Bearer {setup.json()['access_token']}"}

        inv = client.post("/api/v1/peers/invite", headers=admin_hdr)
        assert inv.status_code == 200
        code = inv.json()["code"]
        assert inv.json()["invite"].startswith("sijaj://")

        paired = client.post(
            "/api/v1/nodes/pair",
            json={
                "code": code,
                "hostname": "Friend-PC",
                "display_name": "Friend-Laptop",
                "lan_ip": "10.0.0.5",
                "worker_port": 7700,
                "gpu_name": "RTX 4070",
                "gpu_vendor": "nvidia",
                "backend": "cuda",
                "vram_total_mb": 12288,
                "vram_free_mb": 11000,
                "ram_total_mb": 32768,
                "ram_free_mb": 24000,
            },
        )
        assert paired.status_code == 200
        node_id = paired.json()["node_id"]
        node_token = paired.json()["node_token"]

        # Connect WebSocket peer and serve a simulated streamed reply chunk back to host
        from gateway.app.services.peer_bridge import ws_node_registry

        with client.websocket_connect(
            "/api/v1/nodes/ws",
            headers={"X-Node-Id": node_id, "X-Node-Token": node_token},
        ) as ws:
            ws.send_text(
                json.dumps(
                    {
                        "type": "heartbeat",
                        "gpu_name": "RTX 4070",
                        "gpu_vendor": "nvidia",
                        "backend": "cuda",
                        "vram_total_mb": 12288,
                        "vram_free_mb": 11000,
                        "ram_total_mb": 32768,
                        "ram_free_mb": 24000,
                        "cpu_percent": 5.0,
                        "disk_free_gb": 200.0,
                        "idle_seconds": 999,
                        "loaded_model": "qwen2.5-3b.gguf",
                    }
                )
            )
            time.sleep(0.1)
            assert ws_node_registry.is_connected(node_id)

            # Verify relay room forwards text between two peers cleanly
            with client.websocket_connect("/api/v1/relay/ws/556677") as p1:
                with client.websocket_connect("/api/v1/relay/ws/556677") as p2:
                    p1.send_text("hello-from-peer-1")
                    received = p2.receive_text()
                    assert received == "hello-from-peer-1"

            # Verify bidirectional WS streaming on the TestClient's own event loop
            collected: list[str] = []

            async def _run_host_stream():
                async for ch in ws_node_registry.stream_ws_node_completion(
                    node_id, [{"role": "user", "content": "hi"}], timeout_seconds=5.0
                ):
                    collected.append(ch)

            assert client.portal is not None
            future = client.portal.start_task_soon(_run_host_stream)
            req_raw = ws.receive_text()
            req = json.loads(req_raw)
            assert req["type"] == "chat_request"
            ws.send_text(json.dumps({"type": "chat_chunk", "request_id": req["request_id"], "text": "مرحبا "}))
            ws.send_text(json.dumps({"type": "chat_chunk", "request_id": req["request_id"], "text": "سياج"}))
            ws.send_text(json.dumps({"type": "chat_done", "request_id": req["request_id"]}))
            future.result(timeout=5)
            assert "".join(collected) == "مرحبا سياج"


def _build_minimal_financial_pdf(lines: list[str]) -> bytes:
    """Create a real valid PDF containing multi-column financial rows readable by pypdf."""
    def _pdf_escape(s: str) -> str:
        return s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    ops = ["BT", "/F1 10 Tf"]
    y = 760
    for row in lines:
        ops.append(f"1 0 0 1 40 {y} Tm ({_pdf_escape(row)}) Tj")
        y -= 16
    ops.append("ET")
    stream_bytes = "\n".join(ops).encode("latin-1")

    objects = [
        b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\n",
        b"2 0 obj\n<< /Type /Pages /Kids [3 0 R] /Count 1 >>\nendobj\n",
        b"3 0 obj\n<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>\nendobj\n",
        b"4 0 obj\n<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>\nendobj\n",
        f"5 0 obj\n<< /Length {len(stream_bytes)} >>\nstream\n".encode("ascii") + stream_bytes + b"\nendstream\nendobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objects:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("ascii")
    )
    return bytes(out)


def test_financial_pdf_extraction_and_attached_document_injection():
    from gateway.app.routers.chat import build_direct_cloud_system_prompt, build_local_system_prompt
    from gateway.app.services.doc_parser import EphemeralAttachment, extract_text_from_file, format_attached_documents
    from gateway.app.services.linear_scaler import build_masked_cloud_system_prompt

    rows = [
        "Branch       Revenue_SAR   COGS_SAR    OpEx_SAR   Payroll_SAR   Quantity_Units",
        "Riyadh       3,250,000     1,410,000   385,000    620,000       940",
        "Jeddah       2,890,000     1,260,000   315,000    540,000       810",
        "Dammam       1,940,000       830,000   225,000    390,000       530",
        "Yanbu        1,120,000       495,000   140,000    215,000       290",
    ]
    pdf_bytes = _build_minimal_financial_pdf(rows)
    pdf_path = _TMP_DIR / "financial_report.pdf"
    pdf_path.write_bytes(pdf_bytes)

    extracted = extract_text_from_file(pdf_path, ".pdf")
    # Every COGS, OpEx, Payroll, Revenue, and Unit figure must survive intact
    for expected in [
        "COGS_SAR",
        "OpEx_SAR",
        "Payroll_SAR",
        "1,410,000",
        "385,000",
        "620,000",
        "1,260,000",
        "315,000",
        "540,000",
        "830,000",
        "225,000",
        "390,000",
        "495,000",
        "140,000",
        "215,000",
    ]:
        assert expected in extracted, f"Missing '{expected}' in extracted PDF text:\n{extracted}"

    att = EphemeralAttachment(
        id="att-1",
        user_id="u-1",
        filename="financial_report.pdf",
        size_bytes=len(pdf_bytes),
        extracted_text=extracted,
        extracted_chars=len(extracted),
        estimated_tokens=180,
        created_at=0.0,
    )
    wrapped = format_attached_documents([att])
    assert '<ATTACHED_DOCUMENT filename="financial_report.pdf"' in wrapped
    assert "</ATTACHED_DOCUMENT>" in wrapped
    assert "1,410,000" in wrapped and "385,000" in wrapped and "620,000" in wrapped

    # Verify all 3 system prompts forbid refusing uploaded files
    for sp in (
        build_local_system_prompt(),
        build_direct_cloud_system_prompt(),
        build_masked_cloud_system_prompt(True),
    ):
        assert "<ATTACHED_DOCUMENT" in sp
        assert "NEVER" in sp and "uploaded files" in sp

    # End-to-end upload API check returns extracted_chars + estimated_tokens
    with TestClient(app) as client:
        setup = client.post(
            "/api/v1/auth/setup",
            json={"username": "pdfadmin", "display_name": "PDF Admin", "password": "StrongPassword123!"},
        )
        assert setup.status_code == 201
        hdr = {"Authorization": f"Bearer {setup.json()['access_token']}"}
        up = client.post(
            "/api/v1/chat/upload",
            headers=hdr,
            files={"file": ("financial_report.pdf", pdf_bytes, "application/pdf")},
        )
        assert up.status_code == 200
        body = up.json()
        assert body["extracted_chars"] > 100
        assert body["estimated_tokens"] > 20
