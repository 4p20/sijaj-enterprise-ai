from __future__ import annotations

from gateway.app.db import DEFAULT_MODEL_CATALOG, db_session, init_db
from gateway.app.services.model_advisor import advise_catalog

EXPECTED_NEW_SLUGS = {
    "qwen3.8-27b-q4_k_m",
    "qwen3.6-27b-q4_k_m",
    "qwen3.5-27b-q4_k_m",
    "qwen3-30b-a3b-q4_k_m",
    "qwen3-32b-q4_k_m",
    "qwen2.5-32b-instruct-q4_k_m",
    "qwen2.5-coder-32b-q4_k_m",
    "qwen2.5-vl-7b-instruct-q4_k_m",
    "deepseek-r1-distill-qwen-32b-q4_k_m",
    "gemma-3-27b-it-q4_k_m",
    "mistral-small-24b-q4_k_m",
}


def test_catalog_contains_24b_32b_and_moe_models():
    init_db()
    with db_session() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM models").fetchall()]
    by_slug = {r["slug"]: r for r in rows}

    for slug in EXPECTED_NEW_SLUGS:
        assert slug in by_slug, f"Missing expected catalog model: {slug}"
        m = by_slug[slug]
        assert m["download_url"].startswith("https://huggingface.co/")
        assert m["download_url"].endswith(".gguf")
        assert "00001-of-" not in m["download_url"], f"Sharded GGUF URL found for {slug}"
        assert m["size_bytes"] > 1_000_000_000

    # Vision model must include mmproj
    vl = by_slug["qwen2.5-vl-7b-instruct-q4_k_m"]
    assert vl["is_vision"] == 1
    assert vl["mmproj_filename"] == "mmproj-F16.gguf"
    assert vl["mmproj_url"].startswith("https://huggingface.co/")


def test_model_advisor_20gb_vram_24gb_ram():
    hw_20_24 = {
        "backend": "vulkan",
        "vram_total_mb": 20464,
        "ram_total_mb": 24576,
    }
    advised = {m["slug"]: m["advisor"] for m in advise_catalog(DEFAULT_MODEL_CATALOG, hw_20_24)}

    # 24B-27B & Qwen3-30B-A3B MoE fit cleanly in 20GB VRAM
    for slug in (
        "mistral-small-24b-q4_k_m",
        "gemma-3-27b-it-q4_k_m",
        "qwen3.5-27b-q4_k_m",
        "qwen3.6-27b-q4_k_m",
        "qwen3.8-27b-q4_k_m",
        "qwen3-30b-a3b-q4_k_m",
    ):
        assert advised[slug]["memory_fit"] == "VRAM_FIT", f"{slug}: {advised[slug]}"
        assert advised[slug]["fit_status"] in ("optimal", "good")

    # 32B models MUST be HYBRID_FIT on 20GB VRAM + 24GB RAM (NEVER TOO_LARGE!)
    for slug in (
        "qwen3-32b-q4_k_m",
        "qwen2.5-32b-instruct-q4_k_m",
        "qwen2.5-coder-32b-q4_k_m",
        "deepseek-r1-distill-qwen-32b-q4_k_m",
    ):
        assert advised[slug]["memory_fit"] == "HYBRID_FIT", f"{slug}: {advised[slug]}"
        assert advised[slug]["fit_status"] in ("good", "tight")
        assert 0.5 < advised[slug]["recommended_ngl_ratio"] < 1.0
