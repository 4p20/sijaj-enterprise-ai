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
    "debug_outbound_payload": False,
    "speculative_acceleration": True,
}


DEFAULT_MODEL_CATALOG: list[dict[str, Any]] = [
    # --- Qwen Family (Primary Arabic + Business + MoE + Vision) ---
    {
        "slug": "qwen2.5-1.5b-instruct-q4_k_m",
        "display_name": "Qwen 2.5 1.5B Instruct (Fast Starter · Q4_K_M)",
        "filename": "qwen2.5-1.5b-instruct-q4_k_m.gguf",
        "family": "Qwen",
        "quantization": "Q4_K_M",
        "params_label": "1.5B",
        "active_params_label": "1.5B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 1117320736,
        "min_ram_gb": 4.0,
        "min_vram_gb": 2.0,
        "download_url": "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 6,
        "quality_tier": "basic",
        "supports_local": 1,
        "tier": "eco",
    },
    {
        "slug": "qwen2.5-3b-instruct-q4_k_m",
        "display_name": "Qwen 2.5 3B Instruct (Q4_K_M)",
        "filename": "qwen2.5-3b-instruct-q4_k_m.gguf",
        "family": "Qwen",
        "quantization": "Q4_K_M",
        "params_label": "3B",
        "active_params_label": "3B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 2104932768,
        "min_ram_gb": 6.0,
        "min_vram_gb": 3.0,
        "download_url": "https://huggingface.co/Qwen/Qwen2.5-3B-Instruct-GGUF/resolve/main/qwen2.5-3b-instruct-q4_k_m.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 1,
        "arabic_score": 7,
        "quality_tier": "basic",
        "supports_local": 1,
        "tier": "eco",
    },
    {
        "slug": "qwen2.5-7b-instruct-q4_k_m",
        "display_name": "Qwen 2.5 7B Instruct (Q4_K_M)",
        "filename": "Qwen2.5-7B-Instruct-Q4_K_M.gguf",
        "family": "Qwen",
        "quantization": "Q4_K_M",
        "params_label": "7B",
        "active_params_label": "7B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 4683074240,
        "min_ram_gb": 10.0,
        "min_vram_gb": 6.0,
        "download_url": "https://huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF/resolve/main/Qwen2.5-7B-Instruct-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 8,
        "quality_tier": "balanced",
        "supports_local": 1,
        "tier": "balanced",
    },
    {
        "slug": "qwen2.5-14b-instruct-q4_k_m",
        "display_name": "Qwen 2.5 14B Instruct (Q4_K_M)",
        "filename": "Qwen2.5-14B-Instruct-Q4_K_M.gguf",
        "family": "Qwen",
        "quantization": "Q4_K_M",
        "params_label": "14B",
        "active_params_label": "14B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 8988110976,
        "min_ram_gb": 14.0,
        "min_vram_gb": 10.5,
        "download_url": "https://huggingface.co/bartowski/Qwen2.5-14B-Instruct-GGUF/resolve/main/Qwen2.5-14B-Instruct-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 9,
        "quality_tier": "high",
        "supports_local": 1,
        "tier": "balanced",
    },
    {
        "slug": "qwen2.5-32b-instruct-q4_k_m",
        "display_name": "Qwen 2.5 32B Instruct (Q4_K_M)",
        "filename": "Qwen2.5-32B-Instruct-Q4_K_M.gguf",
        "family": "Qwen",
        "quantization": "Q4_K_M",
        "params_label": "32B",
        "active_params_label": "32B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 19851336576,
        "min_ram_gb": 24.0,
        "min_vram_gb": 20.0,
        "download_url": "https://huggingface.co/bartowski/Qwen2.5-32B-Instruct-GGUF/resolve/main/Qwen2.5-32B-Instruct-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 10,
        "quality_tier": "reasoning",
        "supports_local": 1,
        "tier": "reasoning",
    },
    {
        "slug": "qwen3-14b-q4_k_m",
        "display_name": "Qwen 3 14B (Q4_K_M)",
        "filename": "Qwen3-14B-Q4_K_M.gguf",
        "family": "Qwen",
        "quantization": "Q4_K_M",
        "params_label": "14B",
        "active_params_label": "14B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 9001753984,
        "min_ram_gb": 14.0,
        "min_vram_gb": 10.5,
        "download_url": "https://huggingface.co/unsloth/Qwen3-14B-GGUF/resolve/main/Qwen3-14B-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 9,
        "quality_tier": "high",
        "supports_local": 1,
        "tier": "reasoning",
    },
    {
        "slug": "qwen3-30b-a3b-q4_k_m",
        "display_name": "Qwen 3 30B-A3B MoE (Q4_K_M)",
        "filename": "Qwen3-30B-A3B-Q4_K_M.gguf",
        "family": "Qwen",
        "quantization": "Q4_K_M",
        "params_label": "30B-A3B",
        "active_params_label": "3B",
        "is_moe": 1,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 18556686912,
        "min_ram_gb": 22.0,
        "min_vram_gb": 19.5,
        "download_url": "https://huggingface.co/unsloth/Qwen3-30B-A3B-GGUF/resolve/main/Qwen3-30B-A3B-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 10,
        "quality_tier": "reasoning",
        "supports_local": 1,
        "tier": "reasoning",
    },
    {
        "slug": "qwen3.5-27b-q4_k_m",
        "display_name": "Qwen 3.5 27B (Q4_K_M)",
        "filename": "Qwen3.5-27B-Q4_K_M.gguf",
        "family": "Qwen",
        "quantization": "Q4_K_M",
        "params_label": "27B",
        "active_params_label": "27B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 16740812704,
        "min_ram_gb": 20.0,
        "min_vram_gb": 18.0,
        "download_url": "https://huggingface.co/unsloth/Qwen3.5-27B-GGUF/resolve/main/Qwen3.5-27B-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 10,
        "quality_tier": "high",
        "supports_local": 1,
        "tier": "reasoning",
    },
    {
        "slug": "qwen3.6-27b-q4_k_m",
        "display_name": "Qwen 3.6 27B (Q4_K_M)",
        "filename": "Qwen3.6-27B-Q4_K_M.gguf",
        "family": "Qwen",
        "quantization": "Q4_K_M",
        "params_label": "27B",
        "active_params_label": "27B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 16817244384,
        "min_ram_gb": 20.0,
        "min_vram_gb": 18.0,
        "download_url": "https://huggingface.co/unsloth/Qwen3.6-27B-GGUF/resolve/main/Qwen3.6-27B-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 10,
        "quality_tier": "reasoning",
        "supports_local": 1,
        "tier": "reasoning",
    },
    {
        "slug": "qwen3.8-27b-q4_k_m",
        "display_name": "Qwen 3.8 27B (UD-Q4_K_M)",
        "filename": "Qwen3.8-27B-UD-Q4_K_M.gguf",
        "family": "Qwen",
        "quantization": "UD-Q4_K_M",
        "params_label": "27B",
        "active_params_label": "27B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 16564259744,
        "min_ram_gb": 20.0,
        "min_vram_gb": 17.5,
        "download_url": "https://huggingface.co/unsloth/Qwen3.8-27B-GGUF/resolve/main/Qwen3.8-27B-UD-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 10,
        "quality_tier": "reasoning",
        "supports_local": 1,
        "tier": "reasoning",
    },
    {
        "slug": "qwen3-32b-q4_k_m",
        "display_name": "Qwen 3 32B (Q4_K_M)",
        "filename": "Qwen3-32B-Q4_K_M.gguf",
        "family": "Qwen",
        "quantization": "Q4_K_M",
        "params_label": "32B",
        "active_params_label": "32B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 19762150048,
        "min_ram_gb": 24.0,
        "min_vram_gb": 20.5,
        "download_url": "https://huggingface.co/unsloth/Qwen3-32B-GGUF/resolve/main/Qwen3-32B-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 10,
        "quality_tier": "reasoning",
        "supports_local": 1,
        "tier": "reasoning",
    },
    {
        "slug": "qwen2.5-coder-32b-q4_k_m",
        "display_name": "Qwen 2.5 Coder 32B Instruct (Q4_K_M)",
        "filename": "Qwen2.5-Coder-32B-Instruct-Q4_K_M.gguf",
        "family": "Qwen",
        "quantization": "Q4_K_M",
        "params_label": "32B",
        "active_params_label": "32B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 19851336672,
        "min_ram_gb": 24.0,
        "min_vram_gb": 20.5,
        "download_url": "https://huggingface.co/bartowski/Qwen2.5-Coder-32B-Instruct-GGUF/resolve/main/Qwen2.5-Coder-32B-Instruct-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 9,
        "quality_tier": "reasoning",
        "supports_local": 1,
        "tier": "reasoning",
    },
    {
        "slug": "qwen2.5-vl-7b-instruct-q4_k_m",
        "display_name": "Qwen 2.5 VL 7B Vision + OCR (Q4_K_M + mmproj)",
        "filename": "Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf",
        "family": "Qwen",
        "quantization": "Q4_K_M",
        "params_label": "7B",
        "active_params_label": "7B",
        "is_moe": 0,
        "is_vision": 1,
        "mmproj_filename": "mmproj-F16.gguf",
        "mmproj_url": "https://huggingface.co/unsloth/Qwen2.5-VL-7B-Instruct-GGUF/resolve/main/mmproj-F16.gguf",
        "size_bytes": 4683072384,
        "min_ram_gb": 10.0,
        "min_vram_gb": 7.0,
        "download_url": "https://huggingface.co/unsloth/Qwen2.5-VL-7B-Instruct-GGUF/resolve/main/Qwen2.5-VL-7B-Instruct-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 8,
        "quality_tier": "balanced",
        "supports_local": 1,
        "tier": "balanced",
    },
    # --- DeepSeek Family (Reasoning & Coding/Math) ---
    {
        "slug": "deepseek-r1-distill-qwen-7b-q4_k_m",
        "display_name": "DeepSeek R1 Distill Qwen 7B (Q4_K_M)",
        "filename": "DeepSeek-R1-Distill-Qwen-7B-Q4_K_M.gguf",
        "family": "DeepSeek",
        "quantization": "Q4_K_M",
        "params_label": "7B",
        "active_params_label": "7B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 4683073504,
        "min_ram_gb": 10.0,
        "min_vram_gb": 6.0,
        "download_url": "https://huggingface.co/bartowski/DeepSeek-R1-Distill-Qwen-7B-GGUF/resolve/main/DeepSeek-R1-Distill-Qwen-7B-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 7,
        "quality_tier": "reasoning",
        "supports_local": 1,
        "tier": "reasoning",
    },
    {
        "slug": "deepseek-r1-distill-qwen-14b-q4_k_m",
        "display_name": "DeepSeek R1 Distill Qwen 14B (Q4_K_M)",
        "filename": "DeepSeek-R1-Distill-Qwen-14B-Q4_K_M.gguf",
        "family": "DeepSeek",
        "quantization": "Q4_K_M",
        "params_label": "14B",
        "active_params_label": "14B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 8988110240,
        "min_ram_gb": 14.0,
        "min_vram_gb": 10.5,
        "download_url": "https://huggingface.co/bartowski/DeepSeek-R1-Distill-Qwen-14B-GGUF/resolve/main/DeepSeek-R1-Distill-Qwen-14B-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 8,
        "quality_tier": "reasoning",
        "supports_local": 1,
        "tier": "reasoning",
    },
    {
        "slug": "deepseek-r1-distill-qwen-32b-q4_k_m",
        "display_name": "DeepSeek R1 Distill Qwen 32B (Q4_K_M)",
        "filename": "DeepSeek-R1-Distill-Qwen-32B-Q4_K_M.gguf",
        "family": "DeepSeek",
        "quantization": "Q4_K_M",
        "params_label": "32B",
        "active_params_label": "32B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 19851335840,
        "min_ram_gb": 24.0,
        "min_vram_gb": 20.0,
        "download_url": "https://huggingface.co/bartowski/DeepSeek-R1-Distill-Qwen-32B-GGUF/resolve/main/DeepSeek-R1-Distill-Qwen-32B-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 9,
        "quality_tier": "reasoning",
        "supports_local": 1,
        "tier": "reasoning",
    },
    # --- Meta Llama Family ---
    {
        "slug": "llama-3.2-3b-instruct-q4_k_m",
        "display_name": "Llama 3.2 3B Instruct (Q4_K_M)",
        "filename": "Llama-3.2-3B-Instruct-Q4_K_M.gguf",
        "family": "Llama",
        "quantization": "Q4_K_M",
        "params_label": "3B",
        "active_params_label": "3B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 2019377696,
        "min_ram_gb": 6.0,
        "min_vram_gb": 3.0,
        "download_url": "https://huggingface.co/bartowski/Llama-3.2-3B-Instruct-GGUF/resolve/main/Llama-3.2-3B-Instruct-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 5,
        "quality_tier": "basic",
        "supports_local": 1,
        "tier": "eco",
    },
    {
        "slug": "llama-3.1-8b-instruct-q4_k_m",
        "display_name": "Llama 3.1 8B Instruct (Q4_K_M)",
        "filename": "Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf",
        "family": "Llama",
        "quantization": "Q4_K_M",
        "params_label": "8B",
        "active_params_label": "8B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 4920739232,
        "min_ram_gb": 10.0,
        "min_vram_gb": 6.0,
        "download_url": "https://huggingface.co/bartowski/Meta-Llama-3.1-8B-Instruct-GGUF/resolve/main/Meta-Llama-3.1-8B-Instruct-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 6,
        "quality_tier": "balanced",
        "supports_local": 1,
        "tier": "balanced",
    },
    # --- Google Gemma Family ---
    {
        "slug": "gemma-2-9b-it-q4_k_m",
        "display_name": "Gemma 2 9B IT (Q4_K_M)",
        "filename": "gemma-2-9b-it-Q4_K_M.gguf",
        "family": "Gemma",
        "quantization": "Q4_K_M",
        "params_label": "9B",
        "active_params_label": "9B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 5761057728,
        "min_ram_gb": 10.0,
        "min_vram_gb": 7.0,
        "download_url": "https://huggingface.co/bartowski/gemma-2-9b-it-GGUF/resolve/main/gemma-2-9b-it-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 8,
        "quality_tier": "balanced",
        "supports_local": 1,
        "tier": "balanced",
    },
    {
        "slug": "gemma-3-12b-it-q4_k_m",
        "display_name": "Gemma 3 12B IT (Q4_K_M)",
        "filename": "gemma-3-12b-it-Q4_K_M.gguf",
        "family": "Gemma",
        "quantization": "Q4_K_M",
        "params_label": "12B",
        "active_params_label": "12B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 7300778336,
        "min_ram_gb": 12.0,
        "min_vram_gb": 8.5,
        "download_url": "https://huggingface.co/unsloth/gemma-3-12b-it-GGUF/resolve/main/gemma-3-12b-it-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 9,
        "quality_tier": "high",
        "supports_local": 1,
        "tier": "balanced",
    },
    {
        "slug": "gemma-3-27b-it-q4_k_m",
        "display_name": "Gemma 3 27B IT (Q4_K_M)",
        "filename": "gemma-3-27b-it-Q4_K_M.gguf",
        "family": "Gemma",
        "quantization": "Q4_K_M",
        "params_label": "27B",
        "active_params_label": "27B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 16546688736,
        "min_ram_gb": 20.0,
        "min_vram_gb": 17.5,
        "download_url": "https://huggingface.co/unsloth/gemma-3-27b-it-GGUF/resolve/main/gemma-3-27b-it-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 9,
        "quality_tier": "high",
        "supports_local": 1,
        "tier": "reasoning",
    },
    # --- Mistral Family ---
    {
        "slug": "mistral-nemo-12b-q4_k_m",
        "display_name": "Mistral Nemo 12B Instruct (Q4_K_M)",
        "filename": "Mistral-Nemo-Instruct-2407-Q4_K_M.gguf",
        "family": "Mistral",
        "quantization": "Q4_K_M",
        "params_label": "12B",
        "active_params_label": "12B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 7477208192,
        "min_ram_gb": 12.0,
        "min_vram_gb": 8.5,
        "download_url": "https://huggingface.co/bartowski/Mistral-Nemo-Instruct-2407-GGUF/resolve/main/Mistral-Nemo-Instruct-2407-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 7,
        "quality_tier": "high",
        "supports_local": 1,
        "tier": "balanced",
    },
    {
        "slug": "mistral-small-24b-q4_k_m",
        "display_name": "Mistral Small 24B Instruct 2501 (Q4_K_M)",
        "filename": "Mistral-Small-24B-Instruct-2501-Q4_K_M.gguf",
        "family": "Mistral",
        "quantization": "Q4_K_M",
        "params_label": "24B",
        "active_params_label": "24B",
        "is_moe": 0,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 14333908672,
        "min_ram_gb": 18.0,
        "min_vram_gb": 15.5,
        "download_url": "https://huggingface.co/bartowski/Mistral-Small-24B-Instruct-2501-GGUF/resolve/main/Mistral-Small-24B-Instruct-2501-Q4_K_M.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 8,
        "quality_tier": "high",
        "supports_local": 1,
        "tier": "balanced",
    },
    # --- Moonshot Kimi Family (MoE Open-Weight + Cloud API Preset in Providers) ---
    {
        "slug": "kimi-linear-48b-a3b-iq4_xs",
        "display_name": "Kimi Linear 48B-A3B Instruct (IQ4_XS MoE)",
        "filename": "moonshotai_Kimi-Linear-48B-A3B-Instruct-IQ4_XS.gguf",
        "family": "Kimi",
        "quantization": "IQ4_XS",
        "params_label": "48B-A3B",
        "active_params_label": "3B",
        "is_moe": 1,
        "is_vision": 0,
        "mmproj_filename": "",
        "mmproj_url": "",
        "size_bytes": 26464880288,
        "min_ram_gb": 28.0,
        "min_vram_gb": 20.0,
        "download_url": "https://huggingface.co/bartowski/moonshotai_Kimi-Linear-48B-A3B-Instruct-GGUF/resolve/main/moonshotai_Kimi-Linear-48B-A3B-Instruct-IQ4_XS.gguf",
        "sha256": "",
        "is_cached": 0,
        "is_default_local": 0,
        "arabic_score": 8,
        "quality_tier": "reasoning",
        "supports_local": 1,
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
    family TEXT NOT NULL DEFAULT 'Qwen',
    active_params_label TEXT DEFAULT '',
    is_vision INTEGER NOT NULL DEFAULT 0,
    mmproj_filename TEXT DEFAULT '',
    mmproj_url TEXT DEFAULT '',
    arabic_score INTEGER NOT NULL DEFAULT 7,
    quality_tier TEXT NOT NULL DEFAULT 'balanced',
    supports_local INTEGER NOT NULL DEFAULT 1,
    tier TEXT NOT NULL DEFAULT 'balanced' CHECK(tier IN ('eco', 'balanced', 'reasoning'))
);

CREATE TABLE IF NOT EXISTS knowledge_docs (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    filename TEXT NOT NULL,
    source_type TEXT NOT NULL DEFAULT 'upload',
    is_active INTEGER NOT NULL DEFAULT 1,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    char_count INTEGER NOT NULL DEFAULT 0,
    created_by TEXT NOT NULL DEFAULT 'system',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS knowledge_chunks (
    id TEXT PRIMARY KEY,
    doc_id TEXT NOT NULL,
    chunk_index INTEGER NOT NULL,
    content TEXT NOT NULL,
    content_norm TEXT NOT NULL,
    token_count INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY(doc_id) REFERENCES knowledge_docs(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_kchunks_doc ON knowledge_chunks(doc_id, chunk_index);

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

CREATE TABLE IF NOT EXISTS user_email_accounts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL UNIQUE,
    email_address TEXT NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    provider_preset TEXT NOT NULL DEFAULT 'gmail' CHECK(provider_preset IN ('gmail', 'outlook', 'outlook_oauth', 'custom')),
    smtp_host TEXT NOT NULL DEFAULT '',
    smtp_port INTEGER NOT NULL DEFAULT 587,
    smtp_security TEXT NOT NULL DEFAULT 'starttls' CHECK(smtp_security IN ('starttls', 'ssl')),
    imap_host TEXT NOT NULL DEFAULT '',
    imap_port INTEGER NOT NULL DEFAULT 993,
    imap_security TEXT NOT NULL DEFAULT 'ssl' CHECK(imap_security IN ('ssl', 'starttls')),
    encrypted_password TEXT NOT NULL DEFAULT '',
    oauth_client_id TEXT NOT NULL DEFAULT '',
    oauth_tenant_id TEXT NOT NULL DEFAULT 'common',
    encrypted_access_token TEXT NOT NULL DEFAULT '',
    encrypted_refresh_token TEXT NOT NULL DEFAULT '',
    token_expires_at TEXT,
    auth_status TEXT NOT NULL DEFAULT 'unverified' CHECK(auth_status IN ('unverified', 'verified', 'failed')),
    is_active INTEGER NOT NULL DEFAULT 1,
    last_verified_at TEXT,
    last_sync_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS email_drafts (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    conversation_id TEXT DEFAULT '',
    message_id TEXT DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending_approval' CHECK(status IN ('pending_approval', 'sending', 'approved_sent', 'rejected', 'failed')),
    to_addresses TEXT NOT NULL DEFAULT '[]',
    cc_addresses TEXT NOT NULL DEFAULT '[]',
    subject TEXT NOT NULL DEFAULT '',
    body_text TEXT NOT NULL DEFAULT '',
    in_reply_to_message_id TEXT,
    sent_message_id TEXT,
    error_message TEXT DEFAULT '',
    created_at TEXT NOT NULL,
    approved_at TEXT,
    sent_at TEXT,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS tracked_email_threads (
    id TEXT PRIMARY KEY,
    user_id TEXT NOT NULL,
    draft_id TEXT DEFAULT '',
    subject TEXT NOT NULL DEFAULT '',
    recipient_email TEXT NOT NULL DEFAULT '',
    rfc_message_id TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'awaiting_reply' CHECK(status IN ('awaiting_reply', 'replied', 'closed')),
    reply_count INTEGER NOT NULL DEFAULT 0,
    has_unread_reply INTEGER NOT NULL DEFAULT 0,
    latest_reply_from TEXT DEFAULT '',
    latest_reply_date TEXT DEFAULT '',
    latest_reply_preview_encrypted TEXT DEFAULT '',
    last_checked_at TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_email_drafts_user ON email_drafts(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_email_drafts_status ON email_drafts(user_id, status);
CREATE INDEX IF NOT EXISTS idx_tracked_email_user ON tracked_email_threads(user_id, status, created_at DESC);

CREATE TABLE IF NOT EXISTS audit_runs (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL UNIQUE,
    module TEXT NOT NULL CHECK(module IN ('war_room', 'radar', 'email_hitl', 'chat')),
    user_id TEXT NOT NULL DEFAULT '',
    username TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    timestamp TEXT NOT NULL,
    routing_mode TEXT NOT NULL DEFAULT 'local',
    route_path TEXT NOT NULL DEFAULT 'LOCAL_LAN',
    model_used TEXT NOT NULL DEFAULT '',
    privacy_summary_json TEXT NOT NULL DEFAULT '{}',
    masked_payload_snapshot TEXT NOT NULL DEFAULT '',
    local_preview_encrypted TEXT NOT NULL DEFAULT '',
    verified_facts_json TEXT NOT NULL DEFAULT '[]',
    verification_status TEXT NOT NULL DEFAULT 'PENDING',
    verification_report_json TEXT NOT NULL DEFAULT '{}',
    telemetry_json TEXT NOT NULL DEFAULT '{}',
    result_summary_json TEXT NOT NULL DEFAULT '{}',
    hitl_draft_id TEXT DEFAULT '',
    hitl_decision TEXT DEFAULT '',
    hitl_actor TEXT DEFAULT '',
    hitl_decided_at TEXT DEFAULT ''
);

CREATE TABLE IF NOT EXISTS audit_events (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL,
    step_order INTEGER NOT NULL DEFAULT 0,
    stage_key TEXT NOT NULL,
    stage_title TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'ok',
    timestamp TEXT NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    payload_json TEXT NOT NULL DEFAULT '{}',
    encrypted_local_json TEXT NOT NULL DEFAULT '',
    FOREIGN KEY(run_id) REFERENCES audit_runs(run_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_audit_runs_ts ON audit_runs(timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_audit_runs_user ON audit_runs(user_id, timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_audit_runs_module ON audit_runs(module, timestamp DESC);
CREATE INDEX IF NOT EXISTS idx_audit_events_run ON audit_events(run_id, step_order ASC);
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
            model_migrations = [
                ("local_path", "TEXT DEFAULT ''"),
                ("family", "TEXT NOT NULL DEFAULT 'Qwen'"),
                ("active_params_label", "TEXT DEFAULT ''"),
                ("is_vision", "INTEGER NOT NULL DEFAULT 0"),
                ("mmproj_filename", "TEXT DEFAULT ''"),
                ("mmproj_url", "TEXT DEFAULT ''"),
                ("arabic_score", "INTEGER NOT NULL DEFAULT 7"),
                ("quality_tier", "TEXT NOT NULL DEFAULT 'balanced'"),
                ("supports_local", "INTEGER NOT NULL DEFAULT 1"),
            ]
            for col_name, col_def in model_migrations:
                if col_name not in model_cols:
                    conn.execute(f"ALTER TABLE models ADD COLUMN {col_name} {col_def}")
            # Migrate existing user_email_accounts table to allow 'outlook_oauth' and OAuth/auth_status columns
            email_ddl_row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='user_email_accounts'"
            ).fetchone()
            email_ddl = str(email_ddl_row["sql"]) if email_ddl_row and email_ddl_row["sql"] else ""
            if email_ddl and "outlook_oauth" not in email_ddl:
                conn.execute("PRAGMA foreign_keys=OFF;")
                try:
                    conn.execute(
                        """
                        CREATE TABLE user_email_accounts_new (
                            id TEXT PRIMARY KEY,
                            user_id TEXT NOT NULL UNIQUE,
                            email_address TEXT NOT NULL,
                            display_name TEXT NOT NULL DEFAULT '',
                            provider_preset TEXT NOT NULL DEFAULT 'gmail' CHECK(provider_preset IN ('gmail', 'outlook', 'outlook_oauth', 'custom')),
                            smtp_host TEXT NOT NULL DEFAULT '',
                            smtp_port INTEGER NOT NULL DEFAULT 587,
                            smtp_security TEXT NOT NULL DEFAULT 'starttls' CHECK(smtp_security IN ('starttls', 'ssl')),
                            imap_host TEXT NOT NULL DEFAULT '',
                            imap_port INTEGER NOT NULL DEFAULT 993,
                            imap_security TEXT NOT NULL DEFAULT 'ssl' CHECK(imap_security IN ('ssl', 'starttls')),
                            encrypted_password TEXT NOT NULL DEFAULT '',
                            oauth_client_id TEXT NOT NULL DEFAULT '',
                            oauth_tenant_id TEXT NOT NULL DEFAULT 'common',
                            encrypted_access_token TEXT NOT NULL DEFAULT '',
                            encrypted_refresh_token TEXT NOT NULL DEFAULT '',
                            token_expires_at TEXT,
                            auth_status TEXT NOT NULL DEFAULT 'unverified' CHECK(auth_status IN ('unverified', 'verified', 'failed')),
                            is_active INTEGER NOT NULL DEFAULT 1,
                            last_verified_at TEXT,
                            last_sync_at TEXT,
                            created_at TEXT NOT NULL,
                            updated_at TEXT NOT NULL,
                            FOREIGN KEY(user_id) REFERENCES users(id) ON DELETE CASCADE
                        );
                        """
                    )
                    conn.execute(
                        """
                        INSERT INTO user_email_accounts_new (
                            id, user_id, email_address, display_name, provider_preset,
                            smtp_host, smtp_port, smtp_security,
                            imap_host, imap_port, imap_security,
                            encrypted_password, is_active, last_verified_at, last_sync_at,
                            created_at, updated_at, auth_status
                        )
                        SELECT
                            id, user_id, email_address, display_name, provider_preset,
                            smtp_host, smtp_port, smtp_security,
                            imap_host, imap_port, imap_security,
                            encrypted_password, is_active, last_verified_at, last_sync_at,
                            created_at, updated_at,
                            CASE WHEN last_verified_at IS NOT NULL AND last_verified_at != '' THEN 'verified' ELSE 'unverified' END
                        FROM user_email_accounts;
                        """
                    )
                    conn.execute("DROP TABLE user_email_accounts;")
                    conn.execute("ALTER TABLE user_email_accounts_new RENAME TO user_email_accounts;")
                finally:
                    conn.execute("PRAGMA foreign_keys=ON;")
            else:
                ea_cols = {row["name"] for row in conn.execute("PRAGMA table_info(user_email_accounts)").fetchall()}
                for col_name, col_def in (
                    ("oauth_client_id", "TEXT NOT NULL DEFAULT ''"),
                    ("oauth_tenant_id", "TEXT NOT NULL DEFAULT 'common'"),
                    ("encrypted_access_token", "TEXT NOT NULL DEFAULT ''"),
                    ("encrypted_refresh_token", "TEXT NOT NULL DEFAULT ''"),
                    ("token_expires_at", "TEXT"),
                    ("auth_status", "TEXT NOT NULL DEFAULT 'unverified'"),
                ):
                    if col_name not in ea_cols:
                        conn.execute(f"ALTER TABLE user_email_accounts ADD COLUMN {col_name} {col_def}")
            # Create FTS5 virtual table safely if supported by SQLite build
            try:
                conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_chunks_fts "
                    "USING fts5(chunk_id UNINDEXED, doc_id UNINDEXED, content_norm);"
                )
            except sqlite3.OperationalError:
                pass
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
                        sha256, is_cached, is_default_local, tier,
                        family, active_params_label, is_vision, mmproj_filename,
                        mmproj_url, arabic_score, quality_tier, supports_local
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                        item.get("family", "Qwen"),
                        item.get("active_params_label", item["params_label"]),
                        item.get("is_vision", 0),
                        item.get("mmproj_filename", ""),
                        item.get("mmproj_url", ""),
                        item.get("arabic_score", 7),
                        item.get("quality_tier", "balanced"),
                        item.get("supports_local", 1),
                    ),
                )
                # Keep catalog metadata fresh for existing slugs without clobbering is_cached/is_default_local
                conn.execute(
                    """
                    UPDATE models SET
                        family = ?,
                        active_params_label = ?,
                        is_moe = ?,
                        is_vision = ?,
                        mmproj_filename = ?,
                        mmproj_url = ?,
                        arabic_score = ?,
                        quality_tier = ?,
                        supports_local = ?,
                        min_ram_gb = ?,
                        min_vram_gb = ?,
                        download_url = CASE WHEN is_cached = 0 THEN ? ELSE download_url END,
                        size_bytes = CASE WHEN is_cached = 0 THEN ? ELSE size_bytes END
                    WHERE slug = ?
                    """,
                    (
                        item.get("family", "Qwen"),
                        item.get("active_params_label", item["params_label"]),
                        item["is_moe"],
                        item.get("is_vision", 0),
                        item.get("mmproj_filename", ""),
                        item.get("mmproj_url", ""),
                        item.get("arabic_score", 7),
                        item.get("quality_tier", "balanced"),
                        item.get("supports_local", 1),
                        item["min_ram_gb"],
                        item["min_vram_gb"],
                        item["download_url"],
                        item["size_bytes"],
                        item["slug"],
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
