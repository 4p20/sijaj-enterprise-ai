from __future__ import annotations

import json
import re
import time
from typing import Any, Awaitable, Callable

from gateway.app.db import db_session
from gateway.app.security import decrypt_secret
from gateway.app.services.cloud_client import stream_cloud_completion
from gateway.app.services.local_runtime import SELF_NODE_ID, local_runtime
from gateway.app.services.pii_engine import (
    LeakDetectedError,
    RedactionVault,
    assert_no_raw_leaks,
    sweep_vault_literals,
)
from gateway.app.services.privacy_router import (
    decide_route,
    estimate_tokens,
    prepare_masked_payload,
)
from gateway.app.services.scheduler import scheduler, stream_worker_completion
from gateway.app.services.stream_rehydrator import StreamRehydrator

DeltaCallback = Callable[[str], Awaitable[None]]


def _get_cloud_provider(provider_id: str | None = None) -> dict[str, Any] | None:
    with db_session() as conn:
        if provider_id:
            row = conn.execute(
                "SELECT * FROM providers WHERE id = ? AND is_enabled = 1", (provider_id,)
            ).fetchone()
            if row:
                return dict(row)
        row = conn.execute(
            "SELECT * FROM providers WHERE is_enabled = 1 ORDER BY is_default DESC, created_at ASC LIMIT 1"
        ).fetchone()
    return dict(row) if row else None


def _get_local_model_ref(model_slug: str | None = None) -> str:
    if model_slug and model_slug.startswith("ollama:"):
        return model_slug
    with db_session() as conn:
        if model_slug:
            row = conn.execute(
                "SELECT filename FROM models WHERE slug = ? OR filename = ? LIMIT 1",
                (model_slug, model_slug),
            ).fetchone()
            if row:
                return str(row["filename"])
            return model_slug
        row = conn.execute(
            "SELECT filename FROM models ORDER BY is_cached DESC, is_default_local DESC LIMIT 1"
        ).fetchone()
    return str(row["filename"]) if row else ""


def extract_json_object(raw_text: str) -> dict[str, Any] | None:
    """Resiliently extract a JSON object from raw text, fenced ```json blocks, or first {...} span."""
    if not raw_text:
        return None
    s = raw_text.strip()
    try:
        parsed = json.loads(s)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    # Fenced block
    fenced = re.search(r"```(?:json)?\s*(\{[\s\S]*?\})\s*```", s, re.IGNORECASE)
    if fenced:
        try:
            parsed = json.loads(fenced.group(1))
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass

    # Balanced brace scan for first valid JSON object
    start = s.find("{")
    while start != -1:
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(s)):
            ch = s[i]
            if esc:
                esc = False
                continue
            if ch == "\\" and in_str:
                esc = True
                continue
            if ch == '"':
                in_str = not in_str
                continue
            if in_str:
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    candidate = s[start : i + 1]
                    try:
                        parsed = json.loads(candidate)
                        if isinstance(parsed, dict):
                            return parsed
                    except Exception:
                        break
        start = s.find("{", start + 1)
    return None


def _blocked_reason_text(reason: str) -> str:
    if reason == "global_airgap_blocks_cloud":
        return "Cloud routing is blocked because Global Air-Gap Killswitch is active."
    if reason == "cloud_provider_not_configured":
        return "No enabled Cloud AI provider is configured. Add one in Admin → Cloud Providers or switch to Local."
    if reason == "masked_cloud_proxy_disabled":
        return "Masked Cloud Proxy is disabled by Admin privacy policy."
    if reason == "direct_cloud_disabled":
        return "Direct Cloud routing is disabled by Admin privacy policy."
    return "Request blocked by SIYAJ fail-closed privacy policy (no eligible route)."


async def run_focused_llm_pass(
    *,
    messages: list[dict[str, str]],
    routing_mode: str,
    policies: dict[str, Any],
    model_slug: str = "",
    preferred_node_id: str | None = None,
    provider_id: str | None = None,
    vault: RedactionVault | None = None,
    temperature: float = 0.15,
    on_delta: DeltaCallback | None = None,
) -> dict[str, Any]:
    """
    Execute a single focused sequential LLM pass on ONE loaded local model OR Masked Cloud Proxy.
    STRICT: Never silently falls back to Local when routing_mode='cloud'.
    """
    mode = (routing_mode or "local").lower().strip()
    if mode not in ("auto", "local", "cloud"):
        mode = "local"

    combined_text = "\n\n".join(m.get("content", "") for m in messages)
    prompt_tokens = estimate_tokens(combined_text)
    provider = _get_cloud_provider(provider_id)
    online_nodes = scheduler.count_online_nodes()

    decision = decide_route(
        combined_text,
        policies,
        routing_mode=mode,
        force_local=(mode == "local"),
        force_cloud=(mode == "cloud"),
        local_nodes_online=online_nodes,
        cloud_provider_ready=(provider is not None),
    )

    t0 = time.perf_counter()
    if decision.route_path == "BLOCKED":
        return {
            "text": "",
            "blocked": True,
            "error": _blocked_reason_text(decision.reason),
            "reason": decision.reason,
            "route_path": "BLOCKED",
            "model_used": "",
            "node_name": "",
            "provider_name": "",
            "duration_ms": int((time.perf_counter() - t0) * 1000),
            "tokens_per_sec": 0.0,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": 0,
            "context_used": prompt_tokens,
            "context_max": 0,
        }

    if decision.route_path == "MASKED_CLOUD_PROXY" and provider is not None:
        active_vault = vault or RedactionVault()
        try:
            masked_msgs: list[dict[str, str]] = []
            for m in messages:
                role = m.get("role", "user")
                content = m.get("content", "")
                if role == "system":
                    masked_msgs.append({"role": role, "content": content})
                else:
                    m_txt, active_vault = prepare_masked_payload(content, policies, vault=active_vault)
                    masked_msgs.append({"role": role, "content": m_txt})
            # Cross-segment sweep & final leak gate
            for item in masked_msgs:
                if item["role"] != "system":
                    item["content"] = sweep_vault_literals(item["content"], active_vault)
                    assert_no_raw_leaks(item["content"], active_vault)
        except LeakDetectedError as exc:
            return {
                "text": "",
                "blocked": True,
                "error": f"Fail-closed Privacy Gate aborted outbound call: {exc}",
                "reason": "leak_abort_cloud_blocked",
                "route_path": "BLOCKED",
                "model_used": "",
                "node_name": "",
                "provider_name": str(provider.get("name") or ""),
                "duration_ms": int((time.perf_counter() - t0) * 1000),
                "tokens_per_sec": 0.0,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": 0,
                "context_used": prompt_tokens,
                "context_max": int(provider.get("max_context_tokens") or 128000),
            }

        api_key = decrypt_secret(provider["api_key_encrypted"])
        rehydrator = StreamRehydrator(active_vault)
        model_override: dict[str, str] = {}
        chunks: list[str] = []
        used_model = str(provider.get("model_name") or "")
        try:
            async for raw_chunk in stream_cloud_completion(
                provider,
                api_key,
                masked_msgs,
                temperature=temperature,
                model_override_out=model_override,
            ):
                if model_override.get("model"):
                    used_model = model_override["model"]
                clean_chunk = rehydrator.feed(raw_chunk)
                if clean_chunk:
                    chunks.append(clean_chunk)
                    if on_delta is not None:
                        await on_delta(clean_chunk)
            tail = rehydrator.flush()
            if tail:
                chunks.append(tail)
                if on_delta is not None:
                    await on_delta(tail)
        except Exception as exc:
            return {
                "text": "".join(chunks),
                "blocked": False,
                "error": f"Cloud API error: {str(exc)[:260]}",
                "reason": "cloud_error",
                "route_path": "MASKED_CLOUD_PROXY",
                "model_used": used_model,
                "node_name": "",
                "provider_name": str(provider.get("name") or ""),
                "duration_ms": int((time.perf_counter() - t0) * 1000),
                "tokens_per_sec": 0.0,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": estimate_tokens("".join(chunks)),
                "context_used": prompt_tokens,
                "context_max": int(provider.get("max_context_tokens") or 128000),
            }

        elapsed = max(0.01, time.perf_counter() - t0)
        full_text = "".join(chunks)
        comp_tokens = estimate_tokens(full_text)
        ctx_max = int(provider.get("max_context_tokens") or 128000)
        return {
            "text": full_text,
            "blocked": False,
            "error": "",
            "reason": decision.reason,
            "route_path": "MASKED_CLOUD_PROXY",
            "model_used": used_model,
            "node_name": "",
            "provider_name": str(provider.get("name") or ""),
            "duration_ms": int(elapsed * 1000),
            "tokens_per_sec": round(comp_tokens / elapsed, 2) if comp_tokens > 0 else 0.0,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": comp_tokens,
            "context_used": prompt_tokens + comp_tokens,
            "context_max": ctx_max,
        }

    if decision.route_path == "DIRECT_CLOUD" and provider is not None:
        api_key = decrypt_secret(provider["api_key_encrypted"])
        model_override = {}
        chunks = []
        used_model = str(provider.get("model_name") or "")
        try:
            async for chunk in stream_cloud_completion(
                provider,
                api_key,
                messages,
                temperature=temperature,
                model_override_out=model_override,
            ):
                if model_override.get("model"):
                    used_model = model_override["model"]
                chunks.append(chunk)
                if on_delta is not None:
                    await on_delta(chunk)
        except Exception as exc:
            return {
                "text": "".join(chunks),
                "blocked": False,
                "error": f"Cloud API error: {str(exc)[:260]}",
                "reason": "cloud_error",
                "route_path": "DIRECT_CLOUD",
                "model_used": used_model,
                "node_name": "",
                "provider_name": str(provider.get("name") or ""),
                "duration_ms": int((time.perf_counter() - t0) * 1000),
                "tokens_per_sec": 0.0,
                "prompt_tokens": prompt_tokens,
                "completion_tokens": estimate_tokens("".join(chunks)),
                "context_used": prompt_tokens,
                "context_max": int(provider.get("max_context_tokens") or 128000),
            }
        elapsed = max(0.01, time.perf_counter() - t0)
        full_text = "".join(chunks)
        comp_tokens = estimate_tokens(full_text)
        ctx_max = int(provider.get("max_context_tokens") or 128000)
        return {
            "text": full_text,
            "blocked": False,
            "error": "",
            "reason": decision.reason,
            "route_path": "DIRECT_CLOUD",
            "model_used": used_model,
            "node_name": "",
            "provider_name": str(provider.get("name") or ""),
            "duration_ms": int(elapsed * 1000),
            "tokens_per_sec": round(comp_tokens / elapsed, 2) if comp_tokens > 0 else 0.0,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": comp_tokens,
            "context_used": prompt_tokens + comp_tokens,
            "context_max": ctx_max,
        }

    # LOCAL_LAN execution (reuses ONE model slot sequentially -> zero VRAM thrashing)
    requested_model = _get_local_model_ref(model_slug)
    node = await scheduler.acquire_node_with_queue(
        requested_model=requested_model,
        preferred_node_id=preferred_node_id,
        timeout_seconds=45.0,
    )
    if node is None:
        return {
            "text": "",
            "blocked": False,
            "error": "No local model runner or LAN worker is online. Load a model in Local Models or switch to Cloud.",
            "reason": "no_local_worker_online",
            "route_path": "LOCAL_LAN",
            "model_used": requested_model,
            "node_name": "",
            "provider_name": "",
            "duration_ms": int((time.perf_counter() - t0) * 1000),
            "tokens_per_sec": 0.0,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": 0,
            "context_used": prompt_tokens,
            "context_max": 0,
        }

    used_node_id = node["id"]
    used_node_name = str(node.get("display_name") or used_node_id)
    used_model = requested_model or str(node.get("loaded_model") or "local-gguf")
    ctx_max = int(node.get("recommended_ctx") or 8192)
    chunks = []
    released = False
    try:
        async for chunk in stream_worker_completion(
            node,
            messages,
            model_filename=requested_model,
            temperature=temperature,
        ):
            chunks.append(chunk)
            if on_delta is not None:
                await on_delta(chunk)
        elapsed = max(0.01, time.perf_counter() - t0)
        full_text = "".join(chunks)
        comp_tokens = estimate_tokens(full_text)
        tps = round(comp_tokens / elapsed, 2) if comp_tokens > 0 else 0.0
        if used_node_id == SELF_NODE_ID:
            hw_m = local_runtime.last_request_metrics or {}
            hw_tps = float(hw_m.get("tps") or 0.0)
            hw_comp = int(hw_m.get("completion_tokens") or 0)
            if hw_tps > 0:
                tps = round(hw_tps, 2)
            if hw_comp > 0:
                comp_tokens = hw_comp
        scheduler.release_node(
            used_node_id,
            latency_ms=int(elapsed * 1000),
            tokens_per_sec=tps if tps > 0 else None,
            loaded_model=used_model,
        )
        released = True
        return {
            "text": full_text,
            "blocked": False,
            "error": "",
            "reason": decision.reason,
            "route_path": "LOCAL_LAN",
            "model_used": used_model,
            "node_name": used_node_name,
            "provider_name": "",
            "duration_ms": int(elapsed * 1000),
            "tokens_per_sec": tps,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": comp_tokens,
            "context_used": prompt_tokens + comp_tokens,
            "context_max": ctx_max,
        }
    except Exception as exc:
        return {
            "text": "".join(chunks),
            "blocked": False,
            "error": f"Local inference error: {str(exc)[:260]}",
            "reason": "local_error",
            "route_path": "LOCAL_LAN",
            "model_used": used_model,
            "node_name": used_node_name,
            "provider_name": "",
            "duration_ms": int((time.perf_counter() - t0) * 1000),
            "tokens_per_sec": 0.0,
            "prompt_tokens": prompt_tokens,
            "completion_tokens": estimate_tokens("".join(chunks)),
            "context_used": prompt_tokens,
            "context_max": ctx_max,
        }
    finally:
        if not released:
            scheduler.release_node(used_node_id)
