from __future__ import annotations

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

_TMP_DIR = Path(tempfile.mkdtemp(prefix="sijaj_bugfixes_"))
os.environ.setdefault("SIYAJ_DATA_DIR", str(_TMP_DIR))
os.environ.setdefault("SIYAJ_DB_PATH", str(_TMP_DIR / "bugfixes.db"))
os.environ.setdefault("SIYAJ_DISABLE_LOCAL_SELF", "1")

from gateway.app.db import DEFAULT_POLICIES, db_session, init_db
from gateway.app.main import app
from gateway.app.security import encrypt_secret
from gateway.app.services import cloud_client
from gateway.app.services.domain_tools import detect_and_run_verified_calculations
from gateway.app.services.local_runtime import LocalRuntimeManager
from gateway.app.services.pii_engine import RedactionVault, assert_no_raw_leaks
from gateway.app.services.privacy_router import prepare_masked_payload
from gateway.app.services.scheduler import ClusterScheduler
from gateway.app.services.stream_rehydrator import rehydrate_full_text


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw_text.replace("\r\n", "\n").split("\n\n"):
        ev_name = "message"
        data_lines = []
        for line in block.splitlines():
            if line.startswith("event:"):
                ev_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            try:
                events.append((ev_name, json.loads("\n".join(data_lines))))
            except json.JSONDecodeError:
                pass
    return events


def test_pipe_table_masking_cr_person_and_domain_tools():
    sample = """تقرير مالي ربع سنوي - شركة المرسى للخدمات اللوجستية
السجل التجاري (CR): 4030284910
الآيبان: SA4420000001234567890123
الرقم الضريبي: 310123456700003
المدير المالي: خالد بن عبدالله العتيبي | رقم الهوية: 1084729361
CFO: Tariq Alharbi

اسم الفرع | السنة | الإيرادات | تكلفة البضاعة | المصروفات التشغيلية | مسير الرواتب | الوحدات
جدة | 2025 | 4,000,000 | 1,800,000 | 600,000 | 500,000 | 1200
الرياض | 2025 | 3,000,000 | 1,400,000 | 400,000 | 400,000 | 850
الدمام | 2025 | 2,000,000 | 900,000 | 300,000 | 300,000 | 600
ينبع | 2025 | 1,000,000 | 400,000 | 200,000 | 300,000 | 350

إجمالي الإيرادات: 10,000,000
"""
    tools_used, results, xml_local = detect_and_run_verified_calculations(sample)
    assert "income_statement" in tools_used
    totals = results["income_statement"]["totals"]
    assert totals["revenue"] == "10000000.00"
    assert totals["total_costs"] == "7500000.00"
    assert totals["net_profit"] == "2500000.00"
    assert totals["net_margin_pct"] == "25.00"
    assert totals["units"] == "3000"
    assert "VERIFIED_CALCULATIONS" in xml_local

    vault = RedactionVault()
    masked, vault = prepare_masked_payload(sample, dict(DEFAULT_POLICIES), vault=vault)
    try:
        assert_no_raw_leaks(masked, vault)
        assert "4030284910" not in masked
        assert "[CR_1]" in masked
        assert "SA4420000001234567890123" not in masked
        assert "1084729361" not in masked
        assert "خالد بن عبدالله العتيبي" not in masked
        assert "Tariq Alharbi" not in masked
        assert "[PERSON_" in masked
        assert "4,000,000" not in masked
        assert "10,000,000" not in masked
        assert "[AMT:" in masked
        # Non-monetary values preserved
        assert "2025" in masked
        assert "1200" in masked

        restored = rehydrate_full_text(masked, vault)
        assert "4030284910" in restored
        assert "خالد بن عبدالله العتيبي" in restored
        assert "Tariq Alharbi" in restored
        assert "4,000,000" in restored
        assert "10,000,000" in restored
    finally:
        vault.wipe()


def test_local_runtime_disables_qwen3_thinking_and_falls_back_to_reasoning():
    rt = LocalRuntimeManager(llama_port=18999)
    captured_payload: dict = {}
    statuses: list[tuple[str, str]] = []

    class _FakeResp:
        status_code = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_lines(self):
            yield 'data: {"choices":[{"delta":{"reasoning_content":"Step 1: check totals."},"finish_reason":null}]}'
            yield 'data: {"choices":[{"delta":{"reasoning_content":" Answer: 40."},"finish_reason":"stop"}]}'
            yield "data: [DONE]"

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, method, url, json=None, **kwargs):
            captured_payload.update(json or {})
            return _FakeResp()

    async def _on_status(stage: str, msg: str):
        statuses.append((stage, msg))

    async def _run():
        with patch.object(rt, "resolve_gguf_path", return_value=(Path(__file__), "Qwen3-14B-Q4_K_M.gguf")), \
             patch.object(rt, "ensure_model_loaded", new=AsyncMock(return_value="Qwen3-14B-Q4_K_M.gguf")), \
             patch.object(rt, "is_llama_running", return_value=True), \
             patch("gateway.app.services.local_runtime.httpx.AsyncClient", _FakeClient):
            rt.loaded_model_path = str(Path(__file__))
            chunks = []
            async for ch in rt.stream_local_completion(
                [{"role": "user", "content": "hi"}],
                model_ref="Qwen3-14B-Q4_K_M.gguf",
                on_status=_on_status,
            ):
                chunks.append(ch)
            return chunks

    chunks = asyncio.run(_run())
    assert captured_payload.get("chat_template_kwargs") == {"enable_thinking": False}
    assert any(st == "thinking" for st, _ in statuses)
    assert "Answer: 40." in "".join(chunks)
    assert rt.active_jobs == 0


def test_cloud_retry_and_gemini_503_fallback():
    provider = {
        "name": "gemini",
        "provider_type": "openai_compatible",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "model_name": "gemini-4-hydrogen",
    }
    statuses: list[tuple[str, str]] = []
    override: dict[str, str] = {}
    calls: list[dict] = []

    class _Resp503:
        status_code = 503

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aread(self):
            return b'{"error":{"code":503,"message":"high demand"}}'

    class _RespOK:
        status_code = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_lines(self):
            yield 'data: {"choices":[{"delta":{"content":"مرحبا [ORG_1]"},"finish_reason":null}]}'
            yield 'data: {"choices":[{"delta":{},"finish_reason":"stop"}]}'
            yield "data: [DONE]"

    class _FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, method, url, headers=None, json=None, **kwargs):
            calls.append(dict(json or {}))
            if (json or {}).get("model") == "gemini-4-hydrogen":
                return _Resp503()
            return _RespOK()

    async def _on_status(stage: str, msg: str):
        statuses.append((stage, msg))

    async def _run():
        with patch("gateway.app.services.cloud_client.httpx.AsyncClient", _FakeClient), \
             patch("gateway.app.services.cloud_client.asyncio.sleep", new=AsyncMock()):
            out = []
            async for ch in cloud_client.stream_cloud_completion(
                provider,
                "fake-key",
                [{"role": "user", "content": "hi"}],
                on_status=_on_status,
                model_override_out=override,
            ):
                out.append(ch)
            return out

    chunks = asyncio.run(_run())
    assert "".join(chunks) == "مرحبا [ORG_1]"
    assert calls[0].get("reasoning_effort") == "low"
    assert any(c.get("model") == "gemini-3.5-flash-lite" for c in calls)
    assert override.get("model") == "gemini-3.5-flash-lite (503 fallback)"
    assert any(st == "cloud_retrying" for st, _ in statuses)
    assert any(st == "cloud_fallback" for st, _ in statuses)


def test_masked_cloud_proxy_sse_preview_and_error_visibility():
    test_db = Path(os.environ["SIYAJ_DB_PATH"])
    for p in (test_db, Path(str(test_db) + "-wal"), Path(str(test_db) + "-shm")):
        p.unlink(missing_ok=True)
    init_db(test_db)

    with TestClient(app) as client:
        setup_resp = client.post(
            "/api/v1/auth/setup",
            json={"username": "admin_bf", "display_name": "Admin", "password": "StrongPassword123!"},
        )
        assert setup_resp.status_code == 201
        token = setup_resp.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        # Reject malformed curl Base URL in admin provider creation
        bad = client.post(
            "/api/v1/admin/providers",
            headers=headers,
            json={
                "name": "bad",
                "provider_type": "openai_compatible",
                "base_url": 'curl "https://example.com"',
                "model_name": "m",
                "api_key": "sk-1234567890",
            },
        )
        assert bad.status_code == 400

        # Add valid encrypted test provider
        good = client.post(
            "/api/v1/admin/providers",
            headers=headers,
            json={
                "name": "test-cloud",
                "provider_type": "openai_compatible",
                "base_url": "https://api.example.com/v1",
                "model_name": "gpt-test",
                "api_key": "sk-test-secret-key-12345",
                "is_default": True,
                "is_enabled": True,
            },
        )
        assert good.status_code == 201

        conv_id = client.post("/api/v1/chat/conversations", headers=headers, json={"title": "First"}).json()["id"]

        # 1) Simulate Cloud error -> MUST emit BOTH delta & error with 0.0 tok/s
        async def _fail_stream(*args, **kwargs):
            raise RuntimeError("Upstream 503 unavailable")
            yield ""  # pragma: no cover

        with patch("gateway.app.routers.chat.stream_cloud_completion", _fail_stream):
            resp = client.post(
                "/api/v1/chat/send",
                headers=headers,
                json={
                    "conversation_id": conv_id,
                    "content": "حلل شركة المرسى سجل تجاري (CR): 4030284910 بقيمة 4,000,000 ريال",
                    "routing_mode": "cloud",
                    "debug_outbound_payload": True,
                },
            )
        assert resp.status_code == 200
        evs = _parse_sse(resp.text)
        metas = [d for n, d in evs if n == "meta"]
        receipts = [d for n, d in evs if n == "redaction_receipt"]
        deltas = [d["text"] for n, d in evs if n == "delta"]
        errs = [d["message"] for n, d in evs if n == "error"]
        done = [d for n, d in evs if n == "done"][-1]

        # Old meta preview removed; ephemeral proof now travels ONLY inside redaction_receipt
        assert not any("masked_preview" in m for m in metas)
        assert receipts and receipts[-1].get("outbound_masked_preview")
        preview = receipts[-1]["outbound_masked_preview"]
        assert "4030284910" not in preview
        assert "4,000,000" not in preview
        assert "[CR_1]" in preview
        assert "[AMT:" in preview
        assert any("Upstream 503 unavailable" in d for d in deltas)
        assert any("Upstream 503 unavailable" in e for e in errs)
        assert done["status"] == "error"
        assert done["tokens_per_sec"] == 0.0

        # Ensure audit logs and persisted messages NEVER contain outbound_masked_preview or raw secrets
        with db_session() as conn:
            audit_rows = [dict(r) for r in conn.execute("SELECT detail_safe FROM audit_logs").fetchall()]
            for ar in audit_rows:
                assert "4030284910" not in ar["detail_safe"]
                assert "outbound_masked_preview" not in ar["detail_safe"]
            msg_rows = [dict(r) for r in conn.execute("SELECT attachments_json FROM messages WHERE role='assistant'").fetchall()]
            for mr in msg_rows:
                assert "outbound_masked_preview" not in (mr["attachments_json"] or "")


def test_debug_outbound_payload_admin_only_and_off_by_default():
    test_db = Path(os.environ["SIYAJ_DB_PATH"])
    for p in (test_db, Path(str(test_db) + "-wal"), Path(str(test_db) + "-shm")):
        p.unlink(missing_ok=True)
    init_db(test_db)

    async def _ok_stream(*args, **kwargs):
        yield "تم التحليل لـ [ORG_1] برقم سجل [CR_1]."

    with TestClient(app) as client:
        setup_resp = client.post(
            "/api/v1/auth/setup",
            json={"username": "admin_dbg", "display_name": "Admin", "password": "StrongPassword123!"},
        )
        assert setup_resp.status_code == 201
        admin_token = setup_resp.json()["access_token"]
        admin_headers = {"Authorization": f"Bearer {admin_token}"}

        # Policy MUST be OFF by default
        pol = client.get("/api/v1/admin/policies", headers=admin_headers).json()
        assert pol.get("debug_outbound_payload") is False

        client.post(
            "/api/v1/admin/providers",
            headers=admin_headers,
            json={
                "name": "dbg-cloud",
                "provider_type": "openai_compatible",
                "base_url": "https://api.example.com/v1",
                "model_name": "gpt-test",
                "api_key": "sk-test-secret-key-99999",
                "is_default": True,
                "is_enabled": True,
            },
        )

        # Create an employee account
        emp_create = client.post(
            "/api/v1/admin/users",
            headers=admin_headers,
            json={
                "username": "emp_dbg",
                "display_name": "Employee",
                "password": "EmployeePassword123!",
                "role": "employee",
            },
        )
        assert emp_create.status_code in (200, 201)
        emp_login = client.post(
            "/api/v1/auth/login",
            json={"username": "emp_dbg", "password": "EmployeePassword123!"},
        )
        assert emp_login.status_code == 200
        emp_headers = {"Authorization": f"Bearer {emp_login.json()['access_token']}"}

        admin_conv = client.post("/api/v1/chat/conversations", headers=admin_headers, json={"title": "A"}).json()["id"]
        emp_conv = client.post("/api/v1/chat/conversations", headers=emp_headers, json={"title": "E"}).json()["id"]
        sensitive_msg = "شركة المرسى سجل تجاري (CR): 4030284910 آيبان SA4420000001234567890123 مبلغ 4,000,000 ريال"

        with patch("gateway.app.routers.chat.stream_cloud_completion", _ok_stream):
            # 1. Admin with default OFF policy -> NO outbound_masked_preview
            r1 = client.post(
                "/api/v1/chat/send",
                headers=admin_headers,
                json={"conversation_id": admin_conv, "content": sensitive_msg, "routing_mode": "cloud"},
            )
            evs1 = _parse_sse(r1.text)
            receipts1 = [d for n, d in evs1 if n == "redaction_receipt"]
            assert receipts1 and "outbound_masked_preview" not in receipts1[-1]

            # 2. Admin turns policy ON -> Admin DOES receive exact masked preview with 0 raw secrets & no k factor
            upd = client.put(
                "/api/v1/admin/policies",
                headers=admin_headers,
                json={"debug_outbound_payload": True},
            )
            assert upd.status_code == 200
            assert upd.json()["debug_outbound_payload"] is True

            r2 = client.post(
                "/api/v1/chat/send",
                headers=admin_headers,
                json={"conversation_id": admin_conv, "content": sensitive_msg, "routing_mode": "cloud"},
            )
            evs2 = _parse_sse(r2.text)
            receipts2 = [d for n, d in evs2 if n == "redaction_receipt"]
            assert receipts2 and receipts2[-1].get("outbound_masked_preview")
            prev2 = receipts2[-1]["outbound_masked_preview"]
            assert "[CR_1]" in prev2 and "[IBAN_1]" in prev2 and "[AMT:" in prev2
            assert "4030284910" not in prev2
            assert "SA4420000001234567890123" not in prev2
            assert "4,000,000" not in prev2
            assert "k_factor" not in prev2

            # 3. Employee sends debug_outbound_payload=True even while policy is ON -> NEVER receives preview!
            r3 = client.post(
                "/api/v1/chat/send",
                headers=emp_headers,
                json={
                    "conversation_id": emp_conv,
                    "content": sensitive_msg,
                    "routing_mode": "cloud",
                    "debug_outbound_payload": True,
                },
            )
            evs3 = _parse_sse(r3.text)
            assert not any("outbound_masked_preview" in d for _, d in evs3)

        # Ensure NOTHING persisted to SQLite audit_logs or messages
        with db_session() as conn:
            for ar in conn.execute("SELECT detail_safe FROM audit_logs").fetchall():
                assert "outbound_masked_preview" not in (ar["detail_safe"] or "")
                assert "4030284910" not in (ar["detail_safe"] or "")
            for mr in conn.execute("SELECT attachments_json FROM messages WHERE role='assistant'").fetchall():
                assert "outbound_masked_preview" not in (mr["attachments_json"] or "")


def test_scheduler_releases_node_on_cancellation():
    test_db = Path(os.environ["SIYAJ_DB_PATH"])
    for p in (test_db, Path(str(test_db) + "-wal"), Path(str(test_db) + "-shm")):
        p.unlink(missing_ok=True)
    init_db(test_db)

    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO nodes (
                id, hostname, display_name, lan_ip, worker_port, token_hash,
                gpu_name, gpu_vendor, backend, vram_total_mb, vram_free_mb,
                ram_total_mb, ram_free_mb, cpu_percent, disk_free_gb, idle_seconds,
                status, active_jobs, loaded_model, recommended_ngl, recommended_ctx,
                tokens_per_sec_avg, ewma_latency_ms, is_drained, auto_unload_minutes,
                last_heartbeat_at, created_at
            ) VALUES (
                'n-cancel', 'host', 'Test PC', '127.0.0.1', 7701, 'hash',
                'GPU', 'amd', 'vulkan', 20000, 18000, 24000, 12000, 10.0, 100.0, 999,
                'idle_ready', 0, '', 99, 16384, 50.0, 100.0, 0, 5,
                '2099-01-01T00:00:00+00:00', '2026-01-01T00:00:00+00:00'
            )
            """
        )

    sched = ClusterScheduler()
    node = sched.select_and_reserve_node()
    assert node is not None and node["active_jobs"] == 1
    sched.release_node(node["id"])
    with db_session() as conn:
        row = conn.execute("SELECT active_jobs FROM nodes WHERE id = 'n-cancel'").fetchone()
        assert row["active_jobs"] == 0


def test_column_classifier_word_boundaries_and_term_resolution():
    from gateway.app.services.linear_scaler import _classify_column

    vault = RedactionVault()
    t_en = vault.register("TERM", "Salary")
    t_ar = vault.register("TERM", "راتب")
    try:
        # Word-boundary precision: "id" must NOT match "paid"/"ebitda", "rate" must NOT match "corporate"
        for fin_hdr in (
            "Paid",
            "EBITDA",
            "COGS",
            "COGS_SAR",
            "Revenue_SAR",
            "OpEx_SAR",
            "Payroll_SAR",
            f"Basic {t_en}",
            f"ال{t_ar} الأساسي",
            "المكافآت",
            "بدل السكن",
            "بدل النقل",
            "VAT Amount",
            "Tax Amount",
        ):
            assert _classify_column(fin_hdr, vault) == "financial", f"Expected financial for: {fin_hdr}"

        for forb_hdr in (
            "Employee_ID",
            "Quantity_Units",
            "Net Margin (%)",
            "VAT Rate %",
            "Tax ID",
            "Year",
            "عدد الوحدات",
            "نسبة الضريبة",
        ):
            assert _classify_column(forb_hdr, vault) == "forbidden", f"Expected forbidden for: {forb_hdr}"
    finally:
        vault.wipe()


def test_table1_branches_and_table2_payroll_scaling_invariant_k_0400492(tmp_path):
    import re
    from gateway.app.services.doc_parser import extract_text_from_file
    from tests.test_sijaj import _build_minimal_financial_pdf

    k = 0.400492

    def _assert_roundtrip(label: str, doc_text: str, must_scale: list[int], must_keep: list[str]) -> None:
        vault = RedactionVault(k_factor=k)
        masked, vault = prepare_masked_payload(doc_text, dict(DEFAULT_POLICIES), vault=vault)
        try:
            assert vault.scaling_applied is True, f"[{label}] scaling_applied must be True"
            assert vault.k_factor == k

            # ZERO raw monetary figures may survive unscaled outbound
            for val in must_scale:
                formatted = f"{val:,}"
                raw_plain = str(val)
                assert formatted not in masked, f"[{label}] Unscaled {formatted} leaked in:\n{masked}"
                assert not re.search(rf"(?<![\d.]){re.escape(raw_plain)}(?![\d.])", masked), (
                    f"[{label}] Unscaled {raw_plain} leaked in:\n{masked}"
                )

            # Verify every expected monetary value is encoded as [AMT:val*k] within < 1e-4 relative error
            amt_vals = [float(x) for x in re.findall(r"\[AMT:([-+]?\d+(?:\.\d+)?)\]", masked)]
            assert amt_vals, f"[{label}] Expected [AMT:...] tags in:\n{masked}"
            for val in must_scale:
                expected_scaled = val * k
                assert any(abs(a - expected_scaled) / max(1.0, expected_scaled) < 1e-4 for a in amt_vals), (
                    f"[{label}] Missing scaled tag for {val} (~{expected_scaled:.4f}) in {amt_vals[:20]}"
                )

            # Verify non-monetary values (years, units, percentages) are NOT wrapped in [AMT:...]
            for keep in must_keep:
                assert keep in masked, f"[{label}] Non-monetary value '{keep}' missing from:\n{masked}"
                assert f"[AMT:{keep}]" not in masked, f"[{label}] Non-monetary '{keep}' wrongly scaled!"

            # Re-hydration via StreamRehydrator recovers EXACT original integers (< 0.01% error)
            restored = rehydrate_full_text(masked, vault)
            for val in must_scale:
                expected_str = f"{val:,}"
                assert expected_str in restored, f"[{label}] Failed to restore exact '{expected_str}' in:\n{restored}"
                # Ensure NO 1/k inflation (~2.4969x)
                inflated_prefix = f"{int(val / k):,}"[:4]
                if inflated_prefix != expected_str[:4]:
                    assert inflated_prefix not in restored, (
                        f"[{label}] Found 1/k inflated value starting with {inflated_prefix} in:\n{restored}"
                    )
        finally:
            vault.wipe()

    # Variant 1: Pipe-separated multi-page tables with blank lines & [Page 2] break, NO SAR per cell
    v1_text = """Table 1 - Branches Performance (2026)
Branch_Name | Year | Revenue | COGS | OpEx | Payroll | Quantity_Units | Net Margin (%)
Jeddah_Ops | 2026 | 4,000,000 | 1,750,000 | 550,000 | 430,000 | 1,200 | 31.75%
Riyadh_Hub | 2026 | 3,000,000 | 1,300,000 | 420,000 | 475,000 | 850 | 26.83%

[Page 2]
Dammam_Port | 2026 | 2,000,000 | 880,000 | 260,000 | 260,000 | 600 | 30.00%
Yanbu_Terminal | 2026 | 1,000,000 | 440,000 | 130,000 | 130,000 | 350 | 30.00%

Table 2 - Monthly Payroll Schedule
Employee_ID | Employee Name | Basic Salary | Housing Allowance | Transport Allowance | Bonus | Deductions | Net Salary
1084729361 | Tariq Alharbi | 28,000 | 7,000 | 2,500 | 5,000 | 2,800 | 39,700
1092837465 | Khalid Alotaibi | 22,000 | 5,500 | 2,000 | 3,000 | 2,200 | 30,300

Table 3 - Tax Invoices
Invoice #INV-100: subtotal 3,650,000 SAR, VAT 15%, gross total 4,197,500 SAR.
"""
    _assert_roundtrip(
        "pipe_multipage",
        v1_text,
        must_scale=[4000000, 3000000, 2000000, 1000000, 1750000, 28000, 39700, 22000, 30300, 3650000, 4197500],
        must_keep=["2026", "1,200", "850", "600", "350", "31.75%", "15%"],
    )

    # Variant 2: Single-space header + pipe-separated rows (exact pypdf Case 10b mismatch!)
    v2_text = """Branch_Name Revenue_SAR COGS_SAR OpEx_SAR Payroll_SAR Quantity_Units
Jeddah_Ops | 4,000,000 | 1,750,000 | 550,000 | 430,000 | 1200
Riyadh_Hub | 3,000,000 | 1,300,000 | 420,000 | 475,000 | 850
Dammam_Port | 2,000,000 | 880,000 | 260,000 | 260,000 | 600
Yanbu_Terminal | 1,000,000 | 440,000 | 130,000 | 130,000 | 350
"""
    _assert_roundtrip(
        "mismatched_delim",
        v2_text,
        must_scale=[4000000, 3000000, 2000000, 1000000, 1750000, 1300000, 880000, 440000],
        must_keep=["1200", "850", "600", "350"],
    )

    # Variant 3: Single-space-separated Arabic/EN table rows with NO pipes and NO SAR per cell
    v3_text = """الفرع السنة الإيرادات التكاليف صافي الربح الوحدات
Jeddah_Ops 2026 4,000,000 2,730,000 1,270,000 1200
Riyadh_Hub 2026 3,000,000 2,195,000 805,000 850

الاسم الراتب الأساسي بدل السكن بدل النقل المكافآت صافي الراتب
خالد العتيبي 28,000 7,000 2,500 5,000 42,500
سعد الحربي 22,000 5,500 2,000 3,000 32,500
"""
    _assert_roundtrip(
        "single_space_ar",
        v3_text,
        must_scale=[4000000, 2730000, 1270000, 3000000, 2195000, 805000, 28000, 42500, 22000, 32500],
        must_keep=["2026", "1200", "850"],
    )

    # Variant 4: Real generated PDF extracted through doc_parser.extract_text_from_file()
    pdf_rows = [
        "Branch_Name  Revenue_SAR  COGS_SAR   OpEx_SAR  Payroll_SAR  Quantity_Units",
        "Jeddah_Ops   4,000,000    1,750,000  550,000   430,000      1200",
        "Riyadh_Hub   3,000,000    1,300,000  420,000   475,000      850",
        "Dammam_Port  2,000,000    880,000    260,000   260,000      600",
        "Yanbu_Term   1,000,000    440,000    130,000   130,000      350",
        " ",
        "Employee     Basic Salary  Housing  Bonus  Net Salary",
        "Tariq Ali    28,000        7,000    5,000  40,000",
        "Omar Saad    22,000        5,500    3,000  30,500",
        "Invoice Total: 3,650,000 SAR plus 15% VAT = 4,197,500 SAR",
    ]
    pdf_path = tmp_path / "sijaj_3table_test.pdf"
    pdf_path.write_bytes(_build_minimal_financial_pdf(pdf_rows))
    extracted = extract_text_from_file(pdf_path, ".pdf")
    tools, res, _ = detect_and_run_verified_calculations(extracted)
    assert "income_statement" in tools
    assert res["income_statement"]["totals"]["revenue"] == "10000000.00"
    _assert_roundtrip(
        "pdf_extracted",
        extracted,
        must_scale=[4000000, 3000000, 2000000, 1000000, 1750000, 28000, 40000, 22000, 30500, 3650000, 4197500],
        must_keep=["1200", "850", "600", "350", "15%"],
    )


def test_explicit_cloud_mode_never_falls_back_to_local_on_cloud_error():
    test_db = Path(os.environ["SIYAJ_DB_PATH"])
    for p in (test_db, Path(str(test_db) + "-wal"), Path(str(test_db) + "-shm")):
        p.unlink(missing_ok=True)
    init_db(test_db)

    async def _failing_cloud(*args, **kwargs):
        raise RuntimeError("Cloud provider error (500): upstream overloaded")
        yield  # pragma: no cover

    async def _should_not_run_local(*args, **kwargs):
        raise AssertionError("LOCAL_LAN must NEVER be called when routing_mode='cloud' fails!")
        yield  # pragma: no cover

    with TestClient(app) as client:
        tok = client.post(
            "/api/v1/auth/setup",
            json={"username": "admin_no_fb", "display_name": "Admin", "password": "StrongPassword123!"},
        ).json()["access_token"]
        hdr = {"Authorization": f"Bearer {tok}"}
        client.post(
            "/api/v1/admin/providers",
            headers=hdr,
            json={
                "name": "broken-cloud",
                "provider_type": "openai_compatible",
                "base_url": "https://api.example.com/v1",
                "model_name": "broken-model",
                "api_key": "sk-test-123456",
                "is_default": True,
                "is_enabled": True,
            },
        )
        conv_id = client.post("/api/v1/chat/conversations", headers=hdr, json={"title": "Cloud Test"}).json()["id"]
        with patch("gateway.app.routers.chat.stream_cloud_completion", _failing_cloud), patch(
            "gateway.app.routers.chat.stream_worker_completion", _should_not_run_local
        ):
            resp = client.post(
                "/api/v1/chat/send",
                headers=hdr,
                json={"conversation_id": conv_id, "content": "مرحبا", "routing_mode": "cloud"},
            )
        evs = _parse_sse(resp.text)
        err_evs = [d for n, d in evs if n == "error"]
        done_evs = [d for n, d in evs if n == "done"]
        assert err_evs and "Cloud API failed" in err_evs[0]["message"]
        assert done_evs and done_evs[-1]["status"] == "error"
        assert done_evs[-1]["route_path"] != "LOCAL_LAN"


def test_explicit_cloud_mode_never_falls_back_to_local_on_leak_abort():
    from gateway.app.services.pii_engine import LeakDetectedError

    test_db = Path(os.environ["SIYAJ_DB_PATH"])
    for p in (test_db, Path(str(test_db) + "-wal"), Path(str(test_db) + "-shm")):
        p.unlink(missing_ok=True)
    init_db(test_db)

    async def _should_not_run_local(*args, **kwargs):
        raise AssertionError("LOCAL_LAN must NEVER run silently when routing_mode='cloud' triggers leak gate!")
        yield  # pragma: no cover

    with TestClient(app) as client:
        tok = client.post(
            "/api/v1/auth/setup",
            json={"username": "admin_leak_blk", "display_name": "Admin", "password": "StrongPassword123!"},
        ).json()["access_token"]
        hdr = {"Authorization": f"Bearer {tok}"}
        client.post(
            "/api/v1/admin/providers",
            headers=hdr,
            json={
                "name": "ok-cloud",
                "provider_type": "openai_compatible",
                "base_url": "https://api.example.com/v1",
                "model_name": "gpt-test",
                "api_key": "sk-test-123456",
                "is_default": True,
                "is_enabled": True,
            },
        )
        conv_id = client.post("/api/v1/chat/conversations", headers=hdr, json={"title": "Leak Test"}).json()["id"]
        with patch(
            "gateway.app.routers.chat.assert_no_raw_leaks",
            side_effect=LeakDetectedError(["ORG"]),
        ), patch("gateway.app.routers.chat.stream_worker_completion", _should_not_run_local):
            resp = client.post(
                "/api/v1/chat/send",
                headers=hdr,
                json={
                    "conversation_id": conv_id,
                    "content": "شركة المرسى للخدمات اللوجستية مبلغ 4,000,000 SAR",
                    "routing_mode": "cloud",
                },
            )
        evs = _parse_sse(resp.text)
        err_evs = [d for n, d in evs if n == "error"]
        done_evs = [d for n, d in evs if n == "done"]
        assert err_evs and "Privacy Gate" in err_evs[0]["message"]
        assert done_evs and done_evs[-1]["route_path"] == "BLOCKED"
        assert done_evs[-1]["status"] == "blocked"


def test_cross_segment_org_vault_sweep_prevents_false_leak_abort():
    from gateway.app.services.pii_engine import RedactionVault, assert_no_raw_leaks, sweep_vault_literals

    vault = RedactionVault()
    # Simulate ORG registered in a later segment (e.g. scaled_calc_xml / rag_xml)
    seg1 = "تقرير شركة المرسى العام لعام 2026"
    seg2_tok = vault.register("ORG", "شركة المرسى")
    combined = f"{seg1}\n\n{seg2_tok}"
    swept = sweep_vault_literals(combined, vault)
    assert "شركة المرسى" not in swept
    assert_no_raw_leaks(swept, vault)

    # Confirm Cloud client uses generous max_tokens >= 8192 so Section 5 is never truncated
    cc_src = Path("gateway/app/services/cloud_client.py").read_text(encoding="utf-8")
    assert '"max_tokens": 8192' in cc_src
    assert '"maxOutputTokens": 8192' in cc_src
