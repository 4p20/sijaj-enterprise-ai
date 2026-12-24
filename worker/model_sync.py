from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path

import httpx

from worker.config import MODELS_DIR, WorkerConfig


def compute_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            buf = fh.read(4 * 1024 * 1024)
            if not buf:
                break
            h.update(buf)
    return h.hexdigest()


async def pull_model_from_gateway(
    cfg: WorkerConfig,
    filename: str,
    expected_sha256: str = "",
) -> Path:
    """
    Resumable HTTP Range pull of a GGUF model from the Gateway's LAN cache
    with optional SHA-256 verification.
    """
    safe_name = Path(filename).name
    dest = MODELS_DIR / safe_name
    if dest.exists() and dest.stat().st_size > 0:
        if not expected_sha256 or compute_sha256(dest).lower() == expected_sha256.lower():
            return dest

    part = MODELS_DIR / f"{safe_name}.part"
    existing = part.stat().st_size if part.exists() else 0

    headers = {
        "X-Node-Id": cfg.node_id,
        "X-Node-Token": cfg.node_token,
    }
    mode = "wb"
    if existing > 0:
        headers["Range"] = f"bytes={existing}-"
        mode = "ab"

    url = f"{cfg.gateway_url.rstrip('/')}/api/v1/cache/models/{safe_name}"
    async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=15.0)) as client:
        async with client.stream("GET", url, headers=headers) as resp:
            if resp.status_code == 416:
                existing = 0
                mode = "wb"
            elif resp.status_code >= 400:
                body = await resp.aread()
                raise RuntimeError(
                    f"Failed pulling model '{safe_name}' from Gateway ({resp.status_code}): {body.decode('utf-8', 'replace')[:200]}"
                )
            if resp.status_code != 206:
                mode = "wb"

            with part.open(mode) as fh:
                async for chunk in resp.aiter_bytes(chunk_size=1024 * 1024):
                    if chunk:
                        fh.write(chunk)

    if expected_sha256:
        digest = await asyncio.to_thread(compute_sha256, part)
        if digest.lower() != expected_sha256.strip().lower():
            part.unlink(missing_ok=True)
            raise RuntimeError(f"SHA-256 verification failed for {safe_name}")

    part.replace(dest)
    return dest
