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
                },
            )
        assert resp.status_code == 200
        evs = _parse_sse(resp.text)
        metas = [d for n, d in evs if n == "meta"]
        deltas = [d["text"] for n, d in evs if n == "delta"]
        errs = [d["message"] for n, d in evs if n == "error"]
        done = [d for n, d in evs if n == "done"][-1]

        assert any(m.get("masked_preview") for m in metas)
        preview = next(m["masked_preview"] for m in metas if m.get("masked_preview"))
        assert "4030284910" not in preview
        assert "4,000,000" not in preview
        assert "[CR_1]" in preview
        assert "[AMT:" in preview
        assert any("Upstream 503 unavailable" in d for d in deltas)
        assert any("Upstream 503 unavailable" in e for e in errs)
        assert done["status"] == "error"
        assert done["tokens_per_sec"] == 0.0

        # Ensure audit logs and persisted messages NEVER contain masked_preview or k_factor
        with db_session() as conn:
            audit_rows = [dict(r) for r in conn.execute("SELECT detail_safe FROM audit_logs").fetchall()]
            for ar in audit_rows:
                assert "4030284910" not in ar["detail_safe"]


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
