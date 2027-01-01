from __future__ import annotations

import re
from decimal import Decimal, ROUND_HALF_UP
from typing import Any

from gateway.app.services.fact_ledger import (
    _fmt_dec,
    _norm_unit,
    _to_decimal,
    build_fact_ledger,
)
from gateway.app.services.ocr_engine import normalize_arabic_digits

_ZERO = Decimal("0")
_TWO = Decimal("0.01")
_HUNDRED = Decimal("100")

_SKU_HDR_RE = re.compile(r"\b(?:sku|code|item\s*code|part\s*no|ref)\b|رمز|كود", re.IGNORECASE)
_DESC_HDR_RE = re.compile(
    r"(?:item|description|desc|product|service|line|name|البند|الوصف|الصنف|المنتج|الخدمة|البيان)",
    re.IGNORECASE,
)
_QTY_HDR_RE = re.compile(r"\b(?:qty|quantity|units?|count)\b|الكمية|كمية|عدد|الوحدات", re.IGNORECASE)
_UPRICE_HDR_RE = re.compile(
    r"(?:unit\s*price|price\s*/?\s*unit|rate|price|سعر\s*الوحدة|السعر\s*الإفرادي|السعر)",
    re.IGNORECASE,
)
_TOTAL_HDR_RE = re.compile(
    r"(?:line\s*total|ext\.?\s*price|extended|subtotal|sub-total|amount|total|الإجمالي|الاجمالي|المجموع|المبلغ)",
    re.IGNORECASE,
)
_PRE_VAT_TOTAL_HDR_RE = re.compile(
    r"(?:before\s*vat|pre[\s\-]?tax|ex[\s\-]?vat|قبل\s*الضريبة|بدون\s*ضريبة|subtotal|sub[\s\-]?total|line\s*total|ext\.?\s*price)",
    re.IGNORECASE,
)
_INCL_VAT_TOTAL_HDR_RE = re.compile(
    r"(?:incl\.?\s*vat|after\s*vat|grand\s*total|شامل\s*الضريبة|بعد\s*الضريبة)",
    re.IGNORECASE,
)
_VAT_ONLY_HDR_RE = re.compile(r"(?:vat|tax|ضريبة|الضريبة)", re.IGNORECASE)
_TOTAL_ROW_LABEL_RE = re.compile(
    r"^(?:(?:grand|net|invoice|final)\s+)?(?:sub[\s\-]?)?totals?(?:\s+(?:amount|due|payable|value|incl\.?\s*vat|before\s*vat))?$"
    r"|^الإجمالي(?:\s+الكلي|\s+شامل\s+الضريبة|\s+قبل\s+الضريبة|\s+النهائي)?$"
    r"|^الاجمالي(?:\s+الكلي|\s+شامل\s+الضريبة|\s+قبل\s+الضريبة|\s+النهائي)?$"
    r"|^المجموع(?:\s+الكلي)?$"
    r"|^إجمالي\s+الفاتورة$|^اجمالي\s+الفاتورة$|^صافي\s+الإجمالي$|^قبل\s+الضريبة$|^الضريبة$|^ضريبة\s+القيمة\s+المضافة$|^الشحن$|^الخصم$",
    re.IGNORECASE,
)

# Commercial terms regexes
_NET_TERMS_RE = re.compile(r"\bNet\s*(\d{1,3})\b|(?:آجل|سداد\s*خلال|خلال)\s*(\d{1,3})\s*(?:يوم|أيام|ايام)", re.IGNORECASE)
_DUE_IN_DAYS_RE = re.compile(
    r"\bdue\s*(?:in|within)\s*(\d{1,3})\s*days?\b|"
    r"(?:دفع\s*فوري|سداد\s*فوري|فوري)\s*(?:خلال\s*(\d{1,3})\s*(?:يوم|أيام|ايام))?",
    re.IGNORECASE,
)
_UPFRONT_RE = re.compile(
    r"(\d{1,3})\s*%\s*(?:upfront|advance|down\s*payment|prepay(?:ment)?)|"
    r"(?:دفعة\s*مقدمة|دفع\s*مقدم|مقدماً|مقدما)\s*[:：]?\s*(\d{1,3})\s*%?|"
    r"(\d{1,3})\s*%\s*(?:دفعة\s*مقدمة|مقدم|مقدماً|مقدما)",
    re.IGNORECASE,
)
_COD_RE = re.compile(r"\b(?:COD|cash\s+on\s+delivery)\b|الدفع\s*عند\s*الاستلام", re.IGNORECASE)
_LEAD_TIME_RE = re.compile(
    r"(?:lead\s*time|delivery\s*(?:time|period|in)|ship(?:ping)?\s*within|مدة\s*التوريد|مدة\s*التسليم|التسليم\s*خلال|فترة\s*التوريد)\s*[:：\-]?\s*(\d{1,3})\s*(days?|weeks?|أيام|ايام|يوم|أسابيع|اسابيع|أسبوع|اسبوع)",
    re.IGNORECASE,
)
_CURRENCY_RE = re.compile(r"\b(SAR|USD|EUR|AED|GBP|QAR|KWD)\b", re.IGNORECASE)
_INCOTERM_RE = re.compile(r"\b(EXW|FOB|CIF|CFR|DDP|DAP|FCA|CIP)\b")

_TOTAL_LABEL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("grand_total", re.compile(r"(?<![A-Za-z\-])(?:grand\s*total|total\s*(?:due|payable|incl\.?\s*vat|after\s*vat)|invoice\s*total|total|الإجمالي\s*(?:الكلي|شامل\s*الضريبة|بعد\s*الضريبة)|الاجمالي\s*(?:الكلي|شامل\s*الضريبة)?|الإجمالي|الاجمالي|المجموع\s*الكلي)\s*[:：=]?\s*(?:SAR|USD|EUR|AED|ر\.س|\$)?\s*([-+]?\d{1,3}(?:,\d{3})*(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)", re.IGNORECASE)),
    ("subtotal", re.compile(r"(?<![A-Za-z\-])(?:sub[\s\-]?total|before\s*vat|pre[\s\-]?tax|net\s*amount|قبل\s*الضريبة|المبلغ\s*قبل\s*الضريبة|المبلغ\s*الفرعي)\s*[:：=]?\s*(?:SAR|USD|EUR|AED|ر\.س|\$)?\s*([-+]?\d{1,3}(?:,\d{3})*(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)", re.IGNORECASE)),
    ("vat", re.compile(r"(?<![A-Za-z\-])(?:vat(?:\s*\(?15%\)?)?(?:\s*amount)?|tax\s*amount|ضريبة\s*القيمة\s*المضافة|قيمة\s*الضريبة|مبلغ\s*الضريبة|الضريبة)\s*[:：=]?\s*(?:SAR|USD|EUR|AED|ر\.س|\$)?\s*([-+]?\d{1,3}(?:,\d{3})*(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)", re.IGNORECASE)),
    ("shipping", re.compile(r"(?<![A-Za-z\-])(?:shipping(?:\s*fee|\s*cost)?|freight(?:\s*fee|\s*cost)?|handling(?:\s*fee)?|delivery\s*fee|رسوم\s*الشحن|تكلفة\s*الشحن|الشحن|المناولة|التوصيل)\s*[:：=]?\s*(?:SAR|USD|EUR|AED|ر\.س|\$)?\s*([-+]?\d{1,3}(?:,\d{3})*(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)", re.IGNORECASE)),
    ("discount", re.compile(r"(?<![A-Za-z\-])(?:discount|الخصم)\s*[:：=]?\s*(?:SAR|USD|EUR|AED|ر\.س|\$)?\s*([-+]?\d{1,3}(?:,\d{3})*(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)", re.IGNORECASE)),
]

_STOP_WORDS = {"the", "and", "for", "with", "of", "in", "to", "a", "an", "من", "في", "على", "مع", "و", "ال", "unit", "pcs"}


def _norm_tokens(text: str) -> set[str]:
    s = normalize_arabic_digits(text or "").lower()
    s = s.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا").replace("ة", "ه").replace("ى", "ي")
    toks = re.findall(r"[\u0600-\u06FFa-z0-9]+", s)
    return {t for t in toks if len(t) > 1 and t not in _STOP_WORDS}


def _jaccard(a: str, b: str) -> float:
    ta, tb = _norm_tokens(a), _norm_tokens(b)
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def _is_total_or_header_label(lbl: str) -> bool:
    ll = re.sub(r"[:：]+$", "", (lbl or "").strip()).strip().lower()
    if not ll:
        return True
    if ll in (
        "total", "totals", "grand total", "subtotal", "sub-total", "vat", "tax",
        "shipping", "freight", "discount", "الإجمالي", "الاجمالي", "المجموع",
        "الضريبة", "قبل الضريبة", "الشحن", "الخصم",
    ):
        return True
    return bool(_TOTAL_ROW_LABEL_RE.match(ll))


def _extract_line_items(ledger: dict[str, Any], raw_text: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for tbl in ledger.get("tables") or []:
        headers = tbl.get("headers") or []
        rows = tbl.get("rows") or []
        src = tbl.get("source") or "Table"
        sku_col = next((i for i, h in enumerate(headers) if _SKU_HDR_RE.search(h)), None)
        desc_col = next((i for i, h in enumerate(headers) if _DESC_HDR_RE.search(h) and i != sku_col), None)
        qty_col = next((i for i, h in enumerate(headers) if _QTY_HDR_RE.search(h)), None)
        uprice_col = next((i for i, h in enumerate(headers) if _UPRICE_HDR_RE.search(h)), None)
        pre_tot_col = next((i for i, h in enumerate(headers) if _PRE_VAT_TOTAL_HDR_RE.search(h) and i != uprice_col), None)
        incl_tot_col = next((i for i, h in enumerate(headers) if _INCL_VAT_TOTAL_HDR_RE.search(h) and i != uprice_col), None)
        tot_col = pre_tot_col
        if tot_col is None:
            tot_col = next(
                (i for i, h in enumerate(headers) if _TOTAL_HDR_RE.search(h) and i != uprice_col and i != incl_tot_col and not _VAT_ONLY_HDR_RE.search(h)),
                None,
            )
        if tot_col is None:
            tot_col = incl_tot_col

        if desc_col is None and sku_col is None:
            desc_col = 0
        if uprice_col is None and tot_col is None:
            continue

        for r_idx, row in enumerate(rows, start=1):
            desc = row[desc_col].strip() if desc_col is not None and desc_col < len(row) else ""
            sku = row[sku_col].strip() if sku_col is not None and sku_col < len(row) else ""
            if _is_total_or_header_label(desc) and (not sku or _is_total_or_header_label(sku)):
                continue
            if sku and _is_total_or_header_label(sku):
                continue
            qty = _to_decimal(row[qty_col]) if qty_col is not None and qty_col < len(row) else None
            uprice = _to_decimal(row[uprice_col]) if uprice_col is not None and uprice_col < len(row) else None
            ltot = _to_decimal(row[tot_col]) if tot_col is not None and tot_col < len(row) else None
            incl_tot = _to_decimal(row[incl_tot_col]) if incl_tot_col is not None and incl_tot_col < len(row) else None
            if uprice is None and ltot is None:
                continue
            if ltot is None and qty is not None and uprice is not None:
                ltot = (qty * uprice).quantize(_TWO, rounding=ROUND_HALF_UP)
            if uprice is None and qty and ltot is not None and qty > _ZERO:
                uprice = (ltot / qty).quantize(_TWO, rounding=ROUND_HALF_UP)
            currency = _norm_unit(
                row[uprice_col] if uprice_col is not None and uprice_col < len(row) else "",
                headers[uprice_col] if uprice_col is not None else "",
            ) or "SAR"
            items.append(
                {
                    "sku": sku,
                    "description": desc or sku or f"Line {r_idx}",
                    "qty": qty,
                    "unit_price": uprice,
                    "line_total": ltot,
                    "incl_vat_total": incl_tot,
                    "currency": currency if currency in ("SAR", "USD", "EUR", "AED", "GBP", "QAR", "KWD") else "SAR",
                    "source_ref": f"{src}, Row {r_idx}",
                }
            )

    return items


def _extract_doc_totals(
    raw_text: str,
    line_items: list[dict[str, Any]],
    ledger: dict[str, Any] | None = None,
) -> dict[str, Decimal | None]:
    norm = normalize_arabic_digits(raw_text or "")
    out: dict[str, Decimal | None] = {
        "grand_total": None,
        "subtotal": None,
        "vat": None,
        "shipping": None,
        "discount": None,
    }

    # 1. Highest priority: explicit total/summary rows inside structured tables
    if ledger:
        for tbl in ledger.get("tables") or []:
            headers = tbl.get("headers") or []
            rows = tbl.get("rows") or []
            for row in rows:
                lbl_candidates = [c.strip() for c in row[:3] if c and c.strip() and _to_decimal(c) is None]
                if not any(_is_total_or_header_label(lc) for lc in lbl_candidates):
                    continue
                for c_idx, cell in enumerate(row):
                    if c_idx >= len(headers):
                        continue
                    hdr = headers[c_idx]
                    dv = _to_decimal(cell)
                    if dv is None or dv <= _ZERO:
                        continue
                    if _PRE_VAT_TOTAL_HDR_RE.search(hdr) and out["subtotal"] is None:
                        out["subtotal"] = dv.quantize(_TWO, rounding=ROUND_HALF_UP)
                    elif _INCL_VAT_TOTAL_HDR_RE.search(hdr) and out["grand_total"] is None:
                        out["grand_total"] = dv.quantize(_TWO, rounding=ROUND_HALF_UP)
                    elif _VAT_ONLY_HDR_RE.search(hdr) and out["vat"] is None:
                        out["vat"] = dv.quantize(_TWO, rounding=ROUND_HALF_UP)
                    elif _TOTAL_HDR_RE.search(hdr) and not _VAT_ONLY_HDR_RE.search(hdr) and out["grand_total"] is None:
                        out["grand_total"] = dv.quantize(_TWO, rounding=ROUND_HALF_UP)

    # 2. Inline prose / key-value regex fallback
    for key, pat in _TOTAL_LABEL_PATTERNS:
        if out[key] is not None:
            continue
        matches = list(pat.finditer(norm))
        if matches:
            pick = matches[0] if key in ("shipping", "discount") else matches[-1]
            d = _to_decimal(pick.group(1))
            if d is not None and d >= _ZERO:
                if key == "vat" and d == Decimal("15") and "%" in pick.group(0):
                    continue
                out[key] = d

    # 3. Deterministic fallback from extracted line items
    if out["subtotal"] is None and line_items:
        s = sum((it["line_total"] for it in line_items if it.get("line_total") is not None), _ZERO)
        if s > _ZERO:
            out["subtotal"] = s.quantize(_TWO, rounding=ROUND_HALF_UP)

    if out["grand_total"] is None and line_items:
        s_incl = sum((it["incl_vat_total"] for it in line_items if it.get("incl_vat_total") is not None), _ZERO)
        if s_incl > _ZERO:
            out["grand_total"] = s_incl.quantize(_TWO, rounding=ROUND_HALF_UP)

    if out["grand_total"] is None and out["subtotal"] is not None:
        total_est = out["subtotal"] + (out["shipping"] or _ZERO) + (out["vat"] or _ZERO) - (out["discount"] or _ZERO)
        out["grand_total"] = total_est.quantize(_TWO, rounding=ROUND_HALF_UP)

    return out


def _extract_payment_term(text: str) -> dict[str, Any] | None:
    norm = normalize_arabic_digits(text or "")
    um = _UPFRONT_RE.search(norm)
    if um:
        pct = int(next(g for g in um.groups() if g is not None))
        return {"label": f"{pct}% Upfront", "kind": "upfront", "pct": pct, "days": 0, "risk_score": 100 + pct}
    if _COD_RE.search(norm):
        return {"label": "Cash on Delivery (COD)", "kind": "cod", "pct": 0, "days": 0, "risk_score": 80}
    dm = _DUE_IN_DAYS_RE.search(norm)
    if dm:
        days_s = dm.group(1) or dm.group(2)
        if days_s:
            days = int(days_s)
            return {"label": f"Due in {days} Days", "kind": "due_short", "pct": 0, "days": days, "risk_score": max(0, 70 - days)}
        return {"label": "Immediate Payment", "kind": "immediate", "pct": 100, "days": 0, "risk_score": 120}
    nm = _NET_TERMS_RE.search(norm)
    if nm:
        days = int(next(g for g in nm.groups() if g is not None))
        return {"label": f"Net {days}", "kind": "net", "pct": 0, "days": days, "risk_score": max(0, 60 - days)}
    return None


def _extract_lead_time_days(text: str) -> dict[str, Any] | None:
    norm = normalize_arabic_digits(text or "")
    m = _LEAD_TIME_RE.search(norm)
    if not m:
        return None
    n = int(m.group(1))
    unit = m.group(2).lower()
    is_week = unit.startswith(("week", "أسبوع", "اسبوع", "أسابيع", "اسابيع"))
    days = n * 7 if is_week else n
    return {"label": f"{days} days", "days": days, "raw": m.group(0).strip()}


def _extract_currency(text: str) -> str:
    m = _CURRENCY_RE.search(normalize_arabic_digits(text or ""))
    if m:
        return m.group(1).upper()
    if "ريال" in (text or "") or "ر.س" in (text or ""):
        return "SAR"
    if "$" in (text or ""):
        return "USD"
    if "€" in (text or ""):
        return "EUR"
    return "SAR"


def _extract_incoterm(text: str) -> str | None:
    m = _INCOTERM_RE.search(text or "")
    return m.group(1).upper() if m else None


def _pct_delta(base: Decimal | None, target: Decimal | None) -> Decimal | None:
    if base is None or target is None or base == _ZERO:
        return None
    return (((target - base) / abs(base)) * _HUNDRED).quantize(_TWO, rounding=ROUND_HALF_UP)


def compare_documents(
    doc_a: dict[str, Any],
    doc_b: dict[str, Any],
    *,
    preset: str = "po_vs_invoice",
) -> dict[str, Any]:
    """
    100% deterministic Python diff & 3-way match anomaly detector between Baseline (A) and Target (B).
    Detects identity/IBAN fraud tampering, unit price hikes, quantity mismatches, hidden fees,
    VAT errors, total drift, and commercial term shifts.
    """
    ledger_a = build_fact_ledger([doc_a])
    ledger_b = build_fact_ledger([doc_b])
    text_a = str(doc_a.get("text") or "")
    text_b = str(doc_b.get("text") or "")
    name_a = str(doc_a.get("filename") or "Baseline A")
    name_b = str(doc_b.get("filename") or "Target B")

    flags: list[dict[str, Any]] = []
    identity_checks: list[dict[str, Any]] = []
    line_diffs: list[dict[str, Any]] = []
    extra_allowed_nums: list[Decimal] = []

    def _add_flag(
        *,
        severity: str,
        flag_code: str,
        category: str,
        field: str,
        title: str,
        baseline_val: str,
        target_val: str,
        delta_amount: str = "",
        delta_pct: str = "",
        source_ref_a: str = "",
        source_ref_b: str = "",
        detail: str = "",
    ) -> None:
        flags.append(
            {
                "id": f"RF-{len(flags) + 1:02d}",
                "severity": severity,  # CRITICAL | HIGH | INFO
                "flag_code": flag_code,
                "category": category,  # identity_fraud | financial_variance | term_shift
                "field": field,
                "title": title,
                "baseline_value": baseline_val,
                "target_value": target_val,
                "delta_amount": delta_amount,
                "delta_pct": delta_pct,
                "source_ref_a": source_ref_a,
                "source_ref_b": source_ref_b,
                "detail": detail,
            }
        )

    # ------------------------------------------------------------------
    # 1. Identity & Fraud Tampering Audit (CRITICAL_FRAUD_FLAG)
    # ------------------------------------------------------------------
    ents_a = ledger_a["entities"]
    ents_b = ledger_b["entities"]
    any_id_match = False
    any_id_mismatch = False

    for kind, label in (
        ("IBAN", "IBAN / Bank Account"),
        ("CR", "Commercial Registration (CR)"),
        ("VAT", "VAT Registration Number"),
        ("EMAIL", "Supplier Email / Domain"),
        ("BANK_NAME", "Beneficiary Bank Name"),
    ):
        list_a = ents_a.get(kind) or []
        list_b = ents_b.get(kind) or []
        if not list_a and not list_b:
            continue

        def _norm_id(val: str) -> str:
            if kind == "IBAN":
                return re.sub(r"[\s-]+", "", val).upper()
            if kind == "EMAIL":
                return val.strip().lower()
            return re.sub(r"\s+", " ", val).strip().lower()

        vals_a = {_norm_id(x["value"]): x for x in list_a}
        vals_b = {_norm_id(x["value"]): x for x in list_b}

        if vals_a and vals_b:
            if set(vals_a.keys()) == set(vals_b.keys()):
                any_id_match = True
                first_a = next(iter(vals_a.values()))
                first_b = next(iter(vals_b.values()))
                identity_checks.append(
                    {
                        "field": kind,
                        "label": label,
                        "status": "MATCH",
                        "baseline_value": first_a["value"],
                        "target_value": first_b["value"],
                    }
                )
            else:
                any_id_mismatch = True
                first_a = next(iter(vals_a.values()))
                first_b = next(iter(vals_b.values()))
                # Special check for email domain change
                detail_msg = f"{label} changed between {name_a} and {name_b}."
                if kind == "EMAIL":
                    dom_a = first_a["value"].split("@")[-1].lower() if "@" in first_a["value"] else ""
                    dom_b = first_b["value"].split("@")[-1].lower() if "@" in first_b["value"] else ""
                    if dom_a and dom_b and dom_a != dom_b:
                        detail_msg = f"Supplier email domain changed ({dom_a} → {dom_b}) — possible BEC / spoofing."
                identity_checks.append(
                    {
                        "field": kind,
                        "label": label,
                        "status": "MISMATCH",
                        "baseline_value": first_a["value"],
                        "target_value": first_b["value"],
                    }
                )
                _add_flag(
                    severity="CRITICAL",
                    flag_code="CRITICAL_FRAUD_FLAG",
                    category="identity_fraud",
                    field=kind,
                    title=f"{label} Tampering Detected",
                    baseline_val=first_a["value"],
                    target_val=first_b["value"],
                    source_ref_a=first_a["source_ref"],
                    source_ref_b=first_b["source_ref"],
                    detail=detail_msg,
                )
        else:
            only_side = "B" if vals_b else "A"
            item = next(iter((vals_b if vals_b else vals_a).values()))
            identity_checks.append(
                {
                    "field": kind,
                    "label": label,
                    "status": "ONLY_IN_B" if only_side == "B" else "ONLY_IN_A",
                    "baseline_value": "" if only_side == "B" else item["value"],
                    "target_value": item["value"] if only_side == "B" else "",
                }
            )
            if kind in ("IBAN", "VAT", "CR") and only_side == "B":
                _add_flag(
                    severity="INFO",
                    flag_code="IDENTITY_ADDED",
                    category="identity_fraud",
                    field=kind,
                    title=f"{label} Only Present in Target Document",
                    baseline_val="—",
                    target_val=item["value"],
                    source_ref_b=item["source_ref"],
                    detail=f"Verify {label} independently against vendor master data before payment.",
                )

    if any_id_mismatch:
        identity_status = "FRAUD_ALERT"
    elif any_id_match:
        identity_status = "VERIFIED_MATCH"
    else:
        identity_status = "NOT_PRESENT"

    # ------------------------------------------------------------------
    # 2. Line-Item & Financial Variance Audit (Decimal)
    # ------------------------------------------------------------------
    items_a = _extract_line_items(ledger_a, text_a)
    items_b = _extract_line_items(ledger_b, text_b)
    cur = _extract_currency(text_a) or _extract_currency(text_b) or "SAR"

    matched_b_indices: set[int] = set()
    for ia in items_a:
        best_idx: int | None = None
        best_score = 0.0
        for idx_b, ib in enumerate(items_b):
            if idx_b in matched_b_indices:
                continue
            if ia["sku"] and ib["sku"] and ia["sku"].lower() == ib["sku"].lower():
                best_idx = idx_b
                best_score = 1.0
                break
            sim = _jaccard(ia["description"], ib["description"])
            if sim > best_score:
                best_score = sim
                best_idx = idx_b

        if best_idx is not None and best_score >= 0.4:
            matched_b_indices.add(best_idx)
            ib = items_b[best_idx]
            up_a, up_b = ia.get("unit_price"), ib.get("unit_price")
            q_a, q_b = ia.get("qty"), ib.get("qty")
            t_a, t_b = ia.get("line_total"), ib.get("line_total")
            d_up = (up_b - up_a).quantize(_TWO, rounding=ROUND_HALF_UP) if up_a is not None and up_b is not None else None
            dpct_up = _pct_delta(up_a, up_b)
            d_tot = (t_b - t_a).quantize(_TWO, rounding=ROUND_HALF_UP) if t_a is not None and t_b is not None else None
            dpct_tot = _pct_delta(t_a, t_b)

            row_sev = "MATCH"
            item_display = f"{ia['sku']} — {ia['description']}" if ia["sku"] and ia["sku"] not in ia["description"] else ia["description"]
            if d_up is not None and d_up != _ZERO:
                extra_allowed_nums.append(abs(d_up))
                if d_tot is not None:
                    extra_allowed_nums.append(abs(d_tot))
                if dpct_up is not None:
                    extra_allowed_nums.append(abs(dpct_up))
                if d_up > _ZERO:
                    row_sev = "CRITICAL" if (dpct_up is not None and dpct_up >= Decimal("15")) else "HIGH"
                    delta_amt_str = (
                        f"+{_fmt_dec(d_tot)} {cur} (+{_fmt_dec(d_up)}/unit)"
                        if d_tot is not None and d_tot != d_up
                        else f"+{_fmt_dec(d_up)} {cur}"
                    )
                    detail_str = (
                        f"Unit price increased by {_fmt_dec(d_up)} {cur} ({_fmt_dec(dpct_up or _ZERO)}%), line impact +{_fmt_dec(d_tot)} {cur}."
                        if d_tot is not None and d_tot != d_up
                        else f"Unit price increased by {_fmt_dec(d_up)} {cur} ({_fmt_dec(dpct_up or _ZERO)}%)."
                    )
                    _add_flag(
                        severity=row_sev,
                        flag_code="UNIT_PRICE_HIKE",
                        category="financial_variance",
                        field=item_display,
                        title=f"Unit Price Hike: {item_display}",
                        baseline_val=f"{_fmt_dec(up_a)} {cur}" if up_a is not None else "—",
                        target_val=f"{_fmt_dec(up_b)} {cur}" if up_b is not None else "—",
                        delta_amount=delta_amt_str,
                        delta_pct=f"+{_fmt_dec(dpct_up)}%" if dpct_up is not None else "",
                        source_ref_a=ia["source_ref"],
                        source_ref_b=ib["source_ref"],
                        detail=detail_str,
                    )
                else:
                    row_sev = "INFO"
                    _add_flag(
                        severity="INFO",
                        flag_code="UNIT_PRICE_DROP",
                        category="financial_variance",
                        field=item_display,
                        title=f"Unit Price Reduction: {item_display}",
                        baseline_val=f"{_fmt_dec(up_a)} {cur}" if up_a is not None else "—",
                        target_val=f"{_fmt_dec(up_b)} {cur}" if up_b is not None else "—",
                        delta_amount=f"{_fmt_dec(d_up)} {cur}",
                        delta_pct=f"{_fmt_dec(dpct_up)}%" if dpct_up is not None else "",
                        source_ref_a=ia["source_ref"],
                        source_ref_b=ib["source_ref"],
                        detail="Unit price decreased vs baseline.",
                    )

            if q_a is not None and q_b is not None and q_a != q_b:
                dq = q_b - q_a
                extra_allowed_nums.append(abs(dq))
                if d_tot is not None:
                    extra_allowed_nums.append(abs(d_tot))
                row_sev = "HIGH" if row_sev in ("MATCH", "INFO") else row_sev
                qty_delta_amt = f"{'+' if dq > 0 else ''}{_fmt_dec(dq)} units"
                if d_tot is not None and d_tot != _ZERO:
                    qty_delta_amt = f"{qty_delta_amt} ({'+' if d_tot > 0 else ''}{_fmt_dec(d_tot)} {cur})"
                _add_flag(
                    severity="HIGH",
                    flag_code="QTY_MISMATCH",
                    category="financial_variance",
                    field=item_display,
                    title=f"Quantity Mismatch: {item_display}",
                    baseline_val=_fmt_dec(q_a),
                    target_val=_fmt_dec(q_b),
                    delta_amount=qty_delta_amt,
                    source_ref_a=ia["source_ref"],
                    source_ref_b=ib["source_ref"],
                    detail=(
                        f"Quantity shifted from {_fmt_dec(q_a)} to {_fmt_dec(q_b)} (line impact {'+' if d_tot > 0 else ''}{_fmt_dec(d_tot)} {cur})."
                        if d_tot is not None and d_tot != _ZERO
                        else f"Quantity shifted from {_fmt_dec(q_a)} to {_fmt_dec(q_b)}."
                    ),
                )

            if d_tot is not None:
                extra_allowed_nums.append(abs(d_tot))
            if dpct_tot is not None:
                extra_allowed_nums.append(abs(dpct_tot))

            line_diffs.append(
                {
                    "item": ia["description"],
                    "sku": ia["sku"] or ib["sku"],
                    "status": row_sev,
                    "qty_a": _fmt_dec(q_a) if q_a is not None else "—",
                    "qty_b": _fmt_dec(q_b) if q_b is not None else "—",
                    "unit_price_a": _fmt_dec(up_a) if up_a is not None else "—",
                    "unit_price_b": _fmt_dec(up_b) if up_b is not None else "—",
                    "total_a": _fmt_dec(t_a) if t_a is not None else "—",
                    "total_b": _fmt_dec(t_b) if t_b is not None else "—",
                    "delta_amount": _fmt_dec(d_tot) if d_tot is not None else "0",
                    "delta_pct": _fmt_dec(dpct_tot) if dpct_tot is not None else "0",
                    "currency": cur,
                }
            )
        else:
            line_diffs.append(
                {
                    "item": ia["description"],
                    "sku": ia["sku"],
                    "status": "MEDIUM",
                    "qty_a": _fmt_dec(ia["qty"]) if ia.get("qty") is not None else "—",
                    "qty_b": "—",
                    "unit_price_a": _fmt_dec(ia["unit_price"]) if ia.get("unit_price") is not None else "—",
                    "unit_price_b": "—",
                    "total_a": _fmt_dec(ia["line_total"]) if ia.get("line_total") is not None else "—",
                    "total_b": "—",
                    "delta_amount": f"-{_fmt_dec(ia['line_total'])}" if ia.get("line_total") is not None else "0",
                    "delta_pct": "-100",
                    "currency": cur,
                }
            )
            _add_flag(
                severity="MEDIUM",
                flag_code="ITEM_REMOVED",
                category="financial_variance",
                field=ia["description"],
                title=f"Item Absent in Target: {ia['description']}",
                baseline_val=f"{_fmt_dec(ia['line_total'])} {cur}" if ia.get("line_total") is not None else "Present",
                target_val="Absent",
                delta_amount=f"-{_fmt_dec(ia['line_total'])} {cur}" if ia.get("line_total") is not None else "",
                delta_pct="-100%",
                source_ref_a=ia["source_ref"],
                detail="Baseline line item was omitted from target document.",
            )

    # Unmatched items in B (hidden fees / added lines)
    for idx_b, ib in enumerate(items_b):
        if idx_b in matched_b_indices:
            continue
        amt = ib.get("line_total") or ib.get("unit_price") or _ZERO
        extra_allowed_nums.append(abs(amt))
        line_diffs.append(
            {
                "item": ib["description"],
                "sku": ib["sku"],
                "status": "HIGH",
                "qty_a": "—",
                "qty_b": _fmt_dec(ib["qty"]) if ib.get("qty") is not None else "—",
                "unit_price_a": "—",
                "unit_price_b": _fmt_dec(ib["unit_price"]) if ib.get("unit_price") is not None else "—",
                "total_a": "—",
                "total_b": _fmt_dec(ib["line_total"]) if ib.get("line_total") is not None else "—",
                "delta_amount": f"+{_fmt_dec(amt)}",
                "delta_pct": "NEW",
                "currency": cur,
            }
        )
        _add_flag(
            severity="HIGH",
            flag_code="HIDDEN_ADDED_LINE",
            category="financial_variance",
            field=ib["description"],
            title=f"Added / Unapproved Charge: {ib['description']}",
            baseline_val="Not in Baseline",
            target_val=f"{_fmt_dec(amt)} {cur}",
            delta_amount=f"+{_fmt_dec(amt)} {cur}",
            source_ref_b=ib["source_ref"],
            detail="New line item or fee appears in Target document with no matching Baseline entry.",
        )

    # Document-level totals & hidden shipping / VAT arithmetic check
    tot_a = _extract_doc_totals(text_a, items_a, ledger_a)
    tot_b = _extract_doc_totals(text_b, items_b, ledger_b)

    ship_a = tot_a.get("shipping") or _ZERO
    ship_b = tot_b.get("shipping") or _ZERO
    if ship_b > ship_a:
        ds = (ship_b - ship_a).quantize(_TWO, rounding=ROUND_HALF_UP)
        extra_allowed_nums.append(abs(ds))
        _add_flag(
            severity="HIGH",
            flag_code="HIDDEN_SHIPPING_FEE",
            category="financial_variance",
            field="Shipping / Handling Fee",
            title="Added / Increased Shipping Fee",
            baseline_val=f"{_fmt_dec(ship_a)} {cur}",
            target_val=f"{_fmt_dec(ship_b)} {cur}",
            delta_amount=f"+{_fmt_dec(ds)} {cur}",
            detail=f"Shipping/handling fee increased by {_fmt_dec(ds)} {cur}.",
        )

    # Check 15% VAT calculation error in Target document (when subtotal & vat explicitly stated)
    if tot_b.get("subtotal") and tot_b.get("vat") and cur == "SAR":
        expected_vat = (tot_b["subtotal"] * Decimal("0.15")).quantize(_TWO, rounding=ROUND_HALF_UP)
        vat_err = (tot_b["vat"] - expected_vat).quantize(_TWO, rounding=ROUND_HALF_UP)
        if abs(vat_err) > Decimal("0.50"):
            extra_allowed_nums.extend([abs(expected_vat), abs(vat_err)])
            _add_flag(
                severity="HIGH",
                flag_code="VAT_CALC_ERROR",
                category="financial_variance",
                field="VAT 15% Check",
                title="15% Saudi VAT Calculation Discrepancy",
                baseline_val=f"Expected {_fmt_dec(expected_vat)} {cur}",
                target_val=f"Stated {_fmt_dec(tot_b['vat'])} {cur}",
                delta_amount=f"{'+' if vat_err > 0 else ''}{_fmt_dec(vat_err)} {cur}",
                detail="Stated VAT does not equal 15% of pre-tax subtotal.",
            )

    base_sub = tot_a.get("subtotal")
    targ_sub = tot_b.get("subtotal")
    pre_vat_drift = _ZERO
    if base_sub is not None and targ_sub is not None:
        pre_vat_drift = (targ_sub - base_sub).quantize(_TWO, rounding=ROUND_HALF_UP)
        extra_allowed_nums.extend([abs(base_sub), abs(targ_sub), abs(pre_vat_drift)])

    base_total = tot_a.get("grand_total")
    targ_total = tot_b.get("grand_total")
    price_drift = _ZERO
    price_drift_pct = _ZERO
    if base_total is not None and targ_total is not None:
        price_drift = (targ_total - base_total).quantize(_TWO, rounding=ROUND_HALF_UP)
        price_drift_pct = _pct_delta(base_total, targ_total) or _ZERO
        extra_allowed_nums.extend([abs(base_total), abs(targ_total), abs(price_drift), abs(price_drift_pct)])
        if abs(price_drift) > Decimal("0.05"):
            sev = "CRITICAL" if price_drift_pct >= Decimal("15") else ("HIGH" if price_drift > _ZERO else "INFO")
            drift_disp = f"{'+' if price_drift > 0 else ''}{_fmt_dec(price_drift)} {cur}"
            if base_sub is not None and targ_sub is not None and pre_vat_drift != price_drift:
                drift_disp = f"{drift_disp} ({'+' if pre_vat_drift > 0 else ''}{_fmt_dec(pre_vat_drift)} pre-VAT)"
            _add_flag(
                severity=sev,
                flag_code="TOTAL_DRIFT",
                category="financial_variance",
                field="Grand Total",
                title="Document Grand Total Variance",
                baseline_val=f"{_fmt_dec(base_total)} {cur}",
                target_val=f"{_fmt_dec(targ_total)} {cur}",
                delta_amount=drift_disp,
                delta_pct=f"{'+' if price_drift_pct > 0 else ''}{_fmt_dec(price_drift_pct)}%",
                detail=(
                    f"Pre-VAT shifted {_fmt_dec(base_sub)} → {_fmt_dec(targ_sub)} {cur}; "
                    f"Incl. VAT total shifted {_fmt_dec(base_total)} → {_fmt_dec(targ_total)} {cur}."
                    if base_sub is not None and targ_sub is not None and pre_vat_drift != price_drift
                    else f"Total changed from {_fmt_dec(base_total)} to {_fmt_dec(targ_total)} {cur}."
                ),
            )

    # ------------------------------------------------------------------
    # 3. Commercial Term Shifts
    # ------------------------------------------------------------------
    pay_a = _extract_payment_term(text_a)
    pay_b = _extract_payment_term(text_b)
    if pay_a and pay_b and pay_a["label"].lower() != pay_b["label"].lower():
        worsened = pay_b["risk_score"] > pay_a["risk_score"]
        _add_flag(
            severity="HIGH" if worsened else "INFO",
            flag_code="TERM_SHIFT",
            category="term_shift",
            field="Payment Terms",
            title="Payment Terms Downgrade" if worsened else "Payment Terms Improved",
            baseline_val=pay_a["label"],
            target_val=pay_b["label"],
            detail=f"Payment terms changed from '{pay_a['label']}' to '{pay_b['label']}'.",
        )

    lt_a = _extract_lead_time_days(text_a)
    lt_b = _extract_lead_time_days(text_b)
    if lt_a and lt_b and lt_a["days"] != lt_b["days"]:
        delta_d = lt_b["days"] - lt_a["days"]
        extra_allowed_nums.append(Decimal(abs(delta_d)))
        _add_flag(
            severity="HIGH" if delta_d > 0 else "INFO",
            flag_code="LEAD_TIME_SHIFT",
            category="term_shift",
            field="Lead Time",
            title="Delivery Lead Time Extended" if delta_d > 0 else "Delivery Lead Time Shortened",
            baseline_val=lt_a["label"],
            target_val=lt_b["label"],
            delta_amount=f"{'+' if delta_d > 0 else ''}{delta_d} days",
            detail=f"Lead time shifted from {lt_a['days']} to {lt_b['days']} days.",
        )

    cur_a = _extract_currency(text_a)
    cur_b = _extract_currency(text_b)
    if cur_a != cur_b:
        _add_flag(
            severity="HIGH",
            flag_code="CURRENCY_SHIFT",
            category="term_shift",
            field="Currency",
            title="Billing Currency Changed",
            baseline_val=cur_a,
            target_val=cur_b,
            detail=f"Currency changed from {cur_a} to {cur_b}.",
        )

    inc_a = _extract_incoterm(text_a)
    inc_b = _extract_incoterm(text_b)
    if inc_a and inc_b and inc_a != inc_b:
        _add_flag(
            severity="HIGH",
            flag_code="INCOTERM_SHIFT",
            category="term_shift",
            field="Incoterms",
            title="Incoterms Changed",
            baseline_val=inc_a,
            target_val=inc_b,
            detail=f"Incoterms shifted from {inc_a} to {inc_b}.",
        )

    # Sort flags: CRITICAL first, then HIGH, then MEDIUM, then INFO
    sev_order = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "INFO": 3}
    flags.sort(key=lambda f: sev_order.get(f["severity"], 4))

    critical_cnt = sum(1 for f in flags if f["severity"] == "CRITICAL")
    high_cnt = sum(1 for f in flags if f["severity"] == "HIGH")
    medium_cnt = sum(1 for f in flags if f["severity"] == "MEDIUM")
    info_cnt = sum(1 for f in flags if f["severity"] == "INFO")

    # Combined verified facts ledger (baseline + target + key computed deltas)
    combined_facts: list[dict[str, Any]] = []
    for f in ledger_a["facts"] + ledger_b["facts"]:
        fc = dict(f)
        fc["fact_id"] = f"F-{len(combined_facts) + 1:02d}"
        combined_facts.append(fc)

    if base_total is not None and targ_total is not None:
        combined_facts.append(
            {
                "fact_id": f"F-{len(combined_facts) + 1:02d}",
                "label": "Total Variance (Target - Baseline)",
                "value": _fmt_dec(price_drift),
                "numeric_value": _fmt_dec(price_drift),
                "unit": cur,
                "source_ref": f"radar_diff ({name_a} vs {name_b})",
                "category": "derived_total",
                "raw_text": "",
            }
        )
        combined_facts.append(
            {
                "fact_id": f"F-{len(combined_facts) + 1:02d}",
                "label": "Total Variance %",
                "value": _fmt_dec(price_drift_pct),
                "numeric_value": _fmt_dec(price_drift_pct),
                "unit": "%",
                "source_ref": f"radar_diff ({name_a} vs {name_b})",
                "category": "derived_total",
                "raw_text": "",
            }
        )

    kpis = {
        "critical_flags": critical_cnt,
        "high_flags": high_cnt,
        "medium_flags": medium_cnt,
        "info_flags": info_cnt,
        "total_variances": len(flags),
        "price_drift_sar": _fmt_dec(price_drift),
        "price_drift_pre_vat": _fmt_dec(pre_vat_drift),
        "price_drift_pct": _fmt_dec(price_drift_pct),
        "currency": cur,
        "identity_status": identity_status,
        "baseline_subtotal": _fmt_dec(base_sub) if base_sub is not None else "0",
        "target_subtotal": _fmt_dec(targ_sub) if targ_sub is not None else "0",
        "baseline_total": _fmt_dec(base_total) if base_total is not None else "0",
        "target_total": _fmt_dec(targ_total) if targ_total is not None else "0",
        "preset": preset,
    }

    return {
        "kpis": kpis,
        "flags": flags,
        "line_diffs": line_diffs,
        "identity_checks": identity_checks,
        "verified_facts": combined_facts,
        "extra_allowed_numbers": extra_allowed_nums,
        "baseline_emails": [e["value"] for e in (ents_a.get("EMAIL") or []) if e.get("value")],
        "filename_a": name_a,
        "filename_b": name_b,
    }
