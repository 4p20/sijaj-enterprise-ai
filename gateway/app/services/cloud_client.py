from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, AsyncIterator, Awaitable, Callable

import httpx

StatusCallback = Callable[[str, str], Awaitable[None]]

_RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}
_RETRY_DELAYS = (1.5, 3.0)
_GEMINI_FALLBACK_MODEL = "gemini-3.5-flash-lite"


def _is_gemini_host(base_url: str) -> bool:
    return "generativelanguage.googleapis.com" in (base_url or "").lower()


def _is_gemini_3_or_4(model_name: str) -> bool:
    low = (model_name or "").lower()
    return bool(re.search(r"gemini-(?:3|4)", low))


def _is_interactions_url(base_url: str) -> bool:
    return (base_url or "").rstrip("/").lower().endswith("/interactions")


def _extract_content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("text"):
                parts.append(str(item["text"]))
        return "".join(parts)
    return ""


def validate_provider_url(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("Base URL is required.")
    if re.search(r"[\s\r\n]", cleaned) or cleaned.lower().startswith("curl"):
        raise ValueError(
            "Invalid Base URL: paste ONLY the https:// endpoint URL (not a curl command or whitespace)."
        )
    if not (cleaned.startswith("http://") or cleaned.startswith("https://")):
        raise ValueError("Base URL must start with https:// or http://.")
    return cleaned


class _RetryableCloudError(RuntimeError):
    def __init__(self, status_code: int | None, message: str) -> None:
        self.status_code = status_code
        super().__init__(message)


async def stream_cloud_completion(
    provider: dict[str, Any],
    api_key: str,
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.2,
    timeout_seconds: float = 90.0,
    on_status: StatusCallback | None = None,
    model_override_out: dict[str, str] | None = None,
) -> AsyncIterator[str]:
    """
    Stream text chunks from OpenAI-compatible, Anthropic, Gemini native, or Gemini Interactions API.
    Includes pre-first-token retry on transient 429/500/502/503/504/timeout errors and clean
    503/timeout fallback to gemini-3.5-flash-lite on Google Gemini endpoints.
    """
    ptype = provider["provider_type"]
    base_url = provider["base_url"].rstrip("/")
    model_name = provider["model_name"]

    async def _run_model(target_model: str, target_timeout: float) -> AsyncIterator[str]:
        if _is_interactions_url(base_url):
            async for chunk in _stream_gemini_interactions(
                base_url, api_key, target_model, messages, temperature, target_timeout, on_status
            ):
                yield chunk
        elif ptype == "openai_compatible":
            async for chunk in _stream_openai(
                base_url, api_key, target_model, messages, temperature, target_timeout, on_status
            ):
                yield chunk
        elif ptype == "anthropic":
            async for chunk in _stream_anthropic(
                base_url, api_key, target_model, messages, temperature, target_timeout
            ):
                yield chunk
        elif ptype == "gemini":
            async for chunk in _stream_gemini(
                base_url, api_key, target_model, messages, temperature, target_timeout, on_status
            ):
                yield chunk
        else:
            raise ValueError(f"Unsupported provider_type: {ptype}")

    # Retry transient errors ONLY before the first chunk has been emitted
    max_attempts = 3
    last_exc: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        emitted_any = False
        try:
            async for chunk in _run_model(model_name, timeout_seconds):
                emitted_any = True
                yield chunk
            return
        except (_RetryableCloudError, httpx.ReadTimeout, httpx.ConnectTimeout) as exc:
            if emitted_any:
                raise
            last_exc = exc
            if attempt < max_attempts:
                delay = _RETRY_DELAYS[min(attempt - 1, len(_RETRY_DELAYS) - 1)]
                code_lbl = (
                    f"HTTP {exc.status_code}"
                    if isinstance(exc, _RetryableCloudError) and exc.status_code
                    else "timeout"
                )
                if on_status is not None:
                    await on_status(
                        "cloud_retrying",
                        f"Cloud provider busy ({code_lbl}), retrying ({attempt}/{max_attempts})...",
                    )
                await asyncio.sleep(delay)
                continue
        except RuntimeError:
            raise

    # Gemini overload/timeout fallback to gemini-3.5-flash-lite using the SAME API key & host
    should_gemini_fallback = (
        _is_gemini_host(base_url)
        and model_name.strip().lower().removeprefix("models/") != _GEMINI_FALLBACK_MODEL
        and (
            isinstance(last_exc, (httpx.ReadTimeout, httpx.ConnectTimeout))
            or (isinstance(last_exc, _RetryableCloudError) and last_exc.status_code in (503, 504))
        )
    )
    if should_gemini_fallback:
        if on_status is not None:
            await on_status(
                "cloud_fallback",
                f"{model_name} overloaded (503) — switched to {_GEMINI_FALLBACK_MODEL}",
            )
        if model_override_out is not None:
            model_override_out["model"] = f"{_GEMINI_FALLBACK_MODEL} (503 fallback)"
        async for chunk in _run_model(_GEMINI_FALLBACK_MODEL, 60.0):
            yield chunk
        return

    if last_exc is not None:
        raise last_exc


async def _stream_openai(
    base_url: str,
    api_key: str,
    model_name: str,
    messages: list[dict[str, str]],
    temperature: float,
    timeout_seconds: float,
    on_status: StatusCallback | None = None,
) -> AsyncIterator[str]:
    url = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": model_name,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": 8192,
        "stream": True,
    }
    if _is_gemini_host(base_url) and _is_gemini_3_or_4(model_name):
        payload["reasoning_effort"] = "low"

    emitted = 0
    reasoning_buf: list[str] = []
    notified_thinking = False
    finish_reason = ""
    timeout = httpx.Timeout(timeout_seconds, connect=15.0, read=min(timeout_seconds, 45.0))

    async with httpx.AsyncClient(timeout=timeout) as client:
        async with client.stream("POST", url, headers=headers, json=payload) as resp:
            if resp.status_code >= 400:
                body = await resp.aread()
                msg = f"Cloud provider error ({resp.status_code}): {body.decode('utf-8', 'replace')[:300]}"
                if resp.status_code in _RETRYABLE_STATUS_CODES:
                    raise _RetryableCloudError(resp.status_code, msg)
                raise RuntimeError(msg)
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    data = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                if data.get("error"):
                    err_obj = data["error"]
                    err_msg = err_obj.get("message") if isinstance(err_obj, dict) else str(err_obj)
                    raise RuntimeError(f"Cloud stream error: {str(err_msg)[:280]}")
                choices = data.get("choices") or []
                if choices:
                    ch = choices[0]
                    if ch.get("finish_reason"):
                        finish_reason = str(ch["finish_reason"])
                    delta = ch.get("delta") or {}
                    content_text = _extract_content_text(delta.get("content"))
                    if content_text:
                        emitted += 1
                        yield content_text
                    else:
                        r_txt = delta.get("reasoning_content") or delta.get("reasoning")
                        if isinstance(r_txt, str) and r_txt:
                            reasoning_buf.append(r_txt)
                            if not notified_thinking and on_status is not None:
                                notified_thinking = True
                                await on_status("thinking", "Cloud model is reasoning...")

    if emitted == 0:
        if reasoning_buf:
            fallback = "".join(reasoning_buf).strip()
            if fallback:
                yield fallback
                return
        raise RuntimeError(
            f"Cloud model '{model_name}' returned an empty response (finish_reason={finish_reason or 'none'})."
        )


async def _stream_anthropic(
    base_url: str,
    api_key: str,
    model_name: str,
    messages: list[dict[str, str]],
    temperature: float,
    timeout_seconds: float,
) -> AsyncIterator[str]:
    url = base_url if base_url.endswith("/messages") else f"{base_url}/v1/messages"
    system_parts = [m["content"] for m in messages if m["role"] == "system"]
    chat_msgs = [{"role": m["role"], "content": m["content"]} for m in messages if m["role"] != "system"]
    headers = {
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
        "Content-Type": "application/json",
    }
    payload: dict[str, Any] = {
        "model": model_name,
        "max_tokens": 8192,
        "temperature": temperature,
        "messages": chat_msgs,
        "stream": True,
    }
    if system_parts:
        payload["system"] = "\n\n".join(system_parts)

    emitted = 0
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds, connect=15.0)) as client:
        async with client.stream("POST", url, headers=headers, json=payload) as resp:
            if resp.status_code >= 400:
                body = await resp.aread()
                msg = f"Anthropic error ({resp.status_code}): {body.decode('utf-8', 'replace')[:300]}"
                if resp.status_code in _RETRYABLE_STATUS_CODES:
                    raise _RetryableCloudError(resp.status_code, msg)
                raise RuntimeError(msg)
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                try:
                    data = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                if data.get("type") == "content_block_delta":
                    delta = data.get("delta") or {}
                    text = delta.get("text")
                    if text:
                        emitted += 1
                        yield text

    if emitted == 0:
        raise RuntimeError(f"Anthropic model '{model_name}' returned an empty response.")


async def _stream_gemini(
    base_url: str,
    api_key: str,
    model_name: str,
    messages: list[dict[str, str]],
    temperature: float,
    timeout_seconds: float,
    on_status: StatusCallback | None = None,
) -> AsyncIterator[str]:
    clean_base = base_url.rstrip("/") or "https://generativelanguage.googleapis.com/v1beta"
    if clean_base.lower().endswith("/openai"):
        clean_base = clean_base[: -len("/openai")]
    model_path = model_name if model_name.startswith("models/") else f"models/{model_name}"
    url = f"{clean_base}/{model_path}:streamGenerateContent?alt=sse"
    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
    }

    system_parts = [m["content"] for m in messages if m["role"] == "system"]
    contents = []
    for m in messages:
        if m["role"] == "system":
            continue
        role = "model" if m["role"] == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": m["content"]}]})

    payload: dict[str, Any] = {
        "contents": contents,
        "generationConfig": {"temperature": temperature, "maxOutputTokens": 8192},
    }
    if system_parts:
        payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}

    emitted = 0
    notified_thinking = False
    finish_reason = ""
    timeout = httpx.Timeout(timeout_seconds, connect=15.0, read=min(timeout_seconds, 45.0))

    async with httpx.AsyncClient(timeout=timeout) as client:
        async with client.stream("POST", url, headers=headers, json=payload) as resp:
            if resp.status_code >= 400:
                body = await resp.aread()
                msg = f"Gemini error ({resp.status_code}): {body.decode('utf-8', 'replace')[:300]}"
                if resp.status_code in _RETRYABLE_STATUS_CODES:
                    raise _RetryableCloudError(resp.status_code, msg)
                raise RuntimeError(msg)
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                try:
                    data = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                for cand in data.get("candidates") or []:
                    if cand.get("finishReason"):
                        finish_reason = str(cand["finishReason"])
                    parts = (cand.get("content") or {}).get("parts") or []
                    for p in parts:
                        if p.get("thought") is True:
                            if not notified_thinking and on_status is not None:
                                notified_thinking = True
                                await on_status("thinking", "Cloud model is reasoning...")
                            continue
                        txt = p.get("text")
                        if txt:
                            emitted += 1
                            yield txt

    if emitted == 0:
        raise RuntimeError(
            f"Gemini model '{model_name}' returned an empty response (finish_reason={finish_reason or 'none'})."
        )


async def _stream_gemini_interactions(
    base_url: str,
    api_key: str,
    model_name: str,
    messages: list[dict[str, str]],
    temperature: float,
    timeout_seconds: float,
    on_status: StatusCallback | None = None,
) -> AsyncIterator[str]:
    """Stream text from Google Gemini Interactions API (/v1beta/interactions)."""
    url = base_url.rstrip("/")
    headers = {
        "x-goog-api-key": api_key,
        "Content-Type": "application/json",
    }
    system_parts = [m["content"] for m in messages if m["role"] == "system"]
    conv_turns: list[str] = []
    for m in messages:
        if m["role"] == "system":
            continue
        role_lbl = "Assistant" if m["role"] == "assistant" else "User"
        conv_turns.append(f"{role_lbl}: {m['content']}")
    input_text = conv_turns[-1].split(": ", 1)[1] if len(conv_turns) == 1 else "\n\n".join(conv_turns)

    payload: dict[str, Any] = {
        "model": model_name.removeprefix("models/"),
        "input": input_text,
        "stream": True,
        "generation_config": {"temperature": temperature, "thinking_summaries": "auto"},
    }
    if system_parts:
        payload["system_instruction"] = "\n\n".join(system_parts)

    emitted = 0
    notified_thinking = False
    timeout = httpx.Timeout(timeout_seconds, connect=15.0, read=min(timeout_seconds, 45.0))
    async with httpx.AsyncClient(timeout=timeout) as client:
        async with client.stream("POST", url, headers=headers, json=payload) as resp:
            if resp.status_code >= 400:
                body = await resp.aread()
                msg = f"Gemini Interactions error ({resp.status_code}): {body.decode('utf-8', 'replace')[:300]}"
                if resp.status_code in _RETRYABLE_STATUS_CODES:
                    raise _RetryableCloudError(resp.status_code, msg)
                raise RuntimeError(msg)
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if not data_str or data_str == "[DONE]":
                    continue
                try:
                    data = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                if data.get("event_type") == "step.delta":
                    delta = data.get("delta") or {}
                    dtype = delta.get("type")
                    content = delta.get("content") or {}
                    if dtype == "thought_summary":
                        if not notified_thinking and on_status is not None:
                            notified_thinking = True
                            await on_status("thinking", "Cloud model is reasoning...")
                    elif dtype == "text" or content.get("type") == "text":
                        txt = content.get("text") if isinstance(content, dict) else delta.get("text")
                        if txt:
                            emitted += 1
                            yield str(txt)

    if emitted == 0:
        raise RuntimeError(f"Gemini Interactions model '{model_name}' returned an empty response.")


async def test_provider_connection(provider: dict[str, Any], api_key: str) -> tuple[bool, int, str]:
    """Run a lightweight real connectivity test against the configured cloud provider."""
    start = time.perf_counter()
    ptype = provider["provider_type"]
    model_name = provider["model_name"]
    try:
        base_url = validate_provider_url(provider["base_url"]).rstrip("/")
    except ValueError as exc:
        return False, 0, str(exc)

    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=10.0)) as client:
            if _is_interactions_url(base_url):
                resp = await client.post(
                    base_url,
                    headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                    json={"model": model_name.removeprefix("models/"), "input": "ping"},
                )
            elif ptype == "openai_compatible":
                url = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
                req_json: dict[str, Any] = {
                    "model": model_name,
                    "messages": [{"role": "user", "content": "ping"}],
                    "max_tokens": 8,
                }
                if _is_gemini_host(base_url) and _is_gemini_3_or_4(model_name):
                    req_json["reasoning_effort"] = "low"
                resp = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json=req_json,
                )
            elif ptype == "anthropic":
                url = base_url if base_url.endswith("/messages") else f"{base_url}/v1/messages"
                resp = await client.post(
                    url,
                    headers={
                        "x-api-key": api_key,
                        "anthropic-version": "2023-06-01",
                        "Content-Type": "application/json",
                    },
                    json={
                        "model": model_name,
                        "max_tokens": 4,
                        "messages": [{"role": "user", "content": "ping"}],
                    },
                )
            elif ptype == "gemini":
                clean_base = base_url or "https://generativelanguage.googleapis.com/v1beta"
                if clean_base.lower().endswith("/openai"):
                    clean_base = clean_base[: -len("/openai")]
                model_path = model_name if model_name.startswith("models/") else f"models/{model_name}"
                url = f"{clean_base}/{model_path}:generateContent"
                resp = await client.post(
                    url,
                    headers={"x-goog-api-key": api_key, "Content-Type": "application/json"},
                    json={
                        "contents": [{"role": "user", "parts": [{"text": "ping"}]}],
                        "generationConfig": {"maxOutputTokens": 8},
                    },
                )
            else:
                return False, 0, f"Unsupported provider type: {ptype}"

        latency_ms = int((time.perf_counter() - start) * 1000)
        if 200 <= resp.status_code < 300:
            return True, latency_ms, "Connected"
        return False, latency_ms, f"HTTP {resp.status_code}: {resp.text[:200]}"
    except Exception as exc:
        latency_ms = int((time.perf_counter() - start) * 1000)
        return False, latency_ms, str(exc)[:200]
