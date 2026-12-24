from __future__ import annotations

import os
from pathlib import Path

import pytest

from gateway.app import config


@pytest.fixture(autouse=True)
def _sync_db_path_env() -> None:
    env_db = os.environ.get("SIYAJ_DB_PATH")
    if env_db:
        config.DB_PATH = Path(env_db)
    env_data = os.environ.get("SIYAJ_DATA_DIR")
    if env_data:
        config.DATA_DIR = Path(env_data)
