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


_APP_EXCLUDE_PARTS = {
    "__pycache__",
    ".venv",
    ".venv-worker",
    "node_modules",
    "data",
    "bin",
    "models",
    "uploads_tmp",
    "models_cache",
    ".git",
    ".pytest_cache",
}


def build_full_app_zip_bytes() -> bytes:
    """Package standalone SIYAJ Desktop App (gateway + worker + built frontend/dist + Start-SIYAJ.bat)."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for top_name in ("gateway", "worker", "scripts"):
            top_dir = config.REPO_ROOT / top_name
            if not top_dir.exists():
                continue
            for file_path in top_dir.rglob("*"):
                if not file_path.is_file():
                    continue
                rel = file_path.relative_to(config.REPO_ROOT)
                if any(part in _APP_EXCLUDE_PARTS for part in rel.parts):
                    continue
                if file_path.suffix.lower() in (".pyc", ".db", ".db-wal", ".db-shm", ".gguf", ".log"):
                    continue
                if file_path.name in ("node_config.json", ".secret.key", ".jwt.key"):
                    continue
                zf.write(file_path, arcname=f"SIYAJ/{rel.as_posix()}")

        if config.FRONTEND_DIST.exists():
            for file_path in config.FRONTEND_DIST.rglob("*"):
                if file_path.is_file():
                    rel = file_path.relative_to(config.REPO_ROOT)
                    zf.write(file_path, arcname=f"SIYAJ/{rel.as_posix()}")

        start_bat = (
            "@echo off\r\n"
            "title SIYAJ — Enterprise Local AI Desktop\r\n"
            "cd /d %~dp0\r\n"
            'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\\start-gateway.ps1"\r\n'
        )
        zf.writestr("SIYAJ/Start-SIYAJ.bat", start_bat.encode("utf-8"))

        readme_txt = (
            "SIYAJ (سياج) — Standalone Desktop App (Windows 10/11)\r\n"
            "====================================================\r\n\r\n"
            "1. Extract this folder anywhere (e.g. Desktop\\SIYAJ).\r\n"
            "2. Double-click 'Start-SIYAJ.bat' (auto-installs Python if needed, creates shortcut, launches UI).\r\n"
            "3. Open 'Local Models' to download Qwen 2.5 1.5B (fast starter) or import any .gguf file from your PC.\r\n"
            "4. Open 'Connect Devices' to link two laptops over Wi-Fi OR via Free Internet Server (Cloudflare Tunnel).\r\n"
        )
        zf.writestr("SIYAJ/README-START.txt", readme_txt.encode("utf-8"))

    return buf.getvalue()
