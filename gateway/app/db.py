from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator

from gateway.app import config

_DB_LOCK = threading.RLock()


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


DEFAULT_POLICIES: dict[str, Any] = {
    "global_airgap": False,
    "allow_direct_cloud": True,
    "allow_masked_cloud_proxy": True,
    "local_token_threshold": 2500,
    "idle_threshold_seconds": 60,
    "auto_unload_minutes": 5,
    "ram_reserve_mb": 4096,
    "pii_rules": {
        "sa_id": True,
        "iban": True,
        "vat": True,
        "cr": True,
        "phone": True,
        "email": True,
        "org": True,
        "custom_terms": True,
        "financial_scaling": True,
    },
    "custom_keywords": ["سري", "للغاية", "راتب", "عقد", "Confidential", "Salary"],
    "strict_sa_id_checksum": False,
}


DEFAULT_MODEL_CATALOG: list[dict[str, Any]] = [
    {
        "slug": "qwen2.5-1.5b-instruct-q4_k_m",
        "display_name": "Qwen 2.5 1.5B Instruct (Fast Starter · Q4_K_M)",
        "filename": "qwen2.5-1.5b-instruct-q4_k_m.gguf",
        "quantization": "Q4_K_M",
        "params_label": "1.5B",
        "is_moe": 0,
        "size_bytes": 1117320704,
        "min_ram_gb": 4.0,
        "min_vram_gb": 2.0,
        "download_url": "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "tier": "eco",
    },
    {
        "slug": "qwen2.5-3b-instruct-q4_k_m",
        "display_name": "Qwen 2.5 3B Instruct (Q4_K_M)",
        "filename": "qwen2.5-3b-instruct-q4_k_m.gguf",
        "quantization": "Q4_K_M",
        "params_label": "3B",
        "is_moe": 0,
        "size_bytes": 2104932736,
        "min_ram_gb": 6.0,
        "min_vram_gb": 3.0,
        "download_url": "https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 1,
        "tier": "eco",
    },
    {
        "slug": "qwen2.5-7b-instruct-q4_k_m",
        "display_name": "Qwen 2.5 7B Instruct (Q4_K_M)",
        "filename": "Qwen2.5-7B-Instruct-Q4_K_M.gguf",
        "quantization": "Q4_K_M",
        "params_label": "7B",
        "is_moe": 0,
        "size_bytes": 4683073408,
        "min_ram_gb": 10.0,
        "min_vram_gb": 6.0,
        "download_url": "https://huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF/resolve/main/Qwen2.5-7B-Instruct-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "tier": "balanced",
    },
    {
        "slug": "llama-3.2-3b-instruct-q4_k_m",
        "display_name": "Llama 3.2 3B Instruct (Q4_K_M)",
        "filename": "Llama-3.2-3B-Instruct-Q4_K_M.gguf",
        "quantization": "Q4_K_M",
        "params_label": "3B",
        "is_moe": 0,
        "size_bytes": 2019377696,
        "min_ram_gb": 6.0,
        "min_vram_gb": 3.0,
        "download_url": "https://huggingface.co/bartowski/Llama-3.2-3B-Instruct-GGUF/resolve/main/Llama-3.2-3B-Instruct-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "tier": "eco",
    },
    {
        "slug": "deepseek-r1-distill-qwen-7b-q4_k_m",
        "display_name": "DeepSeek R1 Distill Qwen 7B (Q4_K_M)",
        "filename": "DeepSeek-R1-Distill-Qwen-7B-Q4_K_M.gguf",
        "quantization": "Q4_K_M",
        "params_label": "7B",
        "is_moe": 0,
        "size_bytes": 4683073920,
        "min_ram_gb": 10.0,
        "min_vram_gb": 6.0,
        "download_url": "https://huggingface.co/bartowski/DeepSeek-R1-Distill-Qwen-7B-GGUF/resolve/main/DeepSeek-R1-Distill-Qwen-7B-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "tier": "reasoning",
    },
    {
        "slug": "qwen2.5-14b-instruct-q4_k_m",
        "display_name": "Qwen 2.5 14B Instruct (Q4_K_M)",
        "filename": "Qwen2.5-14B-Instruct-Q4_K_M.gguf",
        "quantization": "Q4_K_M",
        "params_label": "14B",
        "is_moe": 0,
        "size_bytes": 8988115328,
        "min_ram_gb": 16.0,
        "min_vram_gb": 10.0,
        "download_url": "https://huggingface.co/bartowski/Qwen2.5-14B-Instruct-GGUF/resolve/main/Qwen2.5-14B-Instruct-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "tier": "reasoning",
    },
]


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    username TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    password_hash TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('admin', 'employee')),
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS pairing_codes (
    code TEXT PRIMARY KEY,
    created_by TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    used_at TEXT,
    used_by_node_id TEXT,
    label_hint TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS nodes (
    id TEXT PRIMARY KEY,
    hostname TEXT NOT NULL,
    display_name TEXT NOT NULL,
    lan_ip TEXT NOT NULL,
    worker_port INTEGER NOT NULL DEFAULT 7701,
    token_hash TEXT NOT NULL,
    token_encrypted TEXT NOT NULL DEFAULT '',
    transport TEXT NOT NULL DEFAULT 'http',
    gpu_name TEXT DEFAULT 'CPU',
    gpu_vendor TEXT NOT NULL DEFAULT 'cpu' CHECK(gpu_vendor IN ('nvidia', 'amd', 'intel', 'cpu')),
    backend TEXT NOT NULL DEFAULT 'cpu' CHECK(backend IN ('cuda', 'vulkan', 'cpu')),
    vram_total_mb INTEGER NOT NULL DEFAULT 0,
    vram_free_mb INTEGER NOT NULL DEFAULT 0,
    ram_total_mb INTEGER NOT NULL DEFAULT 0,
    ram_free_mb INTEGER NOT NULL DEFAULT 0,
    cpu_percent REAL NOT NULL DEFAULT 0.0,
    disk_free_gb REAL NOT NULL DEFAULT 0.0,
    idle_seconds INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'idle_ready' CHECK(status IN ('idle_ready', 'busy_user', 'inferring', 'unloaded', 'drained', 'offline')),
    active_jobs INTEGER NOT NULL DEFAULT 0,
    loaded_model TEXT DEFAULT '',
    recommended_ngl INTEGER NOT NULL DEFAULT 0,
    recommended_ctx INTEGER NOT NULL DEFAULT 4096,
    tokens_per_sec_avg REAL NOT NULL DEFAULT 0.0,
    ewma_latency_ms REAL NOT NULL DEFAULT 0.0,
    is_drained INTEGER NOT NULL DEFAULT 0,
    auto_unload_minutes INTEGER NOT NULL DEFAULT 5,
    last_heartbeat_at TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS providers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    provider_type TEXT NOT NULL CHECK(provider_type IN ('openai_compatible', 'anthropic', 'gemini')),
    base_url TEXT NOT NULL,
    model_name TEXT NOT NULL,
    api_key_encrypted TEXT NOT NULL,
    api_key_hint TEXT NOT NULL,
    is_default INTEGER NOT NULL DEFAULT 0,
    is_enabled INTEGER NOT NULL DEFAULT 1,
    max_context_tokens INTEGER NOT NULL DEFAULT 128000,
    last_test_status TEXT DEFAULT 'untested',
    last_test_latency_ms INTEGER DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS models (
    id TEXT PRIMARY KEY,
    slug TEXT NOT NULL UNIQUE,
    display_name TEXT NOT NULL,
    filename TEXT NOT NULL,
    quantization TEXT NOT NULL DEFAULT 'Q4_K_M',
    params_label TEXT NOT NULL DEFAULT '7B',
    is_moe INTEGER NOT NULL DEFAULT 0,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    min_ram_gb REAL NOT NULL DEFAULT 8.0,
    min_vram_gb REAL NOT NULL DEFAULT 4.0,
    download_url TEXT NOT NULL,
    sha256 TEXT DEFAULT '',
    is_cached INTEGER NOT NULL DEFAULT 0,
    is_default_local INTEGER NOT NULL DEFAULT 0,
    local_path TEXT DEFAULT '',
    tier TEXT NOT NULL DEFAULT 'balanced' CHECK(tier IN ('eco', 'balanced', 'reasoning'))
);

CREATE TABLE IF NOT EXISTS policies (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    updated_by TEXT NOT NULL DEFAULT 'system'
);

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL,
    role TEXT NOT NULL CHECK(role IN ('user', 'assistant', 'system')),
    content TEXT NOT NULL,
    attachments_json TEXT DEFAULT '[]',
    route_path TEXT DEFAULT '',
    node_id TEXT DEFAULT '',
    model_used TEXT DEFAULT '',
    redaction_summary_json TEXT DEFAULT '{}',
    ttft_ms INTEGER DEFAULT 0,
    tokens_per_sec REAL DEFAULT 0.0,
    prompt_tokens INTEGER DEFAULT 0,
    completion_tokens INTEGER DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY(conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    timestamp TEXT NOT NULL,
    user_id TEXT DEFAULT '',
    username TEXT DEFAULT '',
    action TEXT NOT NULL,
    route_path TEXT DEFAULT '',
    node_id TEXT DEFAULT '',
    provider_name TEXT DEFAULT '',
    pii_counts_json TEXT DEFAULT '{}',
    scaling_applied INTEGER NOT NULL DEFAULT 0,
    payload_tokens INTEGER NOT NULL DEFAULT 0,
    latency_ms INTEGER NOT NULL DEFAULT 0,
    tokens_per_sec REAL NOT NULL DEFAULT 0.0,
    status TEXT NOT NULL DEFAULT 'ok',
    detail_safe TEXT DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, created_at);
CREATE INDEX IF NOT EXISTS idx_conversations_user ON conversations(user_id, updated_at);
CREATE INDEX IF NOT EXISTS idx_audit_timestamp ON audit_logs(timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_nodes_status ON nodes(status, is_drained);
"""


def get_connection(db_path: Path | None = None) -> sqlite3.Connection:
    path = db_path or config.DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA foreign_keys=ON;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    return conn


@contextmanager
def db_session(db_path: Path | None = None) -> Generator[sqlite3.Connection, None, None]:
    conn = get_connection(db_path)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path | None = None) -> None:
    with _DB_LOCK:
        with db_session(db_path) as conn:
            conn.executescript(SCHEMA_SQL)
            # Idempotent migrations for existing databases
            node_cols = {row["name"] for row in conn.execute("PRAGMA table_info(nodes)").fetchall()}
            if "transport" not in node_cols:
                conn.execute("ALTER TABLE nodes ADD COLUMN transport TEXT NOT NULL DEFAULT 'http'")
            model_cols = {row["name"] for row in conn.execute("PRAGMA table_info(models)").fetchall()}
            if "local_path" not in model_cols:
                conn.execute("ALTER TABLE models ADD COLUMN local_path TEXT DEFAULT ''")
            conn.execute(
                """
                UPDATE models
                SET filename = 'Qwen2.5-7B-Instruct-Q4_K_M.gguf',
                    download_url = 'https://huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF/resolve/main/Qwen2.5-7B-Instruct-Q4_K_M.gguf'
                WHERE slug = 'qwen2.5-7b-instruct-q4_k_m' AND download_url LIKE '%00001-of-00002%'
                """
            )
            now = utc_now_iso()
            for key, value in DEFAULT_POLICIES.items():
                conn.execute(
                    """
                    INSERT OR IGNORE INTO policies (key, value_json, updated_at, updated_by)
                    VALUES (?, ?, ?, 'system')
                    """,
                    (key, json.dumps(value, ensure_ascii=False), now),
                )
            for item in DEFAULT_MODEL_CATALOG:
                cached_path = config.MODELS_CACHE_DIR / item["filename"]
                is_cached = 1 if cached_path.exists() and cached_path.stat().st_size > 0 else 0
                conn.execute(
                    """
                    INSERT OR IGNORE INTO models (
                        id, slug, display_name, filename, quantization, params_label,
                        is_moe, size_bytes, min_ram_gb, min_vram_gb, download_url,
                        sha256, is_cached, is_default_local, tier
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        item["slug"],
                        item["display_name"],
                        item["filename"],
                        item["quantization"],
                        item["params_label"],
                        item["is_moe"],
                        item["size_bytes"],
                        item["min_ram_gb"],
                        item["min_vram_gb"],
                        item["download_url"],
                        item["sha256"],
                        is_cached,
                        item["is_default_local"],
                        item["tier"],
                    ),
                )


def load_all_policies(conn: sqlite3.Connection) -> dict[str, Any]:
    rows = conn.execute("SELECT key, value_json FROM policies").fetchall()
    result = dict(DEFAULT_POLICIES)
    for row in rows:
        try:
            result[row["key"]] = json.loads(row["value_json"])
        except json.JSONDecodeError:
            continue
    return result


def save_policies(conn: sqlite3.Connection, updates: dict[str, Any], updated_by: str) -> dict[str, Any]:
    now = utc_now_iso()
    for key, value in updates.items():
        if key not in DEFAULT_POLICIES:
            continue
        conn.execute(
            """
            INSERT INTO policies (key, value_json, updated_at, updated_by)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = excluded.updated_at,
                updated_by = excluded.updated_by
            """,
            (key, json.dumps(value, ensure_ascii=False), now, updated_by),
        )
    return load_all_policies(conn)
