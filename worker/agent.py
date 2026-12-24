from __future__ import annotations

import argparse
import asyncio
import hmac
import os
import sys
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator
from urllib.parse import urlparse

import httpx
import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.responses import StreamingResponse

from worker.config import MODELS_DIR, WorkerConfig, load_worker_config, save_worker_config
from worker.hardware import GpuInfo, collect_hardware_snapshot, detect_gpu
from worker.llama_manager import LlamaServerManager
from worker.model_sync import pull_model_from_gateway
from worker.tray import start_tray_icon

_CFG: WorkerConfig = load_worker_config()
_GPU_CACHE: GpuInfo = detect_gpu()
_LLAMA = LlamaServerManager(
    port=_CFG.llama_port,
    auto_unload_minutes=_CFG.auto_unload_minutes,
    ram_reserve_mb=_CFG.ram_reserve_mb,
)
_LAST_TPS: float = 0.0
_GATEWAY_CONNECTED: bool = False


def verify_worker_auth(
    x_node_token: str | None = Header(default=None, alias="X-Node-Token"),
) -> None:
    """Reject any request missing the valid node token using constant-time comparison."""
    expected = _CFG.node_token
    if not expected or not x_node_token or not hmac.compare_digest(x_node_token, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-Node-Token.",
        )


async def _heartbeat_loop() -> None:
    global _GATEWAY_CONNECTED
    while True:
        if _CFG.is_paired():
            gw_host = urlparse(_CFG.gateway_url).hostname
            snap = collect_hardware_snapshot(
                gateway_host=gw_host,
                cached_gpu=_GPU_CACHE,
                ram_reserve_mb=_CFG.ram_reserve_mb,
            )
            if _LLAMA.active_jobs > 0:
                st = "inferring"
            elif not _LLAMA.is_running():
                st = "idle_ready" if int(snap["idle_seconds"]) >= _CFG.idle_threshold_seconds else "busy_user"
            elif int(snap["idle_seconds"]) >= _CFG.idle_threshold_seconds:
                st = "idle_ready"
            else:
                st = "busy_user"

            payload = {
                "lan_ip": snap["lan_ip"],
                "worker_port": _CFG.worker_port,
                "gpu_name": snap["gpu_name"],
                "gpu_vendor": snap["gpu_vendor"],
                "backend": snap["backend"],
                "vram_total_mb": snap["vram_total_mb"],
                "vram_free_mb": snap["vram_free_mb"],
                "ram_total_mb": snap["ram_total_mb"],
                "ram_free_mb": snap["ram_free_mb"],
                "cpu_percent": snap["cpu_percent"],
                "disk_free_gb": snap["disk_free_gb"],
                "idle_seconds": snap["idle_seconds"],
                "status": st,
                "active_jobs": _LLAMA.active_jobs,
                "loaded_model": _LLAMA.loaded_model if _LLAMA.is_running() else "",
                "recommended_ngl": snap["recommended_ngl"],
                "recommended_ctx": snap["recommended_ctx"],
                "tokens_per_sec_avg": _LAST_TPS,
            }
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    resp = await client.post(
                        f"{_CFG.gateway_url.rstrip('/')}/api/v1/nodes/heartbeat",
                        headers={"X-Node-Id": _CFG.node_id, "X-Node-Token": _CFG.node_token},
                        json=payload,
                    )
                    if resp.status_code == 200:
                        _GATEWAY_CONNECTED = True
                        data = resp.json()
                        _CFG.auto_unload_minutes = int(data.get("auto_unload_minutes", _CFG.auto_unload_minutes))
                        _CFG.idle_threshold_seconds = int(data.get("idle_threshold_seconds", _CFG.idle_threshold_seconds))
                        _CFG.ram_reserve_mb = int(data.get("ram_reserve_mb", _CFG.ram_reserve_mb))
                        _LLAMA.auto_unload_minutes = _CFG.auto_unload_minutes
                        _LLAMA.ram_reserve_mb = _CFG.ram_reserve_mb
                        def_model = data.get("default_model")
                        if def_model and def_model.get("filename"):
                            _CFG.default_model = def_model["filename"]
                    else:
                        _GATEWAY_CONNECTED = False
            except Exception:
                _GATEWAY_CONNECTED = False
        await asyncio.sleep(3.0)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _LLAMA.start_watchdog()
    hb = asyncio.create_task(_heartbeat_loop())
    try:
        yield
    finally:
        hb.cancel()
        _LLAMA.stop_watchdog()
        _LLAMA.unload()


app = FastAPI(title="SIYAJ LAN Worker Agent", docs_url=None, redoc_url=None, lifespan=lifespan)


@app.get("/worker/status", dependencies=[Depends(verify_worker_auth)])
@app.post("/worker/status", dependencies=[Depends(verify_worker_auth)])
def worker_status() -> dict[str, Any]:
    gw_host = urlparse(_CFG.gateway_url).hostname
    snap = collect_hardware_snapshot(
        gateway_host=gw_host,
        cached_gpu=_GPU_CACHE,
        ram_reserve_mb=_CFG.ram_reserve_mb,
    )
    snap.update(
        {
            "node_id": _CFG.node_id,
            "llama_running": _LLAMA.is_running(),
            "loaded_model": _LLAMA.loaded_model,
            "active_jobs": _LLAMA.active_jobs,
            "gateway_connected": _GATEWAY_CONNECTED,
            "local_models": [p.name for p in MODELS_DIR.glob("*.gguf")],
        }
    )
    return snap


@app.post("/worker/model/pull", dependencies=[Depends(verify_worker_auth)])
async def worker_pull_model(body: dict[str, Any]) -> dict[str, Any]:
    filename = str(body.get("filename") or _CFG.default_model).strip()
    sha256 = str(body.get("sha256") or "").strip()
    if not filename:
        raise HTTPException(status_code=400, detail="Model filename required.")
    dest = await pull_model_from_gateway(_CFG, filename, expected_sha256=sha256)
    return {"status": "synced", "filename": dest.name, "size_bytes": dest.stat().st_size}


@app.post("/worker/model/load", dependencies=[Depends(verify_worker_auth)])
async def worker_load_model(body: dict[str, Any]) -> dict[str, Any]:
    filename = str(body.get("filename") or _CFG.default_model).strip()
    if not filename:
        raise HTTPException(status_code=400, detail="Model filename required.")
    if not (MODELS_DIR / filename).exists():
        await pull_model_from_gateway(_CFG, filename)
    snap = collect_hardware_snapshot(cached_gpu=_GPU_CACHE, ram_reserve_mb=_CFG.ram_reserve_mb)
    loaded = await _LLAMA.ensure_loaded(
        filename,
        backend=snap["backend"],
        vram_total_mb=int(snap["vram_total_mb"]),
        vram_free_mb=int(snap["vram_free_mb"]),
        ram_free_mb=int(snap["ram_free_mb"]),
    )
    return {"status": "loaded", "loaded_model": loaded}


@app.post("/worker/model/unload", dependencies=[Depends(verify_worker_auth)])
def worker_unload_model() -> dict[str, Any]:
    stopped = _LLAMA.unload()
    return {"status": "unloaded", "was_running": stopped}


@app.post("/worker/chat/completions", dependencies=[Depends(verify_worker_auth)])
async def worker_chat_completions(request: Request) -> StreamingResponse:
    global _LAST_TPS
    body = await request.json()
    requested_model = str(body.get("model") or _CFG.default_model or "").strip()

    if not requested_model:
        local_ggufs = sorted(MODELS_DIR.glob("*.gguf"))
        if local_ggufs:
            requested_model = local_ggufs[0].name
    if not requested_model:
        raise HTTPException(status_code=404, detail="No GGUF model available on worker.")

    if not (MODELS_DIR / requested_model).exists():
        await pull_model_from_gateway(_CFG, requested_model)

    snap = collect_hardware_snapshot(cached_gpu=_GPU_CACHE, ram_reserve_mb=_CFG.ram_reserve_mb)
    await _LLAMA.ensure_loaded(
        requested_model,
        backend=snap["backend"],
        vram_total_mb=int(snap["vram_total_mb"]),
        vram_free_mb=int(snap["vram_free_mb"]),
        ram_free_mb=int(snap["ram_free_mb"]),
    )

    payload = {
        "model": requested_model,
        "messages": body.get("messages") or [],
        "temperature": float(body.get("temperature", 0.2)),
        "repeat_penalty": float(body.get("repeat_penalty", 1.12)),
        "repeat_last_n": int(body.get("repeat_last_n", 128)),
        "max_tokens": int(body.get("max_tokens", 3072)),
        "chat_template_kwargs": body.get("chat_template_kwargs") or {"enable_thinking": False},
        "stream": True,
    }

    async def proxy_sse() -> AsyncIterator[bytes]:
        global _LAST_TPS
        _LLAMA.active_jobs += 1
        _LLAMA.last_used_at = time.time()
        started = time.perf_counter()
        chunks_emitted = 0
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=10.0)) as client:
                async with client.stream("POST", f"{_LLAMA.base_url}/v1/chat/completions", json=payload) as resp:
                    if resp.status_code >= 400:
                        err = await resp.aread()
                        raise RuntimeError(f"llama-server error ({resp.status_code}): {err.decode('utf-8', 'replace')[:200]}")
                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        chunks_emitted += 1
                        yield (line + "\n\n").encode("utf-8")
        finally:
            elapsed = max(0.05, time.perf_counter() - started)
            if chunks_emitted > 0:
                _LAST_TPS = round(chunks_emitted / elapsed, 2)
            _LLAMA.active_jobs = max(0, _LLAMA.active_jobs - 1)
            _LLAMA.last_used_at = time.time()

    return StreamingResponse(
        proxy_sse(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive"},
    )


def pair_with_gateway(gateway_url: str, pair_code: str, display_name: str = "", worker_port: int = 7701) -> WorkerConfig:
    gw = gateway_url.rstrip("/")
    gw_host = urlparse(gw).hostname
    snap = collect_hardware_snapshot(gateway_host=gw_host)
    payload = {
        "code": pair_code.strip(),
        "hostname": snap["hostname"],
        "display_name": display_name.strip() or snap["hostname"],
        "lan_ip": snap["lan_ip"],
        "worker_port": worker_port,
        "gpu_name": snap["gpu_name"],
        "gpu_vendor": snap["gpu_vendor"],
        "backend": snap["backend"],
        "vram_total_mb": snap["vram_total_mb"],
        "vram_free_mb": snap["vram_free_mb"],
        "ram_total_mb": snap["ram_total_mb"],
        "ram_free_mb": snap["ram_free_mb"],
        "cpu_percent": snap["cpu_percent"],
        "disk_free_gb": snap["disk_free_gb"],
        "recommended_ngl": snap["recommended_ngl"],
        "recommended_ctx": snap["recommended_ctx"],
    }
    resp = httpx.post(f"{gw}/api/v1/nodes/pair", json=payload, timeout=15.0)
    if resp.status_code >= 400:
        raise RuntimeError(f"Pairing failed ({resp.status_code}): {resp.text}")
    data = resp.json()
    cfg = WorkerConfig(
        node_id=data["node_id"],
        node_token=data["node_token"],
        gateway_url=gw,
        display_name=payload["display_name"],
        worker_port=worker_port,
        auto_unload_minutes=int(data.get("auto_unload_minutes", 5)),
        idle_threshold_seconds=int(data.get("idle_threshold_seconds", 60)),
        default_model=data.get("default_model") or "",
    )
    save_worker_config(cfg)
    return cfg


def main() -> None:
    global _CFG
    parser = argparse.ArgumentParser(description="SIYAJ LAN Worker Agent")
    parser.add_argument("--pair", action="store_true", help="Pair this laptop with SIYAJ Gateway")
    parser.add_argument("--gateway", type=str, default="", help="Gateway URL e.g. http://192.168.1.10:7700")
    parser.add_argument("--code", type=str, default="", help="6-digit pairing code")
    parser.add_argument("--name", type=str, default="", help="Optional friendly display name")
    parser.add_argument("--port", type=int, default=7701, help="Worker proxy port (default 7701)")
    parser.add_argument("--no-tray", action="store_true", help="Disable Windows system tray icon")
    args = parser.parse_args()

    if args.pair:
        if not args.gateway or not args.code:
            print("Error: --gateway and --code are required with --pair", file=sys.stderr)
            sys.exit(1)
        _CFG = pair_with_gateway(args.gateway, args.code, display_name=args.name, worker_port=args.port)
        print(f"Paired successfully! Node ID: {_CFG.node_id} -> {_CFG.gateway_url}")
        return

    _CFG = load_worker_config()
    if not _CFG.is_paired():
        print("Worker is not paired yet. Run with --pair --gateway <URL> --code <6-DIGIT>", file=sys.stderr)
        sys.exit(1)

    if not args.no_tray:
        start_tray_icon(
            get_status_text=lambda: (
                f"SIYAJ Worker: {'Connected' if _GATEWAY_CONNECTED else 'Reconnecting'} "
                f"| {'Loaded: ' + _LLAMA.loaded_model if _LLAMA.is_running() else 'Standby'}"
            ),
            on_unload=lambda: _LLAMA.unload(),
            on_quit=lambda: os._exit(0),
        )

    uvicorn.run(app, host="0.0.0.0", port=_CFG.worker_port, log_level="info")


if __name__ == "__main__":
    main()
