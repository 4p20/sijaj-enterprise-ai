from __future__ import annotations

import json
import os
import socket
from dataclasses import asdict, dataclass
from pathlib import Path

WORKER_ROOT = Path(__file__).resolve().parent
CONFIG_FILE = Path(os.environ.get("SIYAJ_WORKER_CONFIG", str(WORKER_ROOT / "node_config.json")))
BIN_DIR = WORKER_ROOT / "bin"
MODELS_DIR = WORKER_ROOT / "models"
BIN_DIR.mkdir(parents=True, exist_ok=True)
MODELS_DIR.mkdir(parents=True, exist_ok=True)


@dataclass
class WorkerConfig:
    node_id: str = ""
    node_token: str = ""
    gateway_url: str = "http://127.0.0.1:7700"
    display_name: str = ""
    worker_port: int = 7701
    llama_port: int = 18080
    auto_unload_minutes: int = 5
    idle_threshold_seconds: int = 60
    ram_reserve_mb: int = 4096
    default_model: str = ""

    def is_paired(self) -> bool:
        return bool(self.node_id and self.node_token and self.gateway_url)


def load_worker_config() -> WorkerConfig:
    if CONFIG_FILE.exists():
        try:
            data = json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
            cfg = WorkerConfig(
                node_id=data.get("node_id", ""),
                node_token=data.get("node_token", ""),
                gateway_url=data.get("gateway_url", "http://127.0.0.1:7700").rstrip("/"),
                display_name=data.get("display_name", socket.gethostname()),
                worker_port=int(data.get("worker_port", 7701)),
                llama_port=int(data.get("llama_port", 18080)),
                auto_unload_minutes=int(data.get("auto_unload_minutes", 5)),
                idle_threshold_seconds=int(data.get("idle_threshold_seconds", 60)),
                ram_reserve_mb=int(data.get("ram_reserve_mb", 4096)),
                default_model=data.get("default_model", ""),
            )
            return cfg
        except Exception:
            pass
    return WorkerConfig(display_name=socket.gethostname())


def save_worker_config(cfg: WorkerConfig) -> None:
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(asdict(cfg), indent=2, ensure_ascii=False), encoding="utf-8")
