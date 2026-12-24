from __future__ import annotations

import json
import time
from typing import Any, AsyncIterator

import httpx


async def stream_cloud_completion(
    provider: dict[str, Any],
    api_key: str,
    messages: list[dict[str, str]],
    *,
    temperature: float = 0.2,
    timeout_seconds: float = 120.0,
) -> AsyncIterator[str]:
    """Stream text chunks from OpenAI-compatible, Anthropic, or Gemini providers."""
    ptype = provider["provider_type"]
    base_url = provider["base_url"].rstrip("/")
    model_name = provider["model_name"]

    if ptype == "openai_compatible":
        async for chunk in _stream_openai(base_url, api_key, model_name, messages, temperature, timeout_seconds):
            yield chunk
    elif ptype == "anthropic":
        async for chunk in _stream_anthropic(base_url, api_key, model_name, messages, temperature, timeout_seconds):
            yield chunk
    elif ptype == "gemini":
        async for chunk in _stream_gemini(base_url, api_key, model_name, messages, temperature, timeout_seconds):
            yield chunk
    else:
        raise ValueError(f"Unsupported provider_type: {ptype}")


async def _stream_openai(
    base_url: str,
    api_key: str,
    model_name: str,
    messages: list[dict[str, str]],
    temperature: float,
    timeout_seconds: float,
) -> AsyncIterator[str]:
    url = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model_name,
        "messages": messages,
        "temperature": temperature,
        "stream": True,
    }
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds, connect=15.0)) as client:
        async with client.stream("POST", url, headers=headers, json=payload) as resp:
            if resp.status_code >= 400:
                body = await resp.aread()
                raise RuntimeError(f"Cloud provider error ({resp.status_code}): {body.decode('utf-8', 'replace')[:300]}")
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
                choices = data.get("choices") or []
                if choices:
                    delta = choices[0].get("delta") or {}
                    content = delta.get("content")
                    if content:
                        yield content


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
        "max_tokens": 4096,
        "temperature": temperature,
        "messages": chat_msgs,
        "stream": True,
    }
    if system_parts:
        payload["system"] = "\n\n".join(system_parts)

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds, connect=15.0)) as client:
        async with client.stream("POST", url, headers=headers, json=payload) as resp:
            if resp.status_code >= 400:
                body = await resp.aread()
                raise RuntimeError(f"Anthropic error ({resp.status_code}): {body.decode('utf-8', 'replace')[:300]}")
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
                        yield text


async def _stream_gemini(
    base_url: str,
    api_key: str,
    model_name: str,
    messages: list[dict[str, str]],
    temperature: float,
    timeout_seconds: float,
) -> AsyncIterator[str]:
    clean_base = base_url.rstrip("/")
    if not clean_base:
        clean_base = "https://generativelanguage.googleapis.com/v1beta"
    model_path = model_name if model_name.startswith("models/") else f"models/{model_name}"
    url = f"{clean_base}/{model_path}:streamGenerateContent?alt=sse&key={api_key}"

    system_parts = [m["content"] for m in messages if m["role"] == "system"]
    contents = []
    for m in messages:
        if m["role"] == "system":
            continue
        role = "model" if m["role"] == "assistant" else "user"
        contents.append({"role": role, "parts": [{"text": m["content"]}]})

    payload: dict[str, Any] = {
        "contents": contents,
        "generationConfig": {"temperature": temperature},
    }
    if system_parts:
        payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(system_parts)}]}

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds, connect=15.0)) as client:
        async with client.stream("POST", url, json=payload) as resp:
            if resp.status_code >= 400:
                body = await resp.aread()
                raise RuntimeError(f"Gemini error ({resp.status_code}): {body.decode('utf-8', 'replace')[:300]}")
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                try:
                    data = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                for cand in data.get("candidates") or []:
                    parts = (cand.get("content") or {}).get("parts") or []
                    for p in parts:
                        txt = p.get("text")
                        if txt:
                            yield txt


async def test_provider_connection(provider: dict[str, Any], api_key: str) -> tuple[bool, int, str]:
    """Run a lightweight real connectivity test against the configured cloud provider."""
    start = time.perf_counter()
    ptype = provider["provider_type"]
    base_url = provider["base_url"].rstrip("/")
    model_name = provider["model_name"]
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20.0, connect=10.0)) as client:
            if ptype == "openai_compatible":
                url = base_url if base_url.endswith("/chat/completions") else f"{base_url}/chat/completions"
                resp = await client.post(
                    url,
                    headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                    json={
                        "model": model_name,
                        "messages": [{"role": "user", "content": "ping"}],
                        "max_tokens": 4,
                    },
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
                model_path = model_name if model_name.startswith("models/") else f"models/{model_name}"
                url = f"{clean_base}/{model_path}:generateContent?key={api_key}"
                resp = await client.post(
                    url,
                    json={
                        "contents": [{"role": "user", "parts": [{"text": "ping"}]}],
                        "generationConfig": {"maxOutputTokens": 4},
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
