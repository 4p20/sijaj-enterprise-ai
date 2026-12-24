from __future__ import annotations

import re
from typing import Any

import httpx


def _parse_params_billions(params_label: str) -> float:
    m = re.search(r"(\d+(?:\.\d+)?)\s*B", str(params_label or ""), re.IGNORECASE)
    return float(m.group(1)) if m else 7.0


def evaluate_model_for_hardware(model: dict[str, Any], hw: dict[str, Any]) -> dict[str, Any]:
    """
    Deterministic hardware-aware Model Advisor scoring.
    Computes exact memory fit (VRAM_FIT / HYBRID_FIT / CPU_ONLY / TOO_LARGE) with
    768 MB desktop VRAM reserve and 4096 MB Windows OS RAM reserve.
    """
    backend = str(hw.get("backend") or "cpu").lower()
    vram_total_mb = int(hw.get("vram_total_mb") or 0)
    ram_total_mb = int(hw.get("ram_total_mb") or 0)

    usable_vram_mb = max(0, vram_total_mb - 768) if backend != "cpu" else 0
    usable_ram_mb = max(0, ram_total_mb - 4096)

    size_bytes = int(model.get("size_bytes") or 0)
    model_mb = size_bytes / (1024.0 * 1024.0) if size_bytes > 0 else (_parse_params_billions(model.get("params_label", "7B")) * 650.0)
    is_vision = bool(model.get("is_vision", False))
    is_moe = bool(model.get("is_moe", False))
    active_b = _parse_params_billions(model.get("active_params_label") or model.get("params_label") or "7B")
    total_b = _parse_params_billions(model.get("params_label") or "7B")
    arabic_score = int(model.get("arabic_score") or 7)
    quality_tier = str(model.get("quality_tier") or "balanced")

    # Runtime KV cache + compute buffer overhead (~1.18x for model weights, +1350 MB for Vision mmproj)
    required_mb = model_mb * 1.18 + (1350.0 if is_vision else 0.0)

    if backend != "cpu" and usable_vram_mb >= required_mb:
        memory_fit = "VRAM_FIT"
    elif backend != "cpu" and usable_vram_mb >= 2048 and (usable_vram_mb + usable_ram_mb) >= required_mb:
        memory_fit = "HYBRID_FIT"
    elif usable_ram_mb >= required_mb:
        memory_fit = "CPU_ONLY"
    else:
        memory_fit = "TOO_LARGE"

    # Realistic estimated speed bands (tok/s estimates, clearly labelled as estimates)
    speed_mult = 1.15 if backend == "cuda" else (1.0 if backend == "vulkan" else 0.25)
    eff_b = active_b if is_moe else total_b
    if memory_fit == "VRAM_FIT":
        if eff_b <= 3.5:
            low, high = int(85 * speed_mult), int(130 * speed_mult)
        elif eff_b <= 9.0:
            low, high = int(50 * speed_mult), int(80 * speed_mult)
        elif eff_b <= 15.0:
            low, high = int(32 * speed_mult), int(48 * speed_mult)
        else:
            low, high = int(16 * speed_mult), int(26 * speed_mult)
        est_speed_band = f"~{low}–{high} tok/s"
    elif memory_fit == "HYBRID_FIT":
        vram_ratio = min(0.95, usable_vram_mb / max(1.0, required_mb))
        low = max(4, int((6 + 18 * vram_ratio) * (1.2 if is_moe else 0.7)))
        high = max(low + 3, int(low * 1.45))
        est_speed_band = f"~{low}–{high} tok/s"
    elif memory_fit == "CPU_ONLY":
        if eff_b <= 4.0:
            est_speed_band = "~8–15 tok/s"
        elif eff_b <= 9.0:
            est_speed_band = "~3–7 tok/s"
        else:
            est_speed_band = "~1–3 tok/s"
    else:
        est_speed_band = "Exceeds RAM+VRAM"

    # Load balance score: smaller footprint & full VRAM fit = best for LAN multi-laptop pooling
    if memory_fit == "TOO_LARGE":
        load_balance_score = 1
    elif model_mb <= 5500 and memory_fit == "VRAM_FIT":
        load_balance_score = 10 if model_mb <= 3000 else 9
    elif model_mb <= 9600 and memory_fit == "VRAM_FIT":
        load_balance_score = 8
    elif memory_fit == "VRAM_FIT":
        load_balance_score = 6
    elif memory_fit == "HYBRID_FIT":
        load_balance_score = 4
    else:
        load_balance_score = 5 if model_mb <= 3000 else 2

    # Overall fit status & honest trade-off tags
    vram_gb = round(vram_total_mb / 1024.0, 1)
    ram_gb = round(ram_total_mb / 1024.0, 1)
    size_gb = round(model_mb / 1024.0, 1)

    if memory_fit == "TOO_LARGE":
        fit_status = "unsupported"
        tag_en = "Exceeds Hardware Memory"
        tag_ar = "يتجاوز ذاكرة الجهاز"
        reason_en = f"Needs ~{size_gb + 1.5:.1f} GB combined, exceeding safe capacity ({vram_gb}GB VRAM + {ram_gb}GB RAM)."
        reason_ar = f"يحتاج تقريباً {size_gb + 1.5:.1f}GB وهذا يتجاوز سعة الجهاز الآمنة ({vram_gb}GB VRAM + {ram_gb}GB RAM)."
    elif memory_fit == "VRAM_FIT":
        if is_vision:
            fit_status = "optimal"
            tag_en = "Best Vision / Invoice OCR"
            tag_ar = "الأفضل لقراءة الصور والفواتير"
            reason_en = f"~{size_gb}GB + mmproj fits inside {vram_gb}GB VRAM for local multimodal invoice analysis."
            reason_ar = f"حجمه ~{size_gb}GB مع mmproj ويركب داخل {vram_gb}GB VRAM لتحليل الفواتير محلياً."
        elif total_b >= 12 and total_b <= 16:
            fit_status = "optimal"
            tag_en = "High Quality & Fast in VRAM"
            tag_ar = "أفضل توازن جودة وسرعة"
            reason_en = f"~{size_gb}GB fits fully inside {vram_gb}GB VRAM with headroom — crisp Arabic and fast replies."
            reason_ar = f"حجمه ~{size_gb}GB ويركب بالكامل داخل {vram_gb}GB VRAM مع هامش آمن — سرعة عالية وجودة ممتازة بالعربي."
        elif total_b <= 4:
            fit_status = "good"
            tag_en = "Faster, Lower Quality"
            tag_ar = "أسرع لكن جودة أقل"
            reason_en = f"Ultra-light (~{size_gb}GB) and instant in VRAM; ideal for LAN load balancing, weaker on complex finance."
            reason_ar = f"خفيف جداً (~{size_gb}GB) وفوري بالذاكرة؛ ممتاز لتوزيع الحمل لكن أضعف في التحليل المالي المعقد."
        elif total_b <= 9:
            fit_status = "optimal"
            tag_en = "Best for LAN Load Balancing"
            tag_ar = "الأفضل لتوزيع الحمل"
            reason_en = f"~{size_gb}GB fits effortlessly in {vram_gb}GB VRAM — fast everyday speed for multi-laptop pools."
            reason_ar = f"حجمه ~{size_gb}GB ويركب بسهولة داخل {vram_gb}GB VRAM — سريع جداً ومثالي لتوزيع الحمل بين الأجهزة."
        else:
            fit_status = "good"
            tag_en = "Higher Quality, Slower"
            tag_ar = "جودة أعلى لكن أبطأ"
            reason_en = f"~{size_gb}GB fits in VRAM with tighter margin; top reasoning quality at moderate speed."
            reason_ar = f"حجمه ~{size_gb}GB ويركب داخل VRAM بهامش ضيق؛ جودة استدلال عالية بسرعة متوسطة."
    elif memory_fit == "HYBRID_FIT":
        fit_status = "tight"
        tag_en = "Requires Hybrid VRAM + RAM"
        tag_ar = "يتطلب تقسيم VRAM + RAM"
        reason_en = f"~{size_gb}GB exceeds {vram_gb}GB VRAM and splits across {ram_gb}GB RAM — higher quality, noticeably slower."
        reason_ar = f"حجمه ~{size_gb}GB ويتجاوز {vram_gb}GB VRAM فيُقسّم مع الرام {ram_gb}GB — جودة أعلى لكن أبطأ."
    else:
        fit_status = "tight" if model_mb <= 5500 else "unsupported"
        tag_en = "CPU-Only (Slow)"
        tag_ar = "يعمل على المعالج فقط (بطيء)"
        reason_en = f"No discrete GPU detected; runs inside {ram_gb}GB RAM ({est_speed_band})."
        reason_ar = f"لا يوجد كرت شاشة منفصل؛ سيعمل على المعالج والرام ({est_speed_band})."

    # Rank score used to sort Recommended tab deterministically
    fit_bonus = {"optimal": 40, "good": 28, "tight": 10, "unsupported": -100}[fit_status]
    quality_bonus = {"basic": 5, "balanced": 18, "high": 28, "reasoning": 32}.get(quality_tier, 15)
    overall_score = fit_bonus + quality_bonus + (arabic_score * 2.5) + (load_balance_score * 1.2)
    if is_moe and memory_fit in ("VRAM_FIT", "HYBRID_FIT"):
        overall_score += 4

    return {
        "memory_fit": memory_fit,
        "fit_status": fit_status,
        "required_gb": round(required_mb / 1024.0, 1),
        "est_speed_band": est_speed_band,
        "quality_tier": quality_tier,
        "arabic_score": arabic_score,
        "load_balance_score": load_balance_score,
        "overall_score": round(overall_score, 1),
        "recommendation_tag_ar": tag_ar,
        "recommendation_tag_en": tag_en,
        "short_reason_ar": reason_ar,
        "short_reason_en": reason_en,
        "is_best_overall": False,
        "is_estimate": True,
    }


def advise_catalog(models: list[dict[str, Any]], target_hw: dict[str, Any]) -> list[dict[str, Any]]:
    enriched: list[dict[str, Any]] = []
    for m in models:
        copy_m = dict(m)
        copy_m["advisor"] = evaluate_model_for_hardware(copy_m, target_hw)
        enriched.append(copy_m)

    # Mark the single top non-vision fit model as Best Overall for this hardware
    eligible = [m for m in enriched if m["advisor"]["fit_status"] in ("optimal", "good") and not m.get("is_vision")]
    if eligible:
        best = max(eligible, key=lambda x: x["advisor"]["overall_score"])
        best["advisor"]["is_best_overall"] = True
        best["advisor"]["recommendation_tag_ar"] = "أفضل توازن لجهازك"
        best["advisor"]["recommendation_tag_en"] = "Best Overall for Your PC"
    return enriched


async def resolve_hf_repo_ggufs(repo_or_url: str) -> dict[str, Any]:
    """Resolve a Hugging Face repo ID or direct .gguf URL into downloadable GGUF options."""
    cleaned = repo_or_url.strip()
    if cleaned.lower().endswith(".gguf") and cleaned.startswith("http"):
        filename = cleaned.rstrip("/").split("/")[-1].split("?")[0]
        return {
            "mode": "direct_url",
            "repo": "",
            "files": [
                {
                    "filename": filename,
                    "size_bytes": 0,
                    "download_url": cleaned,
                    "quantization": _extract_quant(filename),
                }
            ],
        }

    # Normalize HF URL to repo ID
    repo_id = cleaned
    m = re.search(r"huggingface\.co/([^/]+/[^/?#]+)", cleaned)
    if m:
        repo_id = m.group(1)
    repo_id = repo_id.strip("/")

    api_url = f"https://huggingface.co/api/models/{repo_id}/tree/main"
    async with httpx.AsyncClient(timeout=15.0) as client:
        resp = await client.get(api_url, headers={"User-Agent": "SIYAJ-Gateway"})
        if resp.status_code >= 400:
            raise RuntimeError(f"Hugging Face API returned HTTP {resp.status_code} for '{repo_id}'.")
        entries = resp.json()

    files = []
    for entry in entries:
        fpath = str(entry.get("path") or "")
        if fpath.lower().endswith(".gguf") and "imatrix" not in fpath.lower():
            files.append(
                {
                    "filename": fpath,
                    "size_bytes": int(entry.get("size") or 0),
                    "download_url": f"https://huggingface.co/{repo_id}/resolve/main/{fpath}",
                    "quantization": _extract_quant(fpath),
                }
            )
    files.sort(key=lambda x: (0 if "Q4_K_M" in x["quantization"] else 1, x["size_bytes"]))
    return {"mode": "hf_repo", "repo": repo_id, "files": files[:25]}


def _extract_quant(filename: str) -> str:
    m = re.search(r"(I?Q\d(?:_[A-Z0-9]+)+|F16|BF16)", filename, re.IGNORECASE)
    return m.group(1).upper() if m else "GGUF"
