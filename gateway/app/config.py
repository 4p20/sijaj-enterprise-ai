from __future__ import annotations

import os
import secrets
import socket
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet


def _resolve_repo_root() -> Path:
    # gateway/app/config.py -> gateway/app -> gateway -> repo_root
    return Path(__file__).resolve().parent.parent.parent


REPO_ROOT: Path = _resolve_repo_root()
GATEWAY_DIR: Path = REPO_ROOT / "gateway"
WORKER_DIR: Path = REPO_ROOT / "worker"
SCRIPTS_DIR: Path = REPO_ROOT / "scripts"
FRONTEND_DIST: Path = REPO_ROOT / "frontend" / "dist"


def _resolve_data_dir() -> Path:
    env_dir = os.environ.get("SIYAJ_DATA_DIR")
    candidates = []
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.append(GATEWAY_DIR / "data")
    candidates.append(Path(tempfile.gettempdir()) / "sijaj_data")

    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ".write_probe"
            probe.write_text("ok", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return candidate
        except OSError:
            continue
    raise RuntimeError("No writable data directory available for SIYAJ Gateway.")


DATA_DIR: Path = _resolve_data_dir()
MODELS_CACHE_DIR: Path = DATA_DIR / "models_cache"
DRAFTS_CACHE_DIR: Path = MODELS_CACHE_DIR / "drafts"
UPLOADS_TMP_DIR: Path = DATA_DIR / "uploads_tmp"
MODELS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
DRAFTS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
UPLOADS_TMP_DIR.mkdir(parents=True, exist_ok=True)

DB_PATH: Path = Path(os.environ.get("SIYAJ_DB_PATH", str(DATA_DIR / "sijaj.db")))

APP_NAME: str = "SIYAJ"
APP_VERSION: str = "1.0.0"
HOST: str = os.environ.get("SIYAJ_HOST", "0.0.0.0")
PORT: int = int(os.environ.get("PORT", os.environ.get("SIYAJ_PORT", "7700")))
JWT_ALGORITHM: str = "HS256"
JWT_EXPIRE_HOURS: int = int(os.environ.get("SIYAJ_JWT_EXPIRE_HOURS", "12"))
MAX_UPLOAD_BYTES: int = 25 * 1024 * 1024  # 25 MB
NODE_OFFLINE_TIMEOUT_SECONDS: int = 12
PAIRING_CODE_TTL_MINUTES: int = 15

# Optional Microsoft OAuth 2.0 (Outlook / M365 Graph API) defaults
AZURE_CLIENT_ID: str = os.environ.get("AZURE_CLIENT_ID", "").strip()
AZURE_TENANT_ID: str = os.environ.get("AZURE_TENANT_ID", "common").strip() or "common"
AZURE_CLIENT_SECRET: str = os.environ.get("AZURE_CLIENT_SECRET", "").strip()
AZURE_REDIRECT_URI: str = os.environ.get(
    "AZURE_REDIRECT_URI",
    f"http://127.0.0.1:{PORT}/api/v1/user/email/oauth/microsoft/callback",
).strip()


def get_fernet_key() -> bytes:
    env_key = os.environ.get("SIYAJ_MASTER_KEY")
    if env_key:
        return env_key.strip().encode("utf-8")
    key_path = DATA_DIR / ".secret.key"
    if key_path.exists():
        return key_path.read_text(encoding="utf-8").strip().encode("utf-8")
    key = Fernet.generate_key()
    key_path.write_bytes(key)
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    return key


def get_jwt_secret() -> str:
    env_secret = os.environ.get("SIYAJ_JWT_SECRET")
    if env_secret:
        return env_secret.strip()
    jwt_path = DATA_DIR / ".jwt.key"
    if jwt_path.exists():
        return jwt_path.read_text(encoding="utf-8").strip()
    secret = secrets.token_urlsafe(48)
    jwt_path.write_text(secret, encoding="utf-8")
    try:
        os.chmod(jwt_path, 0o600)
    except OSError:
        pass
    return secret


def get_lan_ip() -> str:
    override = os.environ.get("SIYAJ_PUBLIC_HOST")
    if override:
        return override.strip()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.5)
            s.connect(("8.8.8.8", 80))
            ip = s.getsockname()[0]
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    try:
        hostname_ip = socket.gethostbyname(socket.gethostname())
        if hostname_ip and not hostname_ip.startswith("127."):
            return hostname_ip
    except OSError:
        pass
    return "127.0.0.1"


def get_gateway_public_url(request_base_url: str | None = None) -> str:
    env_url = os.environ.get("SIYAJ_PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL")
    if env_url:
        return env_url.rstrip("/")
    if request_base_url:
        cleaned = request_base_url.rstrip("/")
        if "127.0.0.1" not in cleaned and "localhost" not in cleaned:
            return cleaned
    return f"http://{get_lan_ip()}:{PORT}"
