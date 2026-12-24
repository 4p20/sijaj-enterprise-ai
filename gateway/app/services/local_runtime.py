from __future__ import annotations

import asyncio
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Any, AsyncIterator, Awaitable, Callable

import httpx
import psutil

from gateway.app import config
from gateway.app.db import db_session, load_all_policies, utc_now_iso
from gateway.app.security import hash_token

if str(config.REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(config.REPO_ROOT))

from worker.hardware import (  # noqa: E402
    GpuInfo,
    build_acceleration_plan,
    build_llama_cmd_variants,
    calculate_offload_plan,
    collect_hardware_snapshot,
    detect_gpu,
)

SELF_NODE_ID = "local-self"
OLLAMA_BASE_URL = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
if not OLLAMA_BASE_URL.startswith("http"):
    OLLAMA_BASE_URL = f"http://{OLLAMA_BASE_URL}"


class LocalRuntimeManager:
    """
    Built-in Ollama-like standalone local inference engine inside the SIYAJ Gateway.
    - Detects GPU (NVIDIA CUDA / AMD & Intel Vulkan via 64-bit Registry / CPU fallback)
    - Auto-downloads Windows llama-server.exe matched to GPU vendor from ggml-org/llama.cpp
    - Runs llama-server.exe strictly on 127.0.0.1:18080 with inactivity auto-unload
    - Supports importing existing .gguf files from disk and native Ollama bridge
    - Registers this PC automatically as node 'local-self' so chat works 100% locally immediately
    """

    def __init__(self, llama_port: int = 18080) -> None:
        self.llama_port = llama_port
        self.bin_dir = config.DATA_DIR / "bin"
        self.bin_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._load_lock = asyncio.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._log_fh: Any = None
        self.log_path: Path = config.DATA_DIR / "llama-server.log"
        self.loaded_model: str = ""
        self.loaded_model_path: str = ""
        self.last_used_at: float = 0.0
        self.active_jobs: int = 0
        self.last_tps: float = 0.0
        self._loaded_spec_enabled: bool | None = None
        self.active_acceleration: dict[str, Any] = {
            "enabled": False,
            "spec_type": "",
            "draft_model": "",
            "kv_cache": "f16",
            "backend": "",
            "last_spec_acceptance": 0.0,
        }
        self.last_request_metrics: dict[str, Any] = {}
        self._gpu_cache: GpuInfo | None = None
        self._bg_task: asyncio.Task[None] | None = None
        self._stop_flag = False
        self.binary_download_state: dict[str, Any] = {
            "status": "idle",
            "backend": "",
            "asset": "",
            "percent": 0.0,
            "error": "",
        }
        self.ollama_pull_state: dict[str, Any] = {
            "status": "idle",
            "model": "",
            "percent": 0.0,
            "detail": "",
            "error": "",
        }
        self._binary_dl_lock = asyncio.Lock()

    @property
    def is_enabled(self) -> bool:
        if os.environ.get("RENDER", "").lower() == "true":
            return False
        if os.environ.get("SIYAJ_DISABLE_LOCAL_SELF", "") == "1":
            return False
        return True

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.llama_port}"

    def _exe_name(self) -> str:
        return "llama-server.exe" if platform.system() == "Windows" else "llama-server"

    def get_llama_binary_path(self) -> Path | None:
        exe = self._exe_name()
        candidates = [
            self.bin_dir / exe,
            config.WORKER_DIR / "bin" / exe,
        ]
        for c in candidates:
            if c.exists() and c.is_file():
                return c
        found = shutil.which(exe)
        if found:
            return Path(found)
        return None

    def detect_hardware(self) -> dict[str, Any]:
        if self._gpu_cache is None:
            try:
                self._gpu_cache = detect_gpu()
            except Exception:
                self._gpu_cache = GpuInfo(
                    name="CPU (No Discrete GPU)",
                    vendor="cpu",
                    backend="cpu",
                    vram_total_mb=0,
                    vram_free_mb=0,
                )
        try:
            snap = collect_hardware_snapshot(cached_gpu=self._gpu_cache)
        except Exception:
            vm = psutil.virtual_memory()
            snap = {
                "hostname": socket.gethostname(),
                "lan_ip": config.get_lan_ip(),
                "gpu_name": self._gpu_cache.name,
                "gpu_vendor": self._gpu_cache.vendor,
                "backend": self._gpu_cache.backend,
                "vram_total_mb": self._gpu_cache.vram_total_mb,
                "vram_free_mb": self._gpu_cache.vram_free_mb,
                "ram_total_mb": int(vm.total // (1024 * 1024)),
                "ram_free_mb": int(vm.available // (1024 * 1024)),
                "cpu_percent": float(psutil.cpu_percent(interval=None)),
                "disk_free_gb": 0.0,
                "idle_seconds": 999,
                "recommended_ngl": 0,
                "recommended_ctx": 4096,
                "recommended_threads": 4,
            }
        return snap

    def is_llama_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    async def ensure_llama_binary_async(self) -> Path:
        existing = self.get_llama_binary_path()
        if existing is not None:
            self.binary_download_state = {
                "status": "ready",
                "backend": str(self.detect_hardware().get("backend", "cpu")),
                "asset": existing.name,
                "percent": 100.0,
                "error": "",
            }
            return existing

        async with self._binary_dl_lock:
            existing = self.get_llama_binary_path()
            if existing is not None:
                return existing

            if platform.system() != "Windows":
                msg = "Automatic llama-server binary download is currently configured for Windows x64."
                self.binary_download_state = {"status": "error", "backend": "cpu", "asset": "", "percent": 0.0, "error": msg}
                raise RuntimeError(msg)

            hw = await asyncio.to_thread(self.detect_hardware)
            backend = str(hw.get("backend") or "cpu")
            self.binary_download_state = {
                "status": "downloading",
                "backend": backend,
                "asset": "Selecting release...",
                "percent": 2.0,
                "error": "",
            }

            try:
                async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(120.0, connect=20.0)) as client:
                    # Query recent releases (per_page=8) because /releases/latest may have 0 assets mid-CI
                    rel_resp = await client.get(
                        "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=8",
                        headers={"User-Agent": "SIYAJ-Gateway"},
                    )
                    rel_resp.raise_for_status()
                    releases = rel_resp.json()

                    main_asset = None
                    cudart_asset = None
                    if backend == "vulkan":
                        main_pat = re.compile(r"^llama-.*-bin-win-vulkan-x64\.zip$", re.IGNORECASE)
                    elif backend == "cuda":
                        main_pat = re.compile(r"^llama-.*-bin-win-cuda-12\.\d+-x64\.zip$", re.IGNORECASE)
                    else:
                        main_pat = re.compile(r"^llama-.*-bin-win-cpu-x64\.zip$", re.IGNORECASE)

                    cpu_pat = re.compile(r"^llama-.*-bin-win-cpu-x64\.zip$", re.IGNORECASE)
                    cudart_pat = re.compile(r"^cudart-llama-bin-win-cuda-12\.\d+-x64\.zip$", re.IGNORECASE)

                    for rel in releases:
                        assets = rel.get("assets") or []
                        hit = next((a for a in assets if main_pat.match(a.get("name", ""))), None)
                        if hit:
                            main_asset = hit
                            if backend == "cuda":
                                cudart_asset = next((a for a in assets if cudart_pat.match(a.get("name", ""))), None)
                            break

                    if not main_asset:
                        backend = "cpu"
                        for rel in releases:
                            assets = rel.get("assets") or []
                            hit = next((a for a in assets if cpu_pat.match(a.get("name", ""))), None)
                            if hit:
                                main_asset = hit
                                break

                    if not main_asset:
                        raise RuntimeError("No matching Windows x64 llama.cpp binary release found on GitHub.")

                    assets_to_dl = [main_asset]
                    if cudart_asset:
                        assets_to_dl.append(cudart_asset)

                    self.bin_dir.mkdir(parents=True, exist_ok=True)
                    for idx, asset in enumerate(assets_to_dl):
                        name = asset["name"]
                        url = asset["browser_download_url"]
                        self.binary_download_state["asset"] = name
                        zip_path = self.bin_dir / f".tmp_{name}"
                        async with client.stream("GET", url, headers={"User-Agent": "SIYAJ-Gateway"}) as dl_resp:
                            dl_resp.raise_for_status()
                            total = int(dl_resp.headers.get("Content-Length") or asset.get("size") or 0)
                            done = 0
                            with zip_path.open("wb") as fh:
                                async for chunk in dl_resp.aiter_bytes(chunk_size=1024 * 512):
                                    if chunk:
                                        fh.write(chunk)
                                        done += len(chunk)
                                        if total > 0:
                                            base = 5.0 + (idx * 45.0)
                                            span = 85.0 if len(assets_to_dl) == 1 else 45.0
                                            self.binary_download_state["percent"] = round(min(92.0, base + (done / total) * span), 1)

                        self.binary_download_state["status"] = "extracting"
                        await asyncio.to_thread(self._extract_zip_flat, zip_path, self.bin_dir)
                        zip_path.unlink(missing_ok=True)

                exe_path = self.get_llama_binary_path()
                if not exe_path:
                    raise RuntimeError("llama-server.exe not found after archive extraction.")
                self.binary_download_state = {
                    "status": "ready",
                    "backend": backend,
                    "asset": exe_path.name,
                    "percent": 100.0,
                    "error": "",
                }
                return exe_path
            except Exception as exc:
                self.binary_download_state = {
                    "status": "error",
                    "backend": backend,
                    "asset": "",
                    "percent": 0.0,
                    "error": str(exc)[:240],
                }
                raise

    @staticmethod
    def _extract_zip_flat(zip_path: Path, dest_dir: Path) -> None:
        with zipfile.ZipFile(zip_path, "r") as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                target_name = Path(member.filename).name
                if not target_name:
                    continue
                out_path = dest_dir / target_name
                with zf.open(member) as src, out_path.open("wb") as dst:
                    shutil.copyfileobj(src, dst)

    def start_engine_install_task(self) -> dict[str, Any]:
        if self.get_llama_binary_path() is not None:
            return {
                "status": "ready",
                "backend": str(self.detect_hardware().get("backend", "cpu")),
                "asset": self._exe_name(),
                "percent": 100.0,
                "error": "",
            }
        if self.binary_download_state.get("status") not in ("downloading", "extracting"):
            asyncio.create_task(self._safe_install_bg())
        return dict(self.binary_download_state)

    async def _safe_install_bg(self) -> None:
        try:
            await self.ensure_llama_binary_async()
        except Exception:
            pass

    async def list_ollama_models(self) -> tuple[bool, list[dict[str, Any]]]:
        try:
            async with httpx.AsyncClient(timeout=1.5) as client:
                resp = await client.get(f"{OLLAMA_BASE_URL}/api/tags")
                if resp.status_code != 200:
                    return False, []
                data = resp.json()
                models = []
                for m in data.get("models") or []:
                    name = str(m.get("name") or "")
                    if not name:
                        continue
                    models.append(
                        {
                            "name": name,
                            "slug": f"ollama:{name}",
                            "size_bytes": int(m.get("size") or 0),
                            "modified_at": str(m.get("modified_at") or ""),
                            "details": m.get("details") or {},
                        }
                    )
                return True, models
        except Exception:
            return False, []

    def start_ollama_pull(self, model_name: str) -> dict[str, Any]:
        cleaned = model_name.strip()
        if not cleaned:
            raise ValueError("Model name is required.")
        if self.ollama_pull_state.get("status") == "pulling":
            return dict(self.ollama_pull_state)
        self.ollama_pull_state = {
            "status": "pulling",
            "model": cleaned,
            "percent": 0.0,
            "detail": "Starting pull...",
            "error": "",
        }
        asyncio.create_task(self._pull_ollama_worker(cleaned))
        return dict(self.ollama_pull_state)

    async def _pull_ollama_worker(self, model_name: str) -> None:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(600.0, connect=10.0)) as client:
                async with client.stream(
                    "POST",
                    f"{OLLAMA_BASE_URL}/api/pull",
                    json={"name": model_name, "stream": True},
                ) as resp:
                    if resp.status_code >= 400:
                        body = await resp.aread()
                        raise RuntimeError(f"Ollama HTTP {resp.status_code}: {body.decode('utf-8', 'replace')[:200]}")
                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        try:
                            ev = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        if ev.get("error"):
                            raise RuntimeError(str(ev["error"]))
                        total = int(ev.get("total") or 0)
                        completed = int(ev.get("completed") or 0)
                        pct = round((completed / total) * 100.0, 1) if total > 0 else self.ollama_pull_state["percent"]
                        self.ollama_pull_state = {
                            "status": "pulling",
                            "model": model_name,
                            "percent": min(99.9, pct),
                            "detail": str(ev.get("status") or ""),
                            "error": "",
                        }
            self.ollama_pull_state = {
                "status": "completed",
                "model": model_name,
                "percent": 100.0,
                "detail": "Ready",
                "error": "",
            }
        except Exception as exc:
            self.ollama_pull_state = {
                "status": "error",
                "model": model_name,
                "percent": 0.0,
                "detail": "",
                "error": str(exc)[:220],
            }

    def scan_local_gguf_files(self) -> list[dict[str, Any]]:
        home = Path.home()
        roots = [
            config.MODELS_CACHE_DIR,
            home / "Downloads",
            home / ".lmstudio" / "models",
            home / ".cache" / "huggingface" / "hub",
            home / "Documents",
        ]
        found: list[dict[str, Any]] = []
        seen: set[str] = set()
        min_bytes = 10 * 1024 * 1024  # > 10 MB

        def _walk(root: Path, depth: int) -> None:
            if depth > 4 or not root.exists():
                return
            try:
                for entry in root.iterdir():
                    if entry.is_file() and entry.suffix.lower() == ".gguf":
                        resolved = str(entry.resolve())
                        if resolved in seen:
                            continue
                        size = entry.stat().st_size
                        if size >= min_bytes:
                            seen.add(resolved)
                            found.append(
                                {
                                    "filename": entry.name,
                                    "path": resolved,
                                    "size_bytes": size,
                                }
                            )
                    elif entry.is_dir() and not entry.name.startswith(".") or (
                        entry.is_dir() and entry.name in (".lmstudio", ".cache")
                    ):
                        if depth < 4:
                            _walk(entry, depth + 1)
            except (PermissionError, OSError):
                return

        for r in roots:
            _walk(r, 0)
        found.sort(key=lambda item: item["filename"].lower())
        return found

    def import_local_gguf(self, file_path: str, display_name: str = "") -> dict[str, Any]:
        cleaned = file_path.strip().strip('"').strip("'")
        p = Path(cleaned).expanduser().resolve()
        if not p.exists() or not p.is_file():
            raise FileNotFoundError(f"File not found: {cleaned}")
        if p.suffix.lower() != ".gguf":
            raise ValueError("Only .gguf model files can be imported.")

        size_bytes = p.stat().st_size
        base_slug = re.sub(r"[^a-zA-Z0-9._-]+", "-", p.stem.lower()).strip("-") or "local-model"
        slug = base_slug[:100]
        label = display_name.strip() or p.stem

        quant_match = re.search(r"(Q\d(?:_[A-Z0-9]+)+|F16|BF16)", p.name, re.IGNORECASE)
        quant = quant_match.group(1).upper() if quant_match else "GGUF"
        params_match = re.search(r"(\d+(?:\.\d+)?[BM])", p.name, re.IGNORECASE)
        params_label = params_match.group(1).upper() if params_match else "Local"

        with db_session() as conn:
            cached_cnt = conn.execute("SELECT COUNT(*) AS c FROM models WHERE is_cached = 1").fetchone()["c"]
            existing = conn.execute("SELECT * FROM models WHERE slug = ? OR filename = ?", (slug, p.name)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE models
                    SET is_cached = 1, local_path = ?, size_bytes = ?, display_name = ?
                    WHERE id = ?
                    """,
                    (str(p), size_bytes, display_name.strip() or existing["display_name"], existing["id"]),
                )
                row = conn.execute("SELECT * FROM models WHERE id = ?", (existing["id"],)).fetchone()
            else:
                mid = str(uuid.uuid4())
                is_def = 1 if cached_cnt == 0 else 0
                if is_def:
                    conn.execute("UPDATE models SET is_default_local = 0")
                conn.execute(
                    """
                    INSERT INTO models (
                        id, slug, display_name, filename, quantization, params_label, is_moe,
                        size_bytes, min_ram_gb, min_vram_gb, download_url, sha256,
                        is_cached, is_default_local, local_path, tier
                    ) VALUES (?, ?, ?, ?, ?, ?, 0, ?, 4.0, 2.0, ?, '', 1, ?, ?, 'balanced')
                    """,
                    (
                        mid,
                        slug,
                        label,
                        p.name,
                        quant,
                        params_label,
                        size_bytes,
                        f"local://{p.name}",
                        is_def,
                        str(p),
                    ),
                )
                row = conn.execute("SELECT * FROM models WHERE id = ?", (mid,)).fetchone()
        item = dict(row)
        item["is_cached"] = bool(item.get("is_cached", 0))
        item["is_default_local"] = bool(item.get("is_default_local", 0))
        return item

    def resolve_gguf_path(self, model_ref: str = "") -> tuple[Path | None, str]:
        """Resolve a model slug or filename to an actual .gguf file on disk."""
        with db_session() as conn:
            row = None
            if model_ref:
                row = conn.execute(
                    "SELECT filename, local_path, slug FROM models WHERE slug = ? OR filename = ? LIMIT 1",
                    (model_ref, model_ref),
                ).fetchone()
            if row:
                lp = (row["local_path"] or "").strip()
                if lp and Path(lp).exists():
                    return Path(lp), row["filename"]
                cached = config.MODELS_CACHE_DIR / Path(row["filename"]).name
                if cached.exists() and cached.stat().st_size > 0:
                    return cached, row["filename"]

            # Direct path or filename inside MODELS_CACHE_DIR
            if model_ref:
                direct = Path(model_ref)
                if direct.exists() and direct.suffix.lower() == ".gguf":
                    return direct, direct.name
                in_cache = config.MODELS_CACHE_DIR / Path(model_ref).name
                if in_cache.exists() and in_cache.suffix.lower() == ".gguf":
                    return in_cache, in_cache.name

            # Fallback to default/first cached model in DB
            rows = conn.execute(
                "SELECT filename, local_path FROM models WHERE is_cached = 1 ORDER BY is_default_local DESC, size_bytes ASC"
            ).fetchall()
            for r in rows:
                lp = (r["local_path"] or "").strip()
                if lp and Path(lp).exists():
                    return Path(lp), r["filename"]
                cached = config.MODELS_CACHE_DIR / Path(r["filename"]).name
                if cached.exists() and cached.stat().st_size > 0:
                    return cached, r["filename"]

        # Fallback to raw files in MODELS_CACHE_DIR
        ggufs = sorted(config.MODELS_CACHE_DIR.glob("*.gguf"))
        if ggufs:
            return ggufs[0], ggufs[0].name
        return None, ""

    def list_available_local_ggufs(self) -> list[str]:
        names: list[str] = []
        with db_session() as conn:
            rows = conn.execute("SELECT filename, local_path FROM models WHERE is_cached = 1").fetchall()
            for r in rows:
                lp = (r["local_path"] or "").strip()
                if (lp and Path(lp).exists()) or (config.MODELS_CACHE_DIR / Path(r["filename"]).name).exists():
                    names.append(r["filename"])
        for p in sorted(config.MODELS_CACHE_DIR.glob("*.gguf")):
            if p.name not in names:
                names.append(p.name)
        return names

    def _read_log_tail(self, max_chars: int = 400) -> str:
        try:
            if self.log_path.exists():
                data = self.log_path.read_text(encoding="utf-8", errors="replace").strip()
                return data[-max_chars:] if len(data) > max_chars else data
        except Exception:
            pass
        return ""

    def _close_log_fh(self) -> None:
        with self._lock:
            fh = self._log_fh
            self._log_fh = None
        if fh is not None:
            try:
                fh.close()
            except Exception:
                pass

    def unload(self) -> bool:
        with self._lock:
            if self._proc is None:
                self.loaded_model = ""
                self.loaded_model_path = ""
                self._close_log_fh()
                return False
            proc = self._proc
            self._proc = None
            self.loaded_model = ""
            self.loaded_model_path = ""
            self._loaded_spec_enabled = None
            self.active_acceleration = {
                "enabled": False,
                "spec_type": "",
                "draft_model": "",
                "kv_cache": "f16",
                "backend": str(self.active_acceleration.get("backend") or ""),
                "last_spec_acceptance": 0.0,
            }
        try:
            proc.terminate()
            proc.wait(timeout=5)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        finally:
            self._close_log_fh()
        return True

    async def ensure_model_loaded(self, model_ref: str = "") -> str:
        if model_ref.startswith("ollama:"):
            self.loaded_model = model_ref
            return model_ref

        model_path, label_name = self.resolve_gguf_path(model_ref)
        if not model_path:
            raise FileNotFoundError(
                "No local GGUF model found yet. Open 'Local Models' to download Qwen 2.5 1.5B (fast starter) "
                "or import an existing .gguf file from your PC."
            )

        async with self._load_lock:
            with db_session() as conn:
                policies = load_all_policies(conn)
            speculative_enabled = bool(policies.get("speculative_acceleration", True))

            with self._lock:
                if (
                    self.is_llama_running()
                    and self.loaded_model_path == str(model_path)
                    and (self._loaded_spec_enabled is None or self._loaded_spec_enabled == speculative_enabled)
                ):
                    self.last_used_at = time.time()
                    return self.loaded_model

            self.unload()
            binary = await self.ensure_llama_binary_async()

            hw = await asyncio.to_thread(self.detect_hardware)
            ram_reserve = int(policies.get("ram_reserve_mb", 4096))
            backend: Any = hw.get("backend", "cpu")
            vram_total_mb = int(hw.get("vram_total_mb") or 0)
            vram_free_mb = int(hw.get("vram_free_mb") or 0)
            model_size_mb = max(500, int(model_path.stat().st_size // (1024 * 1024)))
            plan = calculate_offload_plan(
                vram_total_mb=vram_total_mb,
                vram_free_mb=vram_free_mb,
                ram_free_mb=int(hw.get("ram_free_mb") or 8192),
                backend=backend,
                model_size_mb=model_size_mb,
                ram_reserve_mb=ram_reserve,
            )

            # Pass --mmproj automatically for Vision-capable GGUF models
            mmproj_path: Path | None = None
            try:
                with db_session() as conn:
                    mrow = conn.execute(
                        "SELECT is_vision, mmproj_filename FROM models WHERE filename = ? LIMIT 1",
                        (label_name,),
                    ).fetchone()
                if mrow and mrow["is_vision"] and mrow["mmproj_filename"]:
                    mm_path = config.MODELS_CACHE_DIR / Path(mrow["mmproj_filename"]).name
                    if mm_path.exists():
                        mmproj_path = mm_path
            except Exception:
                pass

            accel = build_acceleration_plan(
                model_path,
                plan=plan,
                backend=backend,
                vram_total_mb=vram_total_mb,
                vram_free_mb=vram_free_mb,
                model_size_mb=model_size_mb,
                draft_dirs=[config.DRAFTS_CACHE_DIR, config.MODELS_CACHE_DIR],
                speculative_enabled=speculative_enabled,
            )
            cmd_variants = build_llama_cmd_variants(
                binary,
                model_path,
                port=self.llama_port,
                plan=plan,
                accel=accel,
                mmproj_path=mmproj_path,
            )

            creation_flags = 0x08000000 if platform.system() == "Windows" else 0
            last_exit_detail = ""
            for variant_idx, (cmd, spec_active) in enumerate(cmd_variants):
                is_last_variant = variant_idx == len(cmd_variants) - 1
                self._close_log_fh()
                self.log_path.parent.mkdir(parents=True, exist_ok=True)
                log_fh = self.log_path.open("wb")
                proc = subprocess.Popen(
                    cmd,
                    stdout=log_fh,
                    stderr=log_fh,
                    creationflags=creation_flags,
                )

                with self._lock:
                    self._proc = proc
                    self._log_fh = log_fh
                    self.loaded_model = label_name
                    self.loaded_model_path = str(model_path)
                    self.last_used_at = time.time()

                # Check early exit within 3s so unsupported flags or incompatible drafts fall back cleanly
                early_failed = False
                for _ in range(6):
                    await asyncio.sleep(0.5)
                    if proc.poll() is not None:
                        early_failed = True
                        break
                if early_failed:
                    last_exit_detail = self._read_log_tail()
                    self.unload()
                    if not is_last_variant:
                        continue
                    raise RuntimeError(
                        f"llama-server exited unexpectedly while loading {label_name}."
                        + (f" Log: {last_exit_detail}" if last_exit_detail else "")
                    )

                deadline = time.time() + 90.0
                crashed_during_wait = False
                async with httpx.AsyncClient(timeout=3.0) as client:
                    while time.time() < deadline:
                        if proc.poll() is not None:
                            last_exit_detail = self._read_log_tail()
                            self.unload()
                            if not is_last_variant:
                                crashed_during_wait = True
                                break
                            raise RuntimeError(
                                f"llama-server exited unexpectedly while loading {label_name}."
                                + (f" Log: {last_exit_detail}" if last_exit_detail else "")
                            )
                        try:
                            resp = await client.get(f"{self.base_url}/health")
                            if resp.status_code == 200:
                                self.last_used_at = time.time()
                                self._loaded_spec_enabled = speculative_enabled
                                self.active_acceleration = {
                                    "enabled": spec_active,
                                    "spec_type": accel.spec_type if spec_active else "",
                                    "draft_model": accel.draft_model_name if spec_active else "",
                                    "kv_cache": accel.kv_cache_type if not is_last_variant else "f16",
                                    "backend": str(backend),
                                    "last_spec_acceptance": 0.0,
                                }
                                return label_name
                        except Exception:
                            pass
                        await asyncio.sleep(0.5)

                if crashed_during_wait:
                    continue

                last_exit_detail = self._read_log_tail()
                self.unload()
                if not is_last_variant:
                    continue
                raise TimeoutError(
                    "Timed out waiting for local llama-server to become ready."
                    + (f" Log: {last_exit_detail}" if last_exit_detail else "")
                )

            raise RuntimeError(f"Could not start llama-server for {label_name}. {last_exit_detail}")

    async def stream_local_completion(
        self,
        messages: list[dict[str, str]],
        *,
        model_ref: str = "",
        temperature: float = 0.15,
        on_status: Callable[[str, str], Awaitable[None]] | None = None,
    ) -> AsyncIterator[str]:
        # Branch 1: Explicit Ollama model
        self.last_request_metrics = {}
        if model_ref.startswith("ollama:"):
            ollama_name = model_ref.split("ollama:", 1)[1].strip()
            self.active_jobs += 1
            started = time.perf_counter()
            emitted = 0
            try:
                async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=8.0)) as client:
                    async with client.stream(
                        "POST",
                        f"{OLLAMA_BASE_URL}/api/chat",
                        json={
                            "model": ollama_name,
                            "messages": messages,
                            "stream": True,
                            "options": {
                                "temperature": temperature,
                                "repeat_penalty": 1.12,
                                "repeat_last_n": 128,
                                "num_predict": 3072,
                            },
                        },
                    ) as resp:
                        if resp.status_code >= 400:
                            body = await resp.aread()
                            raise RuntimeError(f"Ollama error ({resp.status_code}): {body.decode('utf-8', 'replace')[:200]}")
                        async for line in resp.aiter_lines():
                            if not line:
                                continue
                            try:
                                data = json.loads(line)
                            except json.JSONDecodeError:
                                continue
                            txt = (data.get("message") or {}).get("content")
                            if txt:
                                emitted += 1
                                yield txt
                            if data.get("done"):
                                break
                return
            finally:
                elapsed = max(0.05, time.perf_counter() - started)
                if emitted > 0:
                    self.last_tps = round(emitted / elapsed, 2)
                self.active_jobs = max(0, self.active_jobs - 1)
                self.last_used_at = time.time()

        # Branch 2: Embedded GGUF via llama-server.exe
        gguf_path, _ = self.resolve_gguf_path(model_ref)
        if gguf_path is None:
            # If no GGUF is downloaded locally, auto-fallback to running Ollama model if available
            ollama_ok, ollama_models = await self.list_ollama_models()
            if ollama_ok and ollama_models:
                async for tok in self.stream_local_completion(
                    messages,
                    model_ref=ollama_models[0]["slug"],
                    temperature=temperature,
                    on_status=on_status,
                ):
                    yield tok
                return
            raise FileNotFoundError(
                "لا يوجد نموذج محلي محمّل بعد. افتح صفحة 'النماذج المحلية' (Local Models) لتحميل نموذج "
                "Qwen 2.5 1.5B أو إضافة ملف .gguf من جهازك، وبعدها تقدر تسولف محلياً فوراً."
            )

        if not (self.is_llama_running() and self.loaded_model_path == str(gguf_path)):
            if on_status is not None:
                await on_status("local_loading", f"Loading {gguf_path.name} into GPU memory...")

        await self.ensure_model_loaded(model_ref or str(gguf_path))
        self.active_jobs += 1
        started = time.perf_counter()
        first_token_at: float | None = None
        emitted = 0
        timings_tps = 0.0
        timings_comp = 0
        timings_pp = 0.0
        draft_n = 0
        draft_acc = 0
        reasoning_buf: list[str] = []
        notified_thinking = False
        payload = {
            "model": self.loaded_model,
            "messages": messages,
            "temperature": temperature,
            "repeat_penalty": 1.12,
            "repeat_last_n": 128,
            "max_tokens": 3072,
            "chat_template_kwargs": {"enable_thinking": False},
            "stream": True,
        }
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=10.0)) as client:
                async with client.stream("POST", f"{self.base_url}/v1/chat/completions", json=payload) as resp:
                    if resp.status_code >= 400:
                        body = await resp.aread()
                        raise RuntimeError(f"llama-server error ({resp.status_code}): {body.decode('utf-8', 'replace')[:260]}")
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
                        tim = data.get("timings")
                        if isinstance(tim, dict):
                            if float(tim.get("predicted_per_second") or 0.0) > 0:
                                timings_tps = float(tim["predicted_per_second"])
                            if int(tim.get("predicted_n") or 0) > 0:
                                timings_comp = int(tim["predicted_n"])
                            if float(tim.get("prompt_per_second") or 0.0) > 0:
                                timings_pp = float(tim["prompt_per_second"])
                            if int(tim.get("draft_n") or 0) > 0:
                                draft_n = int(tim["draft_n"])
                                draft_acc = int(tim.get("draft_n_accepted") or 0)
                        choices = data.get("choices") or []
                        if choices:
                            delta = choices[0].get("delta") or {}
                            content = delta.get("content")
                            if content:
                                if first_token_at is None:
                                    first_token_at = time.perf_counter()
                                emitted += 1
                                yield content
                            else:
                                r_chunk = delta.get("reasoning_content")
                                if r_chunk:
                                    reasoning_buf.append(r_chunk)
                                    if not notified_thinking and on_status is not None:
                                        notified_thinking = True
                                        await on_status("thinking", "Model is reasoning...")
            if emitted == 0 and reasoning_buf:
                fallback_text = "".join(reasoning_buf).strip()
                if fallback_text:
                    if first_token_at is None:
                        first_token_at = time.perf_counter()
                    emitted = len(fallback_text.split())
                    yield fallback_text
        finally:
            gen_elapsed = max(0.05, time.perf_counter() - (first_token_at or started))
            final_tps = round(timings_tps, 2) if timings_tps > 0 else (round(emitted / gen_elapsed, 2) if emitted > 0 else 0.0)
            spec_acc = round(draft_acc / draft_n, 3) if draft_n > 0 else 0.0
            if final_tps > 0:
                self.last_tps = final_tps
            if draft_n > 0:
                self.active_acceleration["last_spec_acceptance"] = spec_acc
            self.last_request_metrics = {
                "tps": final_tps,
                "completion_tokens": timings_comp,
                "prompt_tps": round(timings_pp, 1),
                "draft_n": draft_n,
                "draft_n_accepted": draft_acc,
                "spec_acceptance": spec_acc,
            }
            self.active_jobs = max(0, self.active_jobs - 1)
            self.last_used_at = time.time()

    def register_and_heartbeat_self_node(self) -> None:
        if not self.is_enabled:
            return
        hw = self.detect_hardware()
        now_iso = utc_now_iso()
        hostname = str(hw.get("hostname") or socket.gethostname())
        display_name = f"{hostname} (This PC)"
        st = "inferring" if self.active_jobs > 0 else "idle_ready"
        loaded = self.loaded_model if self.is_llama_running() else ""

        with db_session() as conn:
            policies = load_all_policies(conn)
            auto_unload = int(policies.get("auto_unload_minutes", 5))
            existing = conn.execute("SELECT id, is_drained FROM nodes WHERE id = ?", (SELF_NODE_ID,)).fetchone()
            if existing:
                if existing["is_drained"]:
                    st = "drained"
                conn.execute(
                    """
                    UPDATE nodes SET
                        hostname = ?, display_name = ?, lan_ip = ?, worker_port = ?,
                        transport = 'local', gpu_name = ?, gpu_vendor = ?, backend = ?,
                        vram_total_mb = ?, vram_free_mb = ?, ram_total_mb = ?, ram_free_mb = ?,
                        cpu_percent = ?, disk_free_gb = ?, idle_seconds = 999,
                        status = ?, active_jobs = ?, loaded_model = ?, recommended_ngl = ?, recommended_ctx = ?,
                        tokens_per_sec_avg = CASE WHEN ? > 0 THEN ? ELSE tokens_per_sec_avg END,
                        auto_unload_minutes = ?, last_heartbeat_at = ?
                    WHERE id = ?
                    """,
                    (
                        hostname,
                        display_name,
                        str(hw.get("lan_ip") or "127.0.0.1"),
                        config.PORT,
                        str(hw.get("gpu_name") or "CPU"),
                        str(hw.get("gpu_vendor") or "cpu"),
                        str(hw.get("backend") or "cpu"),
                        int(hw.get("vram_total_mb") or 0),
                        int(hw.get("vram_free_mb") or 0),
                        int(hw.get("ram_total_mb") or 0),
                        int(hw.get("ram_free_mb") or 0),
                        float(hw.get("cpu_percent") or 0.0),
                        float(hw.get("disk_free_gb") or 0.0),
                        st,
                        self.active_jobs,
                        loaded,
                        int(hw.get("recommended_ngl") or 0),
                        int(hw.get("recommended_ctx") or 4096),
                        self.last_tps,
                        self.last_tps,
                        auto_unload,
                        now_iso,
                        SELF_NODE_ID,
                    ),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO nodes (
                        id, hostname, display_name, lan_ip, worker_port, token_hash, token_encrypted,
                        transport, gpu_name, gpu_vendor, backend, vram_total_mb, vram_free_mb,
                        ram_total_mb, ram_free_mb, cpu_percent, disk_free_gb, idle_seconds,
                        status, active_jobs, loaded_model, recommended_ngl, recommended_ctx,
                        tokens_per_sec_avg, ewma_latency_ms, is_drained, auto_unload_minutes,
                        last_heartbeat_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, '', 'local', ?, ?, ?, ?, ?, ?, ?, ?, ?, 999, ?, 0, ?, ?, ?, 0.0, 0.0, 0, ?, ?, ?)
                    """,
                    (
                        SELF_NODE_ID,
                        hostname,
                        display_name,
                        str(hw.get("lan_ip") or "127.0.0.1"),
                        config.PORT,
                        hash_token(SELF_NODE_ID),
                        str(hw.get("gpu_name") or "CPU"),
                        str(hw.get("gpu_vendor") or "cpu"),
                        str(hw.get("backend") or "cpu"),
                        int(hw.get("vram_total_mb") or 0),
                        int(hw.get("vram_free_mb") or 0),
                        int(hw.get("ram_total_mb") or 0),
                        int(hw.get("ram_free_mb") or 0),
                        float(hw.get("cpu_percent") or 0.0),
                        float(hw.get("disk_free_gb") or 0.0),
                        st,
                        loaded,
                        int(hw.get("recommended_ngl") or 0),
                        int(hw.get("recommended_ctx") or 4096),
                        auto_unload,
                        now_iso,
                        now_iso,
                    ),
                )

    def _check_auto_unload(self) -> None:
        if not self.is_llama_running() or self.active_jobs > 0:
            return
        with db_session() as conn:
            policies = load_all_policies(conn)
        auto_unload_min = int(policies.get("auto_unload_minutes", 5))
        free_ram_mb = int(psutil.virtual_memory().available // (1024 * 1024))
        idle_elapsed = time.time() - self.last_used_at
        if free_ram_mb < 2500 or idle_elapsed >= max(60, auto_unload_min * 60):
            self.unload()

    async def _background_loop(self) -> None:
        tick = 0
        while not self._stop_flag:
            try:
                await asyncio.to_thread(self.register_and_heartbeat_self_node)
                if tick % 3 == 0:
                    await asyncio.to_thread(self._check_auto_unload)
            except Exception:
                pass
            tick += 1
            await asyncio.sleep(5.0)

    def start_background_loop(self) -> None:
        if not self.is_enabled:
            return
        self._stop_flag = False
        try:
            self.register_and_heartbeat_self_node()
        except Exception:
            pass
        if self._bg_task is None or self._bg_task.done():
            self._bg_task = asyncio.create_task(self._background_loop())

    def stop(self) -> None:
        self._stop_flag = True
        if self._bg_task and not self._bg_task.done():
            self._bg_task.cancel()
        self.unload()

    async def get_status_snapshot(self) -> dict[str, Any]:
        hw = await asyncio.to_thread(self.detect_hardware)
        exe_path = self.get_llama_binary_path()
        ollama_ok, ollama_models = await self.list_ollama_models()
        cached_ggufs = self.list_available_local_ggufs()
        return {
            "local_enabled": self.is_enabled,
            "hardware": hw,
            "llama_binary_ready": exe_path is not None,
            "llama_binary_path": str(exe_path) if exe_path else "",
            "llama_running": self.is_llama_running(),
            "loaded_model": self.loaded_model if self.is_llama_running() else "",
            "active_jobs": self.active_jobs,
            "last_tps": self.last_tps,
            "acceleration": dict(self.active_acceleration),
            "binary_download": dict(self.binary_download_state),
            "ollama_running": ollama_ok,
            "ollama_models": ollama_models,
            "ollama_pull": dict(self.ollama_pull_state),
            "cached_gguf_count": len(cached_ggufs),
        }


local_runtime = LocalRuntimeManager()
