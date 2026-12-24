from __future__ import annotations

from gateway.app.services.model_advisor import advise_catalog

SAMPLE_MODELS = [
    {
        "slug": "qwen2.5-3b",
        "params_label": "3B",
        "active_params_label": "3B",
        "size_bytes": 2104932768,
        "is_moe": False,
        "is_vision": False,
        "arabic_score": 7,
        "quality_tier": "basic",
    },
    {
        "slug": "qwen2.5-14b",
        "params_label": "14B",
        "active_params_label": "14B",
        "size_bytes": 8988110976,
        "is_moe": False,
        "is_vision": False,
        "arabic_score": 9,
        "quality_tier": "high",
    },
    {
        "slug": "kimi-48b-a3b",
        "params_label": "48B-A3B",
        "active_params_label": "3B",
        "size_bytes": 26464880288,
        "is_moe": True,
        "is_vision": False,
        "arabic_score": 8,
        "quality_tier": "reasoning",
    },
]


def test_model_advisor_three_hardware_profiles():
    # Profile 1: 16GB RAM CPU-only laptop
    cpu_hw = {"backend": "cpu", "vram_total_mb": 0, "ram_total_mb": 16384}
    cpu_res = {m["slug"]: m["advisor"] for m in advise_catalog(SAMPLE_MODELS, cpu_hw)}
    assert cpu_res["qwen2.5-3b"]["memory_fit"] == "CPU_ONLY"
    assert cpu_res["kimi-48b-a3b"]["memory_fit"] == "TOO_LARGE"
    assert cpu_res["kimi-48b-a3b"]["fit_status"] == "unsupported"

    # Profile 2: 32GB RAM + 6GB VRAM laptop
    mid_hw = {"backend": "cuda", "vram_total_mb": 6144, "ram_total_mb": 32768}
    mid_res = {m["slug"]: m["advisor"] for m in advise_catalog(SAMPLE_MODELS, mid_hw)}
    assert mid_res["qwen2.5-3b"]["memory_fit"] == "VRAM_FIT"
    assert mid_res["qwen2.5-14b"]["memory_fit"] == "HYBRID_FIT"
    assert mid_res["kimi-48b-a3b"]["memory_fit"] == "HYBRID_FIT"

    # Profile 3: 24GB RAM + 20GB VRAM AMD RX 7900 XT (user's PC)
    rx_hw = {"backend": "vulkan", "vram_total_mb": 20464, "ram_total_mb": 24473}
    rx_res = {m["slug"]: m["advisor"] for m in advise_catalog(SAMPLE_MODELS, rx_hw)}
    assert rx_res["qwen2.5-3b"]["memory_fit"] == "VRAM_FIT"
    assert rx_res["qwen2.5-14b"]["memory_fit"] == "VRAM_FIT"
    assert rx_res["qwen2.5-14b"]["is_best_overall"] is True
    assert "أفضل توازن" in rx_res["qwen2.5-14b"]["recommendation_tag_ar"]
    assert "أسرع لكن جودة أقل" in rx_res["qwen2.5-3b"]["recommendation_tag_ar"]
