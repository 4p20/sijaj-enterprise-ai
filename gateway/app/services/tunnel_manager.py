from __future__ import annotations

import asyncio
import platform
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx

from gateway.app import config

_CLOUDFLARED_WIN_URL = (
    "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"
)
_TRYCLOUDFLARE_RE = re.compile(r"https://[a-z0-9-]+\.trycloudflare\.com", re.IGNORECASE)


class FreeTunnelManager:
    """
    Zero-account free internet tunnel powered by official Cloudflare Quick Tunnel (cloudflared).
    Lets two laptops on completely different Wi-Fi networks link directly for free.
    """

    def __init__(self) -> None:
        self.bin_dir = config.DATA_DIR / "bin"
        self.bin_dir.mkdir(parents=True, exist_ok=True)
        self._proc: subprocess.Popen[bytes] | None = None
        self._reader_task: asyncio.Task[None] | None = None
        self.status: str = "stopped"  # stopped | downloading | starting | running | error
        self.public_url: str = ""
        self.error: str = ""

    def binary_path(self) -> Path:
        exe = "cloudflared.exe" if platform.system() == "Windows" else "cloudflared"
        in_bin = self.bin_dir / exe
        if in_bin.exists():
            return in_bin
        found = shutil.which(exe)
        if found:
            return Path(found)
        return in_bin

    def is_binary_ready(self) -> bool:
        p = self.binary_path()
        return p.exists() and p.is_file()

    async def ensure_binary(self) -> Path:
        p = self.binary_path()
        if p.exists() and p.is_file():
            return p
        if platform.system() != "Windows":
            raise RuntimeError("Automatic cloudflared download is configured for Windows x64.")
        self.status = "downloading"
        self.error = ""
        self.bin_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.bin_dir / ".cloudflared.tmp"
        async with httpx.AsyncClient(follow_redirects=True, timeout=httpx.Timeout(120.0, connect=20.0)) as client:
            async with client.stream("GET", _CLOUDFLARED_WIN_URL, headers={"User-Agent": "SIYAJ-Tunnel"}) as resp:
                resp.raise_for_status()
                with tmp.open("wb") as fh:
                    async for chunk in resp.aiter_bytes(chunk_size=1024 * 512):
                        if chunk:
                            fh.write(chunk)
        tmp.replace(p)
        return p

    async def start(self, port: int | None = None) -> dict[str, Any]:
        target_port = port or config.PORT
        if self._proc is not None and self._proc.poll() is None and self.public_url:
            return self.status_dict()

        self.stop()
        self.error = ""
        self.public_url = ""
        try:
            exe = await self.ensure_binary()
            self.status = "starting"
            creation_flags = 0x08000000 if platform.system() == "Windows" else 0
            self._proc = subprocess.Popen(
                [str(exe), "tunnel", "--url", f"http://127.0.0.1:{target_port}", "--no-autoupdate"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                creationflags=creation_flags,
            )
            self._reader_task = asyncio.create_task(self._watch_stderr(self._proc))

            # Wait up to 25 seconds for trycloudflare.com URL
            for _ in range(50):
                if self.public_url:
                    break
                if self._proc.poll() is not None:
                    if not self.error:
                        self.error = "cloudflared exited before producing a public URL."
                    self.status = "error"
                    break
                await asyncio.sleep(0.5)

            if not self.public_url and self.status == "starting":
                self.error = "Timed out waiting for trycloudflare.com URL."
                self.status = "error"
            return self.status_dict()
        except Exception as exc:
            self.status = "error"
            self.error = str(exc)[:240]
            return self.status_dict()

    async def _watch_stderr(self, proc: subprocess.Popen[bytes]) -> None:
        loop = asyncio.get_running_loop()
        while proc.poll() is None:
            if proc.stderr is None:
                break
            line_bytes = await loop.run_in_executor(None, proc.stderr.readline)
            if not line_bytes:
                break
            line = line_bytes.decode("utf-8", errors="replace")
            m = _TRYCLOUDFLARE_RE.search(line)
            if m and not self.public_url:
                self.public_url = m.group(0).rstrip("/")
                self.status = "running"

    def stop(self) -> dict[str, Any]:
        proc = self._proc
        self._proc = None
        if self._reader_task and not self._reader_task.done():
            self._reader_task.cancel()
        self._reader_task = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        self.status = "stopped"
        self.public_url = ""
        self.error = ""
        return self.status_dict()

    def status_dict(self) -> dict[str, Any]:
        if self._proc is not None and self._proc.poll() is not None and self.status == "running":
            self.status = "stopped"
            self.public_url = ""
        return {
            "status": self.status,
            "public_url": self.public_url,
            "error": self.error,
            "binary_ready": self.is_binary_ready(),
        }


tunnel_manager = FreeTunnelManager()
