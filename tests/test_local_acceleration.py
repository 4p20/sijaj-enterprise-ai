from __future__ import annotations

import asyncio
import os
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

_TMP_DIR = Path(tempfile.mkdtemp(prefix="sijaj_accel_"))
os.environ.setdefault("SIYAJ_DATA_DIR", str(_TMP_DIR))
os.environ.setdefault("SIYAJ_DB_PATH", str(_TMP_DIR / "accel.db"))
os.environ.setdefault("SIYAJ_DISABLE_LOCAL_SELF", "1")

from gateway.app import config  # noqa: E402
from gateway.app.db import init_db  # noqa: E402
from gateway.app.services.local_runtime import LocalRuntimeManager  # noqa: E402
from worker.hardware import (  # noqa: E402
    OffloadPlan,
    build_acceleration_plan,
    build_llama_cmd_variants,
    find_speculative_draft,
)


def _touch_sized(path: Path, size_mb: int) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        fh.seek(max(0, size_mb * 1024 * 1024 - 1))
        fh.write(b"\x00")
    return path


def test_find_speculative_draft_matching_and_guards(tmp_path: Path):
    models_dir = tmp_path / "models"
    drafts_dir = models_dir / "drafts"
    q3_14b = _touch_sized(models_dir / "Qwen3-14B-Q4_K_M.gguf", 8584)
    q25_14b = _touch_sized(models_dir / "Qwen2.5-14B-Instruct-Q4_K_M.gguf", 8571)
    q25_3b = _touch_sized(models_dir / "qwen2.5-3b-instruct-q4_k_m.gguf", 2000)
    q25_vl = _touch_sized(models_dir / "Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf", 4466)
    dspark = _touch_sized(drafts_dir / "Qwen3-14B-DSpark-Q4_K_M.gguf", 1658)
    q25_05b = _touch_sized(drafts_dir / "Qwen2.5-0.5B-Instruct-Q4_K_M.gguf", 379)

    # RX 7900 XT registry usable VRAM (~16626 MB)
    hit_q3 = find_speculative_draft(
        q3_14b, [drafts_dir, models_dir], backend="vulkan", usable_vram_mb=16626, model_size_mb=8584
    )
    assert hit_q3 is not None
    assert hit_q3[0] == "draft-dspark"
    assert hit_q3[1] == dspark
    assert hit_q3[2] == 3

    hit_q25 = find_speculative_draft(
        q25_14b, [drafts_dir, models_dir], backend="vulkan", usable_vram_mb=16626, model_size_mb=8571
    )
    assert hit_q25 is not None
    assert hit_q25[0] == "draft-simple"
    assert hit_q25[1] == q25_05b
    assert hit_q25[2] == 2

    # Never pair qwen2.5-3b as a draft for Qwen2.5-14B when 0.5B is absent
    q25_05b.unlink()
    assert (
        find_speculative_draft(
            q25_14b, [drafts_dir, models_dir], backend="vulkan", usable_vram_mb=16626, model_size_mb=8571
        )
        is None
    )

    # Never cross-pair Qwen3 DSpark onto Qwen2.5, never draft VL/draft models, never self-draft
    assert (
        find_speculative_draft(
            q25_vl, [drafts_dir, models_dir], backend="vulkan", usable_vram_mb=16626, model_size_mb=4466
        )
        is None
    )
    assert (
        find_speculative_draft(
            dspark, [drafts_dir, models_dir], backend="vulkan", usable_vram_mb=16626, model_size_mb=1658
        )
        is None
    )
    assert (
        find_speculative_draft(
            q25_3b, [drafts_dir, models_dir], backend="vulkan", usable_vram_mb=16626, model_size_mb=2000
        )
        is None
    )

    # VRAM guard disables draft when insufficient headroom, and CPU never enables draft
    assert (
        find_speculative_draft(
            q3_14b, [drafts_dir, models_dir], backend="vulkan", usable_vram_mb=11000, model_size_mb=8584
        )
        is None
    )
    assert (
        find_speculative_draft(
            q3_14b, [drafts_dir, models_dir], backend="cpu", usable_vram_mb=16626, model_size_mb=8584
        )
        is None
    )


def test_build_acceleration_plan_kv_precision_and_variants(tmp_path: Path):
    models_dir = tmp_path / "models"
    drafts_dir = models_dir / "drafts"
    q3_14b = _touch_sized(models_dir / "Qwen3-14B-Q4_K_M.gguf", 8584)
    q3_30b = _touch_sized(models_dir / "Qwen3-30B-A3B-Q4_K_M.gguf", 17697)
    dspark = _touch_sized(drafts_dir / "Qwen3-14B-DSpark-Q4_K_M.gguf", 1658)
    plan = OffloadPlan(ngl=99, ctx=16384, threads=9)

    # 20 GB RX 7900 XT + 14B + DSpark -> f16 KV + speculative enabled
    accel_rx = build_acceleration_plan(
        q3_14b,
        plan=plan,
        backend="vulkan",
        vram_total_mb=20464,
        vram_free_mb=17394,
        model_size_mb=8584,
        draft_dirs=[drafts_dir],
        speculative_enabled=True,
    )
    assert accel_rx.enabled is True
    assert accel_rx.kv_cache_type == "f16"
    assert accel_rx.spec_type == "draft-dspark"
    assert accel_rx.draft_n_max == 3

    variants = build_llama_cmd_variants(Path("llama-server.exe"), q3_14b, port=18080, plan=plan, accel=accel_rx)
    assert len(variants) == 3
    v0, spec0 = variants[0]
    v1, spec1 = variants[1]
    v2, spec2 = variants[2]
    assert spec0 is True and spec1 is False and spec2 is False
    assert "-md" in v0 and str(dspark) in v0
    assert "-ngld" in v0 and "99" in v0
    assert "--spec-type" in v0 and "draft-dspark" in v0
    assert "--spec-draft-n-max" in v0 and "3" in v0
    assert "-np" in v0 and "--kv-unified" in v0 and "-ub" in v0 and "--cache-reuse" in v0
    assert "-ctk" not in v0 and "-ctv" not in v0
    assert "-md" not in v1 and "--spec-type" not in v1
    assert "-fa" not in v2

    # Policy off disables speculative variant cleanly (2 variants only)
    accel_off = build_acceleration_plan(
        q3_14b,
        plan=plan,
        backend="vulkan",
        vram_total_mb=20464,
        vram_free_mb=17394,
        model_size_mb=8584,
        draft_dirs=[drafts_dir],
        speculative_enabled=False,
    )
    assert accel_off.enabled is False
    assert len(build_llama_cmd_variants(Path("llama-server.exe"), q3_14b, port=18080, plan=plan, accel=accel_off)) == 2

    # Tight VRAM (30B MoE on 20 GB or 14B on 12 GB) switches automatically to q8_0 KV cache
    accel_30b = build_acceleration_plan(
        q3_30b,
        plan=plan,
        backend="vulkan",
        vram_total_mb=20464,
        vram_free_mb=17394,
        model_size_mb=17697,
        draft_dirs=[drafts_dir],
    )
    assert accel_30b.kv_cache_type == "q8_0"
    v_tight = build_llama_cmd_variants(Path("llama-server.exe"), q3_30b, port=18080, plan=plan, accel=accel_30b)[0][0]
    assert "-ctk" in v_tight and "q8_0" in v_tight and "-ctv" in v_tight

    accel_12g = build_acceleration_plan(
        q3_14b,
        plan=plan,
        backend="vulkan",
        vram_total_mb=12288,
        vram_free_mb=10444,
        model_size_mb=8584,
        draft_dirs=[drafts_dir],
    )
    assert accel_12g.enabled is False
    assert accel_12g.kv_cache_type == "q8_0"


def test_local_runtime_fallback_on_spec_crash_and_health_crash(tmp_path: Path):
    init_db(Path(os.environ["SIYAJ_DB_PATH"]))
    rt = LocalRuntimeManager(llama_port=18997)
    model_path = _touch_sized(tmp_path / "Qwen3-14B-Q4_K_M.gguf", 8584)
    draft_dir = tmp_path / "drafts"
    _touch_sized(draft_dir / "Qwen3-14B-DSpark-Q4_K_M.gguf", 1658)
    fake_bin = tmp_path / "llama-server.exe"
    fake_bin.write_bytes(b"")

    spawned_cmds: list[list[str]] = []

    class _Proc:
        def __init__(self, idx: int):
            self.idx = idx
            self.polls = 0

        def poll(self):
            self.polls += 1
            # Variant 0 crashes during /health polling (after 7th poll), Variant 1 stays healthy
            if self.idx == 0 and self.polls >= 7:
                return 1
            return None

        def terminate(self):
            pass

        def wait(self, timeout=None):
            return 0

        def kill(self):
            pass

    def _fake_popen(cmd, **kwargs):
        spawned_cmds.append(list(cmd))
        return _Proc(len(spawned_cmds) - 1)

    class _Resp:
        def __init__(self, status_code: int):
            self.status_code = status_code

    class _Client:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            # Variant 0 hasn't become healthy yet before dying; Variant 1 returns 200
            return _Resp(503 if len(spawned_cmds) == 1 else 200)

    hw = {
        "backend": "vulkan",
        "vram_total_mb": 20464,
        "vram_free_mb": 17394,
        "ram_free_mb": 16000,
    }

    async def _run():
        with patch.object(config, "DRAFTS_CACHE_DIR", draft_dir), \
             patch.object(config, "MODELS_CACHE_DIR", tmp_path), \
             patch.object(rt, "resolve_gguf_path", return_value=(model_path, model_path.name)), \
             patch.object(rt, "ensure_llama_binary_async", new=AsyncMock(return_value=fake_bin)), \
             patch.object(rt, "detect_hardware", return_value=hw), \
             patch("gateway.app.services.local_runtime.subprocess.Popen", side_effect=_fake_popen), \
             patch("gateway.app.services.local_runtime.httpx.AsyncClient", _Client), \
             patch("gateway.app.services.local_runtime.asyncio.sleep", new=AsyncMock()):
            return await rt.ensure_model_loaded(model_path.name)

    loaded = asyncio.run(_run())
    assert loaded == model_path.name
    assert len(spawned_cmds) == 2
    assert "--spec-type" in spawned_cmds[0]
    assert "--spec-type" not in spawned_cmds[1]
    assert rt.active_acceleration["enabled"] is False
    rt.unload()


def test_stream_local_completion_captures_timings_and_draft_acceptance():
    rt = LocalRuntimeManager(llama_port=18998)
    captured_payload: dict = {}

    class _FakeResp:
        status_code = 200

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_lines(self):
            yield 'data: {"choices":[{"delta":{"content":"مرحبا"}}]}'
            yield (
                'data: {"choices":[{"delta":{},"finish_reason":"stop"}],'
                '"timings":{"prompt_per_second":1012.5,"predicted_per_second":96.42,'
                '"predicted_n":240,"draft_n":300,"draft_n_accepted":180}}'
            )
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

    async def _run():
        with patch.object(rt, "resolve_gguf_path", return_value=(Path(__file__), "Qwen3-14B-Q4_K_M.gguf")), \
             patch.object(rt, "ensure_model_loaded", new=AsyncMock(return_value="Qwen3-14B-Q4_K_M.gguf")), \
             patch.object(rt, "is_llama_running", return_value=True), \
             patch("gateway.app.services.local_runtime.httpx.AsyncClient", _FakeClient):
            rt.loaded_model_path = str(Path(__file__))
            return [ch async for ch in rt.stream_local_completion([{"role": "user", "content": "hi"}], model_ref="Qwen3-14B-Q4_K_M.gguf")]

    chunks = asyncio.run(_run())
    assert "".join(chunks) == "مرحبا"
    assert captured_payload.get("chat_template_kwargs") == {"enable_thinking": False}
    assert rt.last_tps == 96.42
    assert rt.last_request_metrics["tps"] == 96.42
    assert rt.last_request_metrics["completion_tokens"] == 240
    assert rt.last_request_metrics["prompt_tps"] == 1012.5
    assert rt.last_request_metrics["draft_n"] == 300
    assert rt.last_request_metrics["draft_n_accepted"] == 180
    assert rt.last_request_metrics["spec_acceptance"] == 0.6
    assert rt.active_acceleration["last_spec_acceptance"] == 0.6


def test_drafts_dir_excluded_from_available_local_ggufs(tmp_path: Path):
    init_db(Path(os.environ["SIYAJ_DB_PATH"]))
    rt = LocalRuntimeManager(llama_port=18996)
    models_dir = tmp_path / "models_cache"
    drafts_dir = models_dir / "drafts"
    _touch_sized(models_dir / "Qwen3-14B-Q4_K_M.gguf", 1)
    _touch_sized(drafts_dir / "Qwen3-14B-DSpark-Q4_K_M.gguf", 1)

    with patch.object(config, "MODELS_CACHE_DIR", models_dir):
        names = rt.list_available_local_ggufs()

    assert "Qwen3-14B-Q4_K_M.gguf" in names
    assert "Qwen3-14B-DSpark-Q4_K_M.gguf" not in names
