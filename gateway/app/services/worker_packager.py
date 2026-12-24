from __future__ import annotations

import io
import zipfile
from pathlib import Path

from gateway.app import config

_WORKER_INCLUDE_FILES = (
    "__init__.py",
    "agent.py",
    "config.py",
    "hardware.py",
    "llama_manager.py",
    "model_sync.py",
    "tray.py",
    "requirements.txt",
)


def render_setup_worker_ps1(gateway_url: str, pair_code: str = "") -> str:
    """Return setup-worker.ps1 pre-filled with the Gateway URL (and optional pairing code)."""
    script_path = config.SCRIPTS_DIR / "setup-worker.ps1"
    if script_path.exists():
        content = script_path.read_text(encoding="utf-8")
        content = content.replace("__DEFAULT_GATEWAY_URL__", gateway_url)
        if pair_code:
            content = content.replace("__DEFAULT_PAIR_CODE__", pair_code)
        else:
            content = content.replace("__DEFAULT_PAIR_CODE__", "")
        return content

    return f"""# SIYAJ Worker Auto-Setup (Fallback)
param(
    [string]$GatewayUrl = "{gateway_url}",
    [string]$PairCode = "{pair_code}"
)
Write-Host "SIYAJ Worker Setup -> $GatewayUrl"
"""


def build_worker_zip_bytes(gateway_url: str, pair_code: str = "") -> bytes:
    """Dynamically package worker/ + pre-filled setup-worker.ps1 + Run-Worker.bat into an in-memory ZIP."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fname in _WORKER_INCLUDE_FILES:
            src: Path = config.WORKER_DIR / fname
            if src.exists() and src.is_file():
                zf.write(src, arcname=f"sijaj-worker/worker/{fname}")

        ps1_content = render_setup_worker_ps1(gateway_url=gateway_url, pair_code=pair_code)
        zf.writestr("sijaj-worker/setup-worker.ps1", ps1_content.encode("utf-8"))

        # 1-click double-clickable Windows launcher for non-technical Laptop 2 users
        pair_arg = f' -PairCode "{pair_code}"' if pair_code else ""
        bat_content = (
            "@echo off\r\n"
            "title SIYAJ Worker Node Setup\r\n"
            "cd /d %~dp0\r\n"
            f'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0setup-worker.ps1" -GatewayUrl "{gateway_url}"{pair_arg}\r\n'
            "pause\r\n"
        )
        zf.writestr("sijaj-worker/Connect-SIYAJ-Worker.bat", bat_content.encode("utf-8"))

        readme_content = (
            "SIYAJ (سياج) — LAN Worker Node Bundle\n"
            "=====================================\n\n"
            f"Pre-configured Gateway URL: {gateway_url}\n\n"
            "Quick Start (Windows 10/11):\n"
            "1. Extract this ZIP folder anywhere (e.g. Desktop\\sijaj-worker).\n"
            "2. Double-click 'Connect-SIYAJ-Worker.bat' (or run setup-worker.ps1 in PowerShell).\n"
            "3. Enter the 6-digit pairing code shown in SIYAJ Admin -> Fleet & Nodes -> + Add Laptop.\n"
            "4. Done! This laptop joins the encrypted SIYAJ LAN pool automatically.\n"
        )
        zf.writestr("sijaj-worker/README.txt", readme_content.encode("utf-8"))

    return buf.getvalue()
