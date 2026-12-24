from __future__ import annotations

import asyncio
import platform
import subprocess
import threading
import time
from pathlib import Path

import httpx
import psutil

from worker.config import BIN_DIR, MODELS_DIR
from worker.hardware import BackendType, calculate_offload_plan


class LlamaServerManager:
    """
    Manages local llama-server.exe subprocess bound STRICTLY to 127.0.0.1.
    Includes a 15-second Auto-Unload Watchdog that releases RAM/VRAM after
    inactivity or when system free RAM drops below 2500 MB with 0 active jobs.
    """

    def __init__(self, port: int = 18080, auto_unload_minutes: int = 5, ram_reserve_mb: int = 4096) -> None:
        self.port = port
        self.auto_unload_minutes = auto_unload_minutes
        self.ram_reserve_mb = ram_reserve_mb
        self._lock = threading.RLock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._log_fh = None
        self.log_path: Path = BIN_DIR.parent / "llama-server.log"
        self.loaded_model: str = ""
        self.last_used_at: float = 0.0
        self.active_jobs: int = 0
        self._stop_watchdog = threading.Event()
        self._watchdog_thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def binary_path(self) -> Path:
        exe = "llama-server.exe" if platform.system() == "Windows" else "llama-server"
        return BIN_DIR / exe

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def start_watchdog(self) -> None:
        if self._watchdog_thread and self._watchdog_thread.is_alive():
            return
        self._stop_watchdog.clear()
        self._watchdog_thread = threading.Thread(target=self._watchdog_loop, daemon=True, name="llama-watchdog")
        self._watchdog_thread.start()

    def stop_watchdog(self) -> None:
        self._stop_watchdog.set()

    def _watchdog_loop(self) -> None:
        while not self._stop_watchdog.wait(15.0):
            try:
                self._check_auto_unload()
            except Exception:
                pass

    def _check_auto_unload(self) -> None:
        with self._lock:
            if not self.is_running() or self.active_jobs > 0:
                return
            free_ram_mb = int(psutil.virtual_memory().available // (1024 * 1024))
            idle_elapsed = time.time() - self.last_used_at
            timeout_sec = max(60, self.auto_unload_minutes * 60)

            if free_ram_mb < 2500 or idle_elapsed >= timeout_sec:
                self.unload()

    def _close_log_fh(self) -> None:
        with self._lock:
            fh = self._log_fh
            self._log_fh = None
        if fh is not None:
            try:
                fh.close()
            except Exception:
                pass

    def _read_log_tail(self, max_chars: int = 400) -> str:
        try:
            if self.log_path.exists():
                data = self.log_path.read_text(encoding="utf-8", errors="replace").strip()
                return data[-max_chars:] if len(data) > max_chars else data
        except Exception:
            pass
        return ""

    def unload(self) -> bool:
        with self._lock:
            if self._proc is None:
                self.loaded_model = ""
                self._close_log_fh()
                return False
            proc = self._proc
            self._proc = None
            self.loaded_model = ""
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

    async def ensure_loaded(
        self,
        model_filename: str,
        *,
        backend: BackendType = "cpu",
        vram_total_mb: int = 0,
        vram_free_mb: int = 0,
        ram_free_mb: int = 8192,
    ) -> str:
        safe_name = Path(model_filename).name
        model_path = MODELS_DIR / safe_name
        if not model_path.exists():
            raise FileNotFoundError(f"Model file not found on worker: {safe_name}")

        with self._lock:
            if self.is_running() and self.loaded_model == safe_name:
                self.last_used_at = time.time()
                return safe_name

        # Unload any previous model cleanly
        self.unload()

        binary = self.binary_path()
        if not binary.exists():
            raise FileNotFoundError(
                f"llama-server binary missing at {binary}. Run setup-worker.ps1 to download the GPU-matched binary."
            )

        model_size_mb = max(500, int(model_path.stat().st_size // (1024 * 1024)))
        plan = calculate_offload_plan(
            vram_total_mb=vram_total_mb,
            vram_free_mb=vram_free_mb,
            ram_free_mb=ram_free_mb,
            backend=backend,
            model_size_mb=model_size_mb,
            ram_reserve_mb=self.ram_reserve_mb,
        )

        # Strictly bound to 127.0.0.1 inside the worker laptop
        base_cmd = [
            str(binary),
            "-m",
            str(model_path),
            "--host",
            "127.0.0.1",
            "--port",
            str(self.port),
            "-c",
            str(plan.ctx),
            "-ngl",
            str(plan.ngl),
            "-t",
            str(plan.threads),
        ]
        # Optional Vision mmproj attachment when running multimodal GGUFs
        mmproj_candidates = [
            MODELS_DIR / "mmproj-F16.gguf",
            MODELS_DIR / f"{model_path.stem}.mmproj.gguf",
        ]
        for mm in mmproj_candidates:
            if "vl" in model_path.name.lower() and mm.exists():
                base_cmd.extend(["--mmproj", str(mm)])
                break

        creation_flags = 0x08000000 if platform.system() == "Windows" else 0  # CREATE_NO_WINDOW
        cmd_variants = [
            [*base_cmd, "-fa", "on", "--reasoning-budget", "512"],
            base_cmd,
        ]
        last_log = ""
        for variant_idx, cmd in enumerate(cmd_variants):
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
                self.loaded_model = safe_name
                self.last_used_at = time.time()

            early_failed = False
            for _ in range(4):
                await asyncio.sleep(0.5)
                if proc.poll() is not None:
                    early_failed = True
                    break
            if early_failed:
                last_log = self._read_log_tail()
                self.unload()
                if variant_idx == 0:
                    continue
                raise RuntimeError(
                    "llama-server exited prematurely during model load."
                    + (f" Log: {last_log}" if last_log else "")
                )

            # Health-poll 127.0.0.1:<port>/health
            deadline = time.time() + 90.0
            async with httpx.AsyncClient(timeout=3.0) as client:
                while time.time() < deadline:
                    if proc.poll() is not None:
                        last_log = self._read_log_tail()
                        self.unload()
                        raise RuntimeError(
                            "llama-server exited prematurely during model load."
                            + (f" Log: {last_log}" if last_log else "")
                        )
                    try:
                        resp = await client.get(f"{self.base_url}/health")
                        if resp.status_code == 200:
                            self.last_used_at = time.time()
                            return safe_name
                    except Exception:
                        pass
                    await asyncio.sleep(0.5)

            last_log = self._read_log_tail()
            self.unload()
            raise TimeoutError(
                "Timed out waiting for llama-server /health to become ready."
                + (f" Log: {last_log}" if last_log else "")
            )
        raise RuntimeError(f"Could not start llama-server. {last_log}")
