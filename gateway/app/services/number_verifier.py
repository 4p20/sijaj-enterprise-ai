from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any

from gateway.app.db import utc_now_iso
from gateway.app.services.ocr_engine import normalize_arabic_digits

_ZERO = Decimal("0")
_HUNDRED = Decimal("100")

# Ignore tokens that are NOT quantitative claims
_STRIP_TOKENS_RE = re.compile(
    r"\[F-\d+\]"
    r"|(?<!\w)F-\d+\b"
    r"|\[(?:ID|IBAN|VAT|CR|PHONE|EMAIL|ORG|TERM|PERSON)_\d+\]"
    r"|\[AMT:[^\]]+\]"
    r"|\bSA\d{2}[A-Z0-9]{20}\b"
    r"|\b\d{4}-\d{2}-\d{2}\b"
    r"|\b\d{1,2}/\d{1,2}/\d{2,4}\b"
    r"|\b(?:v|version\s*)\d+(?:\.\d+){1,2}\b"
    r"|\b(?:Pass|Stage|Step|Phase|Row|Page|Table|Line|Item|Option)\s+#?\d+\b"
    r"|\b3-Way\b|\b2-File\b",
    re.IGNORECASE,
)

# Line-start list numbering like "1. " or "2) "
_LINE_ORDINAL_RE = re.compile(r"(?m)^\s*(?:#+\s*)?\d{1,2}[.)]\s+")

# Candidate numeric claim extraction
_NUMBER_CANDIDATE_RE = re.compile(
    r"(?<![A-Za-z0-9_.\-/])"
    r"(?P<pre>SAR|USD|EUR|GBP|AED|QAR|KWD|ر\.س|\$|€|£)?[ \t]*"
    r"(?P<sign>[+\-−])?"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"[ \t]*(?P<post>%|SAR|USD|EUR|GBP|AED|QAR|KWD|ر\.س|ريال(?:\s+سعودي)?|دولار|يورو|days?|weeks?|months?|أيام|ايام|يوم|أشهر|اشهر|شهراً|شهرا|شهر|units?|وحدات|وحدة)?",
    re.IGNORECASE,
)


def _to_dec(raw: str | None) -> Decimal | None:
    if not raw:
        return None
    cleaned = raw.replace(",", "").replace("−", "-").strip()
    try:
        d = Decimal(cleaned)
        return d if d.is_finite() else None
    except InvalidOperation:
        return None


def _matches_target(candidate: Decimal, target: Decimal, *, rel_tol: Decimal = Decimal("0.005"), abs_tol: Decimal = Decimal("0.02")) -> bool:
    diff = abs(candidate - target)
    if diff <= abs_tol:
        return True
    if target == _ZERO:
        return False
    return (diff / abs(target)) <= rel_tol


def _build_derived_pool(base_nums: list[tuple[Decimal, str, dict[str, Any]]]) -> list[tuple[Decimal, str]]:
    """Build bounded deterministic 1-step derivations (sums, deltas, % changes, 15% VAT)."""
    derived: list[tuple[Decimal, str]] = []
    # Cap base set for pairwise ops so large workbooks stay instantaneous
    unique_items: list[tuple[Decimal, str, dict[str, Any]]] = []
    seen_vals: set[Decimal] = set()
    for val, lbl, fact in base_nums:
        if val not in seen_vals and fact.get("category") != "identity":
            seen_vals.add(val)
            unique_items.append((val, lbl, fact))
    # Prefer high-level summaries & commercial terms first
    priority = {
        "summary": 0,
        "commercial_term": 1,
        "derived_total": 2,
        "domain_calc": 2,
        "metric": 3,
        "table_cell": 4,
        "xlsx_cell": 5,
    }
    unique_items.sort(key=lambda item: priority.get(str(item[2].get("category")), 5))
    pair_items = unique_items[:28]

    # Always include standard 15% Saudi VAT rate when VAT facts exist
    has_vat = any("vat" in str(f.get("label", "")).lower() or "ضريب" in str(f.get("label", "")) for _, _, f in unique_items)
    if has_vat:
        derived.append((Decimal("15"), "Saudi VAT rate (15%)"))
        derived.append((Decimal("115"), "Gross % incl. 15% VAT"))

    # Category / unit sums
    by_unit: dict[str, Decimal] = {}
    for val, _lbl, fact in unique_items:
        u = str(fact.get("unit") or "")
        if u in ("SAR", "USD", "EUR", "AED", "units"):
            by_unit[u] = by_unit.get(u, _ZERO) + val
    for u, total in by_unit.items():
        derived.append((total, f"Sum of {u} facts"))

    # Pairwise sums, deltas, percentage changes
    for i in range(len(pair_items)):
        a, albl, af = pair_items[i]
        # 15% VAT derivation from monetary values
        if has_vat and str(af.get("unit") or "") in ("SAR", "USD", "EUR", "AED") and a > _ZERO:
            derived.append((a * Decimal("0.15"), f"15% VAT of {af['fact_id']}"))
            derived.append((a * Decimal("1.15"), f"Gross incl. 15% VAT of {af['fact_id']}"))
        for j in range(i + 1, len(pair_items)):
            b, blbl, bf = pair_items[j]
            derived.append((a + b, f"{af['fact_id']} + {bf['fact_id']}"))
            delta = abs(a - b)
            derived.append((delta, f"|{af['fact_id']} - {bf['fact_id']}|"))
            if b != _ZERO:
                pct = (delta / abs(b)) * _HUNDRED
                if pct <= Decimal("10000"):
                    derived.append((pct, f"% delta {af['fact_id']} vs {bf['fact_id']}"))
            if a != _ZERO:
                pct2 = (delta / abs(a)) * _HUNDRED
                if pct2 <= Decimal("10000"):
                    derived.append((pct2, f"% delta {bf['fact_id']} vs {af['fact_id']}"))

    return derived


def _find_nearest_fact(candidate: Decimal, facts: list[dict[str, Any]]) -> dict[str, Any] | None:
    best: dict[str, Any] | None = None
    best_dist: Decimal | None = None
    for f in facts:
        num_str = f.get("numeric_value")
        if not num_str:
            continue
        val = _to_dec(str(num_str))
        if val is None:
            continue
        dist = abs(candidate - val)
        if best_dist is None or dist < best_dist:
            best_dist = dist
            best = f
    return best


def verify_numbers_against_ledger(
    llm_text: str,
    verified_facts: list[dict[str, Any]],
    *,
    extra_allowed_numbers: list[Decimal] | None = None,
) -> dict[str, Any]:
    """
    Post-generation deterministic numeric auditor.
    Flags every ungrounded number/percentage in LLM output against verified_facts
    plus 1-step deterministic derivations (sums, deltas, % changes, 15% VAT).
    """
    norm_text = normalize_arabic_digits(llm_text or "")
    # Collect raw identity strings so CR/VAT/National ID digits aren't misread as financial claims
    identity_digits: set[str] = set()
    base_nums: list[tuple[Decimal, str, dict[str, Any]]] = []
    for f in verified_facts:
        if f.get("category") == "identity":
            raw = str(f.get("value") or "")
            digits = re.sub(r"\D+", "", raw)
            if digits:
                identity_digits.add(digits)
            continue
        num_str = f.get("numeric_value")
        if num_str is not None:
            dec = _to_dec(str(num_str))
            if dec is not None:
                base_nums.append((dec, str(f.get("label") or ""), f))

    derived_pool = _build_derived_pool(base_nums)
    for extra in extra_allowed_numbers or []:
        if extra is not None:
            derived_pool.append((abs(extra), "deterministic_diff_metric"))

    cleaned = _LINE_ORDINAL_RE.sub(" ", norm_text)
    cleaned = _STRIP_TOKENS_RE.sub(" ", cleaned)

    verified_entries: list[dict[str, Any]] = []
    flagged_entries: list[dict[str, Any]] = []
    seen_flagged: set[str] = set()
    derived_count = 0

    for m in _NUMBER_CANDIDATE_RE.finditer(cleaned):
        raw_num = m.group("num")
        pre = (m.group("pre") or "").strip()
        post = (m.group("post") or "").strip()
        compact_digits = raw_num.replace(",", "").replace(".", "")

        # Skip known CR/VAT/ID strings
        if compact_digits in identity_digits:
            continue
        if compact_digits.isdigit() and len(compact_digits) in (10, 15) and not pre and not post:
            continue

        # Skip standalone 4-digit years (1990-2039) with no currency/unit/%
        if raw_num.isdigit() and len(raw_num) == 4 and not pre and not post and 1990 <= int(raw_num) <= 2039:
            continue

        # Skip tiny bare integers 0..10 when no currency, %, decimal, or unit suffix
        has_qualifier = bool(pre or post or "." in raw_num or "," in raw_num)
        dec_abs = _to_dec(raw_num)
        if dec_abs is None:
            continue
        if not has_qualifier and dec_abs <= Decimal("10"):
            continue

        # Skip when there are NO facts to verify against
        if not base_nums and not extra_allowed_numbers:
            continue

        matched_fact: dict[str, Any] | None = None
        for bval, _blbl, bf in base_nums:
            if _matches_target(dec_abs, abs(bval)):
                matched_fact = bf
                break

        raw_token = m.group(0).strip()
        ctx_start = max(0, m.start() - 35)
        ctx_end = min(len(cleaned), m.end() + 35)
        context = cleaned[ctx_start:ctx_end].replace("\n", " ").strip()

        if matched_fact is not None:
            verified_entries.append(
                {
                    "token": raw_token,
                    "value": str(dec_abs),
                    "match_type": "exact_fact",
                    "fact_id": matched_fact["fact_id"],
                    "source_ref": matched_fact.get("source_ref", ""),
                }
            )
            continue

        derived_reason = ""
        for dval, dreason in derived_pool:
            if _matches_target(dec_abs, abs(dval)):
                derived_reason = dreason
                break

        if derived_reason:
            derived_count += 1
            verified_entries.append(
                {
                    "token": raw_token,
                    "value": str(dec_abs),
                    "match_type": "derived",
                    "fact_id": None,
                    "reason": derived_reason,
                }
            )
            continue

        # Flagged ungrounded number
        dedup_key = f"{dec_abs}|{post.lower()}"
        if dedup_key in seen_flagged:
            continue
        seen_flagged.add(dedup_key)
        nearest = _find_nearest_fact(dec_abs, verified_facts)
        flagged_entries.append(
            {
                "token": raw_token,
                "raw_number": raw_num,
                "value": str(dec_abs),
                "unit": post or pre,
                "context": context,
                "nearest_fact_id": nearest["fact_id"] if nearest else None,
                "nearest_fact_label": nearest["label"] if nearest else "",
                "nearest_fact_value": nearest["value"] if nearest else "",
                "nearest_fact_unit": nearest["unit"] if nearest else "",
                "nearest_fact_source": nearest["source_ref"] if nearest else "",
                "reason": "ungrounded_number",
            }
        )

    status_str = "FLAGGED" if flagged_entries else "VERIFIED"
    total_checked = len(verified_entries) + len(flagged_entries)
    return {
        "status": status_str,
        "total_numbers_checked": total_checked,
        "verified_count": len(verified_entries),
        "derived_count": derived_count,
        "flagged_count": len(flagged_entries),
        "verified_numbers": verified_entries[:100],
        "flagged_numbers": flagged_entries[:50],
        "checked_at": utc_now_iso(),
    }
