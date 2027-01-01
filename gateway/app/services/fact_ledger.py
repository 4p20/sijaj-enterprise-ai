from __future__ import annotations

import csv
import io
import re
import uuid
from dataclasses import asdict, dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from typing import Any

from fastapi import HTTPException, UploadFile, status

from gateway.app import config
from gateway.app.services import doc_parser, domain_tools
from gateway.app.services.linear_scaler import _format_scaled_inner
from gateway.app.services.ocr_engine import normalize_arabic_digits

_ZERO = Decimal("0")
_TWO = Decimal("0.01")
_HUNDRED = Decimal("100")

_MONETARY_UNITS = {"SAR", "USD", "EUR", "GBP", "AED", "QAR", "KWD"}
_UNIT_ALIASES = {
    "sar": "SAR",
    "ر.س": "SAR",
    "ريال": "SAR",
    "ريال سعودي": "SAR",
    "usd": "USD",
    "$": "USD",
    "دولار": "USD",
    "eur": "EUR",
    "€": "EUR",
    "يورو": "EUR",
    "aed": "AED",
    "gbp": "GBP",
    "£": "GBP",
    "qar": "QAR",
    "kwd": "KWD",
    "%": "%",
    "يوم": "days",
    "أيام": "days",
    "ايام": "days",
    "day": "days",
    "days": "days",
    "أسبوع": "weeks",
    "اسبوع": "weeks",
    "أسابيع": "weeks",
    "week": "weeks",
    "weeks": "weeks",
    "وحدة": "units",
    "وحدات": "units",
    "unit": "units",
    "units": "units",
    "pcs": "units",
    "شهر": "months",
    "أشهر": "months",
    "شهراً": "months",
    "شهرا": "months",
    "month": "months",
    "months": "months",
}

_MONEY_HEADER_RE = re.compile(
    r"(?:price|unit\s*price|cost|total|subtotal|sub-total|amount|revenue|sales|cogs|opex|"
    r"payroll|salary|salaries|bonus|vat|tax|shipping|freight|handling|fee|fees|discount|"
    r"budget|profit|gross|net|balance|sar|usd|eur|aed|"
    r"سعر|السعر|تكلفة|التكلفة|تكاليف|إجمالي|اجمالي|مجموع|المجموع|مبلغ|المبلغ|"
    r"إيراد|ايراد|إيرادات|ايرادات|مبيعات|رواتب|راتب|مكافأة|ضريبة|الضريبة|شحن|خصم|ربح|صافي|ريال)",
    re.IGNORECASE,
)
_NON_MONEY_HEADER_RE = re.compile(
    r"(?:qty|quantity|units?|count|days?|lead\s*time|id|code|sku|cr|vat\s*(?:no|id|num|number)|"
    r"iban|phone|mobile|tel|year|date|%|pct|percent|rate|margin|ratio|"
    r"كمية|الكمية|عدد|وحدات|الوحدات|أيام|ايام|يوم|مدة|تاريخ|سنة|رقم|كود|نسبة|هامش|معدل|سجل|ايبان|آيبان|هوية)",
    re.IGNORECASE,
)
_QTY_HEADER_RE = re.compile(r"\b(?:qty|quantity|units?|count)\b|الكمية|كمية|عدد|الوحدات", re.IGNORECASE)
_UNIT_PRICE_HEADER_RE = re.compile(
    r"(?:unit\s*price|price\s*/?\s*unit|rate|سعر\s*الوحدة|سعر\s*الفردي|السعر\s*الإفرادي|السعر)",
    re.IGNORECASE,
)
_LINE_TOTAL_HEADER_RE = re.compile(
    r"(?:line\s*total|ext\.?\s*price|extended|subtotal|sub-total|amount|total|الإجمالي|الاجمالي|المجموع|المبلغ|قيمة\s*البند)",
    re.IGNORECASE,
)
_LABEL_HEADER_RE = re.compile(
    r"(?:item|description|desc|product|service|line|branch|name|sku|code|vendor|supplier|clause|"
    r"البند|الوصف|الصنف|المنتج|الخدمة|الفرع|الاسم|المورد|الجهة|البيان)",
    re.IGNORECASE,
)
_ITEM_CODE_HEADER_RE = re.compile(
    r"(?:item\s*code|sku|part\s*(?:no|num|code)|رمز\s*الصنف|كود\s*الصنف|رقم\s*الصنف|\bcode\b)",
    re.IGNORECASE,
)
_ITEM_DESC_HEADER_RE = re.compile(
    r"(?:description|desc|item\s*name|product|service|وصف\s*الصنف|اسم\s*الصنف|الصنف|البند|البيان|المنتج|الخدمة)",
    re.IGNORECASE,
)
_SUPPLIER_HEADER_RE = re.compile(
    r"(?:supplier|vendor|bidder|company|المورد|اسم\s*المورد|الشركة|المنافس)",
    re.IGNORECASE,
)
_IDENTITY_COL_HEADER_RE = re.compile(
    r"(?:iban|آيبان|ايبان|سجل\s*تجاري|\bcr\b|الرقم\s*الضريبي|vat\s*(?:no|id|num|number)|"
    r"رقم\s*الهوية|national\s*id|جوال|هاتف|phone|mobile|tel|email|البريد)",
    re.IGNORECASE,
)
_COMMERCIAL_TERM_HEADER_RE = re.compile(
    r"(?:payment\s*terms|شروط\s*الدفع|penalty|penalties|غرامة|تأخير|"
    r"warranty|الضمان|مدة\s*الضمان|incoterms|validity|الصلاحية)",
    re.IGNORECASE,
)
_BUDGET_LABEL_RE = re.compile(r"(?:الميزانية|budget)", re.IGNORECASE)
_PRE_TAX_COL_RE = re.compile(
    r"(?:before\s*vat|pre[\s\-]?tax|ex[\s\-]?vat|قبل\s*الضريبة|بدون\s*ضريبة|subtotal|sub[\s\-]?total)",
    re.IGNORECASE,
)
_VAT_COL_RE = re.compile(
    r"(?:vat|tax|ضريبة|الضريبة)",
    re.IGNORECASE,
)
_INCL_VAT_TOTAL_COL_RE = re.compile(
    r"(?:incl\.?\s*vat|after\s*vat|grand\s*total|شامل\s*الضريبة|الإجمالي\s*شامل|الاجمالي\s*شامل|الإجمالي|الاجمالي|total)",
    re.IGNORECASE,
)
_LEAD_TIME_COL_RE = re.compile(
    r"(?:lead\s*time|delivery\s*time|مدة\s*التوريد|متوسط\s*التوريد|مدة\s*التسليم|فترة\s*التوريد)",
    re.IGNORECASE,
)
_PCT_QUALIFIER_RE = re.compile(
    r"(?:margin|percent|pct|ratio|discount|rate|penalty|هامش|نسبة|خصم|معدل|غرامة)",
    re.IGNORECASE,
)
_MONETARY_AMOUNT_WITH_PCT_RE = re.compile(
    r"(?:vat|tax|ضريبة|الضريبة|قيمة|مبلغ|amount|total|إجمالي|اجمالي|مجموع|سعر|تكلفة|ميزانية|budget|فرق|شحن|shipping|fee)",
    re.IGNORECASE,
)
_CURRENCY_IN_TEXT_RE: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\busd\b|\$|دولار", re.IGNORECASE), "USD"),
    (re.compile(r"\beur\b|€|يورو", re.IGNORECASE), "EUR"),
    (re.compile(r"\baed\b|درهم", re.IGNORECASE), "AED"),
    (re.compile(r"\bgbp\b|£", re.IGNORECASE), "GBP"),
    (re.compile(r"\bqar\b", re.IGNORECASE), "QAR"),
    (re.compile(r"\bkwd\b", re.IGNORECASE), "KWD"),
    (re.compile(r"\bsar\b|ريال|ر\.س", re.IGNORECASE), "SAR"),
]
_COMMERCIAL_PCT_RE = re.compile(r"(\d+(?:\.\d+)?)\s*%")
_COMMERCIAL_NET_DAYS_RE = re.compile(r"(?:\bnet\s*(\d{1,3})\b|(\d{1,3})\s*(?:يوم|أيام|ايام|days?))", re.IGNORECASE)
_COMMERCIAL_MONTHS_RE = re.compile(r"(\d{1,3})\s*(?:شهراً|شهرا|أشهر|اشهر|شهر|months?)", re.IGNORECASE)

# Entity extraction regexes (generic Saudi & international procurement/finance)
_IBAN_RE = re.compile(r"(?<![A-Za-z0-9])SA\d{2}(?:[\s-]?[A-Za-z0-9]){20}(?![A-Za-z0-9])", re.IGNORECASE)
_VAT_RE = re.compile(r"(?<!\d)3\d{13}3(?!\d)")
_CR_RE = re.compile(
    r"(?:سجل\s*تجاري|السجل\s*التجاري|ب?رقم\s*(?:ال)?سجل(?:\s*التجاري)?|C\.?R\.?(?:\s*No\.?|\s*Number)?|CR\s*#?)\s*[:：\-]?\s*(\d{10})(?!\d)",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")
_BANK_LABEL_RE = re.compile(
    r"(?:Bank(?:\s+Name)?|Beneficiary\s+Bank|اسم\s+البنك|البنك|المصرف)\s*[:：\-]\s*([^\n|;,]{2,60})",
    re.IGNORECASE,
)
_KNOWN_BANK_RE = re.compile(
    r"\b(?:Al\s*Rajhi(?:\s+Bank)?|Saudi\s+National\s+Bank|SNB|Riyad\s+Bank|Alinma(?:\s+Bank)?|"
    r"Banque\s+Saudi\s+Fransi|BSF|Arab\s+National\s+Bank|ANB|Bank\s+Albilad|AlJazira|"
    r"Saudi\s+Awwal\s+Bank|SAB|SABB|Gulf\s+International\s+Bank|GIB|"
    r"مصرف\s+الراجحي|البنك\s+الأهلي(?:\s+السعودي)?|بنك\s+الرياض|مصرف\s+الإنماء|"
    r"البنك\s+السعودي\s+الفرنسي|البنك\s+العربي\s+الوطني|بنك\s+البلاد|بنك\s+الجزيرة|البنك\s+السعودي\s+الأول)\b",
    re.IGNORECASE,
)

# Labeled metric regexes
_KV_NUMERIC_RE = re.compile(
    r"(?<![A-Za-z\-])(?P<label>"
    r"Grand\s+Total|Total\s+Amount|Total\s+After\s+VAT|Total\s+Incl\.?\s*VAT|Total|"
    r"Sub[\s\-]?total|Before\s+VAT|Pre[\s\-]?Tax|Net\s+Amount|Net\s+Total|"
    r"VAT(?:\s+15%)?|VAT\s+Amount|Tax(?:\s+Amount)?|Tax|"
    r"Shipping(?:\s+Fee|\s+Cost)?|Freight(?:\s+Cost)?|Handling(?:\s+Fee)?|Delivery\s+Fee|"
    r"Discount|Unit\s+Price|Lead\s+Time|Delivery\s+Time|Warranty|Prepayment|Down\s+Payment|Advance\s+Payment|"
    r"Revenue|COGS|OpEx|Payroll|Net\s+Profit|Gross\s+Profit|Contract\s+Value|Invoice\s+Total|"
    r"الإجمالي\s+الكلي|الإجمالي\s+شامل\s+الضريبة|الإجمالي|الاجمالي|المجموع\s+الكلي|المجموع|"
    r"المبلغ\s+قبل\s+الضريبة|قبل\s+الضريبة|المبلغ\s+الفرعي|"
    r"ضريبة\s+القيمة\s+المضافة|قيمة\s+الضريبة|مبلغ\s+الضريبة|الضريبة|"
    r"رسوم\s+الشحن|تكلفة\s+الشحن|الشحن|التوصيل|المناولة|الخصم|"
    r"مدة\s+التوريد|مدة\s+التسليم|فترة\s+التوريد|دفعة\s+مقدمة|الدفعة\s+المقدمة|"
    r"قيمة\s+العقد|قيمة\s+الفاتورة|صافي\s+الربح|مجمل\s+الربح|إجمالي\s+الإيرادات|إجمالي\s+التكاليف|الرواتب"
    r")"
    r"(?:[ \t]*\([^)]{1,18}\))?"
    r"[ \t]*[:：=][ \t]*"
    r"(?P<pre_unit>SAR|USD|EUR|AED|GBP|QAR|KWD|ر\.س|\$|€|£)?[ \t]*"
    r"(?P<num>[-+]?\d{1,3}(?:,\d{3})*(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)"
    r"[ \t]*(?P<post_unit>%|SAR|USD|EUR|AED|GBP|QAR|KWD|ر\.س|ريال(?:\s+سعودي)?|دولار|يورو|days?|weeks?|أيام|ايام|يوم|أسابيع|أسبوع|اسبوع|units?|وحدات|وحدة|pcs)?",
    re.IGNORECASE,
)

# Page/table markers from doc_parser
_PAGE_MARKER_RE = re.compile(r"^\[Page\s+(\d+)\]$", re.IGNORECASE)
_TABLE_MARKER_RE = re.compile(r"^\[Extracted\s+Table\s+(\d+)\]$", re.IGNORECASE)
_SHEET_MARKER_RE = re.compile(r"^#\s*Sheet:\s*(.+)$", re.IGNORECASE)
_PURE_SEP_RE = re.compile(r"^[\s|:\-]+$")

# Cell ref regex for safe Excel formula evaluation
_COL_ROW_RE = re.compile(r"^(?:'([^']+)'|([A-Za-z0-9_]+))?!\$?([A-Za-z]+)\$?(\d+)$")
_LOCAL_REF_RE = re.compile(r"^\$?([A-Za-z]+)\$?(\d+)$")


@dataclass
class VerifiedFact:
    fact_id: str
    label: str
    value: str
    numeric_value: str | None
    unit: str
    source_ref: str
    category: str
    raw_text: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _to_decimal(val: Any) -> Decimal | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, Decimal):
        return val
    if isinstance(val, (int, float)):
        try:
            d = Decimal(str(val))
            return d if d.is_finite() else None
        except InvalidOperation:
            return None
    s = normalize_arabic_digits(str(val)).strip()
    if not s or s in ("-", "—", "N/A", "n/a", "null", "None"):
        return None
    # Strip currency tokens, commas, whitespace, %
    cleaned = re.sub(r"(?:SAR|USD|EUR|GBP|AED|QAR|KWD|ر\.س|ريال|سعودي|دولار|يورو|[$€£,%])", "", s, flags=re.IGNORECASE)
    cleaned = cleaned.replace(" ", "").replace("\t", "")
    # Handle accounting parentheses e.g. (1,200.00)
    neg = False
    if cleaned.startswith("(") and cleaned.endswith(")"):
        neg = True
        cleaned = cleaned[1:-1]
    if not cleaned:
        return None
    try:
        d = Decimal(cleaned)
        if not d.is_finite():
            return None
        return -d if neg else d
    except InvalidOperation:
        return None


def _fmt_dec(d: Decimal) -> str:
    if d == d.to_integral_value():
        return str(int(d))
    q = d.quantize(_TWO, rounding=ROUND_HALF_UP)
    if abs(d - q) < Decimal("0.0001"):
        return f"{q:.2f}"
    return format(d.normalize(), "f")


def _norm_unit(raw_unit: str | None, fallback_header: str = "", value: Decimal | None = None) -> str:
    if raw_unit:
        u = raw_unit.strip().lower()
        if u in _UNIT_ALIASES:
            return _UNIT_ALIASES[u]
        for pat, cur_code in _CURRENCY_IN_TEXT_RE:
            if pat.search(raw_unit):
                return cur_code
        if u.endswith("%"):
            return "%"

    hdr = (fallback_header or "").lower()

    # 1. Explicit currency strictly takes priority over '%' (e.g. 'ضريبة 15% (SAR)')
    for pat, cur_code in _CURRENCY_IN_TEXT_RE:
        if pat.search(hdr):
            return cur_code

    # 2. Duration units
    if any(k in hdr for k in ("day", "يوم", "أيام", "ايام", "lead time", "مدة التوريد", "مدة التسليم")):
        return "days"
    if any(k in hdr for k in ("month", "شهر", "أشهر", "شهراً", "شهرا")):
        return "months"

    # 3. Quantity units (guard against 'unit price' / 'سعر الوحدة')
    is_price_header = any(k in hdr for k in ("price", "cost", "سعر", "تكلفة"))
    if any(k in hdr for k in ("qty", "quantity", "كمية", "الكمية", "وحدات")):
        return "units"
    if "unit" in hdr and not is_price_header:
        return "units"

    # 4. Tax/monetary amount headers containing '%' without explicit currency (e.g. 'VAT 15%')
    if _MONETARY_AMOUNT_WITH_PCT_RE.search(hdr) and not _PCT_QUALIFIER_RE.search(hdr):
        if "%" not in hdr or value is None or abs(value) > Decimal("100") or re.search(r"\b15\s*%", hdr):
            return "SAR"

    # 5. True percentage / discount / margin / rate headers
    if "%" in hdr or _PCT_QUALIFIER_RE.search(hdr):
        if value is not None and abs(value) > Decimal("100") and _MONETARY_AMOUNT_WITH_PCT_RE.search(hdr):
            return "SAR"
        return "%"

    # 6. General monetary fallback
    if _MONEY_HEADER_RE.search(hdr) and not _NON_MONEY_HEADER_RE.search(hdr):
        return "SAR"
    return ""


def _col_letters_to_idx(letters: str) -> int:
    idx = 0
    for ch in letters.upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx


def _idx_to_col_letters(idx: int) -> str:
    out = ""
    n = idx
    while n > 0:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


# ---------------------------------------------------------------------------
# Safe pure-Python Excel Formula Evaluator (Decimal, zero eval())
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(
    r"""
    (?P<SPACE>\s+) |
    (?P<FUNC>[A-Za-z_][A-Za-z0-9_]*)\s*(?=\() |
    (?P<REF>(?:'[^']+'|[A-Za-z0-9_]+)?!\$?[A-Za-z]+\$?\d+(?::\$?[A-Za-z]+\$?\d+)?|\$?[A-Za-z]+\$?\d+(?::\$?[A-Za-z]+\$?\d+)?) |
    (?P<NUM>\d+(?:\.\d+)?) |
    (?P<STR>"[^"]*") |
    (?P<OP><=|>=|<>|!=|[+\-*/=<>(),:])
    """,
    re.VERBOSE,
)


class _SafeExcelEvaluator:
    def __init__(self, raw_sheets: dict[str, dict[tuple[int, int], Any]], cached_sheets: dict[str, dict[tuple[int, int], Any]]) -> None:
        self.raw_sheets = raw_sheets
        self.cached_sheets = cached_sheets
        self.memo: dict[tuple[str, int, int], Decimal | str | None] = {}
        self.visiting: set[tuple[str, int, int]] = set()
        self.ranges_used: dict[tuple[str, int, int], list[str]] = {}

    def _resolve_sheet(self, name: str | None, current_sheet: str) -> str:
        if not name:
            return current_sheet
        clean = name.strip("'")
        if clean in self.raw_sheets:
            return clean
        for s in self.raw_sheets:
            if s.lower() == clean.lower():
                return s
        return clean

    def eval_cell(self, sheet: str, row: int, col: int) -> Decimal | str | None:
        key = (sheet, row, col)
        if key in self.memo:
            return self.memo[key]
        if key in self.visiting:
            return None

        raw_val = self.raw_sheets.get(sheet, {}).get((row, col))
        cached_val = self.cached_sheets.get(sheet, {}).get((row, col))

        if isinstance(raw_val, str) and raw_val.startswith("="):
            # Prefer cached numeric value only if present; otherwise evaluate formula safely in Decimal
            if cached_val is not None:
                dec = _to_decimal(cached_val)
                res: Decimal | str | None = dec if dec is not None else str(cached_val)
                self.memo[key] = res
                # Record range references for provenance even when cached value exists
                self._record_ranges(key, sheet, raw_val[1:])
                return res
            self.visiting.add(key)
            try:
                res = self._eval_expr_str(raw_val[1:], sheet, origin=key)
            except Exception:
                res = None
            finally:
                self.visiting.discard(key)
            self.memo[key] = res
            return res

        dec = _to_decimal(raw_val if raw_val is not None else cached_val)
        if dec is not None:
            self.memo[key] = dec
            return dec
        if raw_val is not None:
            self.memo[key] = str(raw_val)
            return str(raw_val)
        return None

    def _record_ranges(self, origin: tuple[str, int, int], current_sheet: str, expr: str) -> None:
        for m in _TOKEN_RE.finditer(expr):
            ref = m.group("REF")
            if ref and ":" in ref:
                rng = self._format_range_ref(ref, current_sheet)
                if rng:
                    self.ranges_used.setdefault(origin, []).append(rng)

    def _format_range_ref(self, ref: str, current_sheet: str) -> str:
        if "!" in ref:
            sh_part, coords = ref.split("!", 1)
            sh = self._resolve_sheet(sh_part, current_sheet)
        else:
            sh = current_sheet
            coords = ref
        cleaned = coords.replace("$", "").upper()
        return f"Sheet: {sh}!{cleaned}"

    def _expand_range_cells(
        self, ref: str, current_sheet: str, origin: tuple[str, int, int] | None = None
    ) -> list[Decimal | str | None]:
        if "!" in ref:
            sh_part, coords = ref.split("!", 1)
            sh = self._resolve_sheet(sh_part, current_sheet)
        else:
            sh = current_sheet
            coords = ref
        if origin is not None and ":" in coords:
            self.ranges_used.setdefault(origin, []).append(f"Sheet: {sh}!{coords.replace('$', '').upper()}")
        parts = coords.split(":")
        if len(parts) == 1:
            m = _LOCAL_REF_RE.match(parts[0])
            if not m:
                return []
            c, r = _col_letters_to_idx(m.group(1)), int(m.group(2))
            return [self.eval_cell(sh, r, c)]
        if len(parts) == 2:
            m1, m2 = _LOCAL_REF_RE.match(parts[0]), _LOCAL_REF_RE.match(parts[1])
            if not m1 or not m2:
                return []
            c1, r1 = _col_letters_to_idx(m1.group(1)), int(m1.group(2))
            c2, r2 = _col_letters_to_idx(m2.group(1)), int(m2.group(2))
            out: list[Decimal | str | None] = []
            for r in range(min(r1, r2), max(r1, r2) + 1):
                for c in range(min(c1, c2), max(c1, c2) + 1):
                    out.append(self.eval_cell(sh, r, c))
            return out
        return []

    def _expand_range(self, ref: str, current_sheet: str, origin: tuple[str, int, int] | None = None) -> list[Decimal]:
        return [v for v in self._expand_range_cells(ref, current_sheet, origin=origin) if isinstance(v, Decimal)]

    @staticmethod
    def _matches_excel_criteria(cell_val: Decimal | str | None, criteria: Any) -> bool:
        if criteria is None:
            return cell_val is None or str(cell_val).strip() == ""
        crit_str = str(criteria).strip()
        # Operator-prefixed criteria (e.g. ">=10", "<>0", "=abc")
        op_m = re.match(r"^(<=|>=|<>|!=|<|>|=)(.*)$", crit_str)
        if op_m:
            op, rhs = op_m.group(1), op_m.group(2).strip()
            cd = _to_decimal(cell_val)
            rd = _to_decimal(rhs)
            if cd is not None and rd is not None:
                if op == "=":
                    return cd == rd
                if op in ("<>", "!="):
                    return cd != rd
                if op == "<":
                    return cd < rd
                if op == "<=":
                    return cd <= rd
                if op == ">":
                    return cd > rd
                if op == ">=":
                    return cd >= rd
            cs = str(cell_val or "").strip().lower()
            rs = rhs.lower()
            return (cs == rs) if op == "=" else (cs != rs) if op in ("<>", "!=") else False
        # Plain equality (numeric first, then case-insensitive string)
        rd = _to_decimal(criteria)
        cd = _to_decimal(cell_val)
        if rd is not None and cd is not None:
            return cd == rd
        return str(cell_val or "").strip().lower() == crit_str.lower()

    def _eval_expr_str(self, expr: str, current_sheet: str, origin: tuple[str, int, int] | None = None) -> Decimal | str | None:
        tokens: list[tuple[str, str]] = []
        pos = 0
        while pos < len(expr):
            m = _TOKEN_RE.match(expr, pos)
            if not m:
                return None
            pos = m.end()
            kind = m.lastgroup
            if kind == "SPACE" or kind is None:
                continue
            tokens.append((kind, m.group(kind)))
        if not tokens:
            return None

        idx = 0

        def peek() -> tuple[str, str] | None:
            return tokens[idx] if idx < len(tokens) else None

        def consume() -> tuple[str, str]:
            nonlocal idx
            tok = tokens[idx]
            idx += 1
            return tok

        def parse_comparison() -> Any:
            left = parse_add()
            tok = peek()
            if tok and tok[0] == "OP" and tok[1] in ("=", "<>", "!=", "<", "<=", ">", ">="):
                op = consume()[1]
                right = parse_add()
                ld = _to_decimal(left)
                rd = _to_decimal(right)
                if ld is not None and rd is not None:
                    if op == "=":
                        return ld == rd
                    if op in ("<>", "!="):
                        return ld != rd
                    if op == "<":
                        return ld < rd
                    if op == "<=":
                        return ld <= rd
                    if op == ">":
                        return ld > rd
                    if op == ">=":
                        return ld >= rd
                ls, rs = str(left or ""), str(right or "")
                return (ls == rs) if op == "=" else (ls != rs)
            return left

        def parse_add() -> Any:
            val = parse_mul()
            while True:
                tok = peek()
                if tok and tok[0] == "OP" and tok[1] in ("+", "-"):
                    op = consume()[1]
                    rhs = parse_mul()
                    ld, rd = _to_decimal(val) or _ZERO, _to_decimal(rhs) or _ZERO
                    val = (ld + rd) if op == "+" else (ld - rd)
                else:
                    break
            return val

        def parse_mul() -> Any:
            val = parse_unary()
            while True:
                tok = peek()
                if tok and tok[0] == "OP" and tok[1] in ("*", "/"):
                    op = consume()[1]
                    rhs = parse_unary()
                    ld, rd = _to_decimal(val) or _ZERO, _to_decimal(rhs) or _ZERO
                    if op == "*":
                        val = ld * rd
                    else:
                        val = (ld / rd) if rd != _ZERO else _ZERO
                else:
                    break
            return val

        def parse_unary() -> Any:
            tok = peek()
            if tok and tok[0] == "OP" and tok[1] in ("+", "-"):
                op = consume()[1]
                val = _to_decimal(parse_unary()) or _ZERO
                return -val if op == "-" else val
            return parse_primary()

        def parse_func_args() -> list[tuple[str, Any]]:
            # Expect '(' already consumed
            args: list[tuple[str, Any]] = []
            while True:
                tok = peek()
                if tok is None or (tok[0] == "OP" and tok[1] == ")"):
                    if tok:
                        consume()
                    break
                # Check direct range token followed by ',' or ')'
                if tok[0] == "REF" and ":" in tok[1]:
                    ref_tok = consume()[1]
                    args.append(("range_raw", self._expand_range_cells(ref_tok, current_sheet, origin=origin)))
                else:
                    args.append(("val", parse_comparison()))
                nxt = peek()
                if nxt and nxt[0] == "OP" and nxt[1] == ",":
                    consume()
                    continue
                if nxt and nxt[0] == "OP" and nxt[1] == ")":
                    consume()
                    break
                break
            return args

        def flatten_nums(args: list[tuple[str, Any]]) -> list[Decimal]:
            nums: list[Decimal] = []
            for kind, val in args:
                if kind == "range":
                    nums.extend(val)
                elif kind == "range_raw":
                    nums.extend(v for v in val if isinstance(v, Decimal))
                else:
                    d = _to_decimal(val)
                    if d is not None:
                        nums.append(d)
            return nums

        def arg_cells(arg: tuple[str, Any]) -> list[Decimal | str | None]:
            kind, val = arg
            if kind in ("range_raw", "range"):
                return list(val)
            return [val]

        def parse_primary() -> Any:
            tok = peek()
            if tok is None:
                return _ZERO
            kind, text = tok
            if kind == "NUM":
                consume()
                return Decimal(text)
            if kind == "STR":
                consume()
                return text[1:-1]
            if kind == "FUNC":
                fname = consume()[1].upper()
                if peek() and peek()[1] == "(":
                    consume()
                args = parse_func_args()
                if fname == "SUM":
                    return sum(flatten_nums(args), _ZERO)
                if fname in ("AVERAGE", "AVG"):
                    nums = flatten_nums(args)
                    return (sum(nums, _ZERO) / Decimal(len(nums))) if nums else _ZERO
                if fname == "MIN":
                    nums = flatten_nums(args)
                    return min(nums) if nums else _ZERO
                if fname == "MAX":
                    nums = flatten_nums(args)
                    return max(nums) if nums else _ZERO
                if fname == "COUNT":
                    return Decimal(len(flatten_nums(args)))
                if fname == "ROUND":
                    nums = flatten_nums(args)
                    if not nums:
                        return _ZERO
                    digits = int(nums[1]) if len(nums) > 1 else 0
                    quant = Decimal("1").scaleb(-max(0, digits))
                    return nums[0].quantize(quant, rounding=ROUND_HALF_UP)
                if fname == "ABS":
                    nums = flatten_nums(args)
                    return abs(nums[0]) if nums else _ZERO
                if fname == "IF":
                    cond = bool(args[0][1]) if len(args) > 0 else False
                    if cond:
                        return args[1][1] if len(args) > 1 else _ZERO
                    return args[2][1] if len(args) > 2 else _ZERO
                if fname in ("SUMIF", "AVERAGEIF", "COUNTIF"):
                    if len(args) < 2:
                        return _ZERO
                    crit_cells = arg_cells(args[0])
                    criteria = args[1][1]
                    val_cells = arg_cells(args[2]) if len(args) >= 3 else crit_cells
                    matched_nums: list[Decimal] = []
                    matched_cnt = 0
                    for idx_c, cval in enumerate(crit_cells):
                        if self._matches_excel_criteria(cval, criteria):
                            matched_cnt += 1
                            if idx_c < len(val_cells):
                                vdec = val_cells[idx_c] if isinstance(val_cells[idx_c], Decimal) else _to_decimal(val_cells[idx_c])
                                if vdec is not None:
                                    matched_nums.append(vdec)
                    if fname == "COUNTIF":
                        return Decimal(matched_cnt)
                    if fname == "SUMIF":
                        return sum(matched_nums, _ZERO)
                    return (sum(matched_nums, _ZERO) / Decimal(len(matched_nums))) if matched_nums else _ZERO
                if fname in ("SUMIFS", "AVERAGEIFS", "COUNTIFS"):
                    if fname == "COUNTIFS":
                        if len(args) < 2:
                            return _ZERO
                        pairs = [(arg_cells(args[k]), args[k + 1][1]) for k in range(0, len(args) - 1, 2)]
                        length = len(pairs[0][0]) if pairs else 0
                        cnt = 0
                        for idx_c in range(length):
                            if all(idx_c < len(cr_list) and self._matches_excel_criteria(cr_list[idx_c], cr_val) for cr_list, cr_val in pairs):
                                cnt += 1
                        return Decimal(cnt)
                    if len(args) < 3:
                        return _ZERO
                    val_cells = arg_cells(args[0])
                    pairs = [(arg_cells(args[k]), args[k + 1][1]) for k in range(1, len(args) - 1, 2)]
                    matched_nums = []
                    for idx_c in range(len(val_cells)):
                        if all(idx_c < len(cr_list) and self._matches_excel_criteria(cr_list[idx_c], cr_val) for cr_list, cr_val in pairs):
                            vdec = val_cells[idx_c] if isinstance(val_cells[idx_c], Decimal) else _to_decimal(val_cells[idx_c])
                            if vdec is not None:
                                matched_nums.append(vdec)
                    if fname == "SUMIFS":
                        return sum(matched_nums, _ZERO)
                    return (sum(matched_nums, _ZERO) / Decimal(len(matched_nums))) if matched_nums else _ZERO
                return _ZERO
            if kind == "REF":
                consume()
                if ":" in text:
                    nums = self._expand_range(text, current_sheet, origin=origin)
                    return sum(nums, _ZERO)
                if "!" in text:
                    sh_part, coord = text.split("!", 1)
                    sh = self._resolve_sheet(sh_part, current_sheet)
                else:
                    sh = current_sheet
                    coord = text
                m = _LOCAL_REF_RE.match(coord)
                if not m:
                    return _ZERO
                c, r = _col_letters_to_idx(m.group(1)), int(m.group(2))
                return self.eval_cell(sh, r, c)
            if kind == "OP" and text == "(":
                consume()
                val = parse_comparison()
                if peek() and peek()[1] == ")":
                    consume()
                return val
            consume()
            return _ZERO

        result = parse_comparison()
        if isinstance(result, bool):
            return Decimal(1) if result else Decimal(0)
        if isinstance(result, Decimal):
            return result
        if isinstance(result, str):
            return result
        return _to_decimal(result)


_TABLE_HEADER_TOKEN_RE = re.compile(
    r"(?:رمز\s*الصنف|كود\s*الصنف|رقم\s*الصنف|وصف\s*الصنف|اسم\s*الصنف|الوصف|الصنف|البند|البيان|"
    r"الكمية|كمية|عدد|الوحدات|سعر\s*الوحدة|السعر|الخصم|الشحن|"
    r"الإجمالي|الاجمالي|المجموع|ضريبة|الضريبة|مدة\s*التوريد|متوسط\s*التوريد|مدة\s*التسليم|"
    r"المورد|اسم\s*المورد|شروط\s*الدفع|غرامة|الضمان|السجل\s*التجاري|الرقم\s*الضريبي|الآيبان|الايبان|البريد|"
    r"\bsku\b|item\s*code|\bitem\b|description|\bdesc\b|\bqty\b|quantity|unit\s*price|\bprice\b|"
    r"discount|shipping|subtotal|sub[\s\-]?total|\btotal\b|\bvat\b|\btax\b|amount|"
    r"lead\s*time|supplier|vendor|payment\s*terms|penalty|warranty|\biban\b|email)",
    re.IGNORECASE,
)
_METADATA_VALUE_CELL_RE = re.compile(
    r"(?:^\d{4}-\d{2}-\d{2}(?:\s+\d{2}:\d{2}(?::\d{2})?)?$|^SA\d{2}[A-Z0-9]{20}$|@|"
    r"^(?:PO|INV|RFQ|QT|SO|GRN|CN|DN)[\-/]\d|^\d{10}$|^\d{15}$|^(?:SAR|USD|EUR|AED|GBP|QAR|KWD)$)",
    re.IGNORECASE,
)


def _detect_excel_header_row(
    rmap: dict[tuple[int, int], Any], max_r: int, max_c: int
) -> tuple[int, dict[int, str]]:
    """Locate the true tabular header row in an Excel sheet, skipping title banners and top Key:Value metadata rows."""
    best_row = 0
    best_headers: dict[int, str] = {}
    best_score: tuple[int, float, int] = (-1000, -1.0, 0)
    fallback_row = 0
    fallback_headers: dict[int, str] = {}

    for r in range(1, min(max_r + 1, 26)):
        non_empty: dict[int, Any] = {
            c: rmap[(r, c)] for c in range(1, max_c + 1) if (r, c) in rmap and str(rmap[(r, c)]).strip() != ""
        }
        if len(non_empty) < 2:
            continue
        str_cells = {
            c: str(v).strip()
            for c, v in non_empty.items()
            if isinstance(v, str) and not str(v).strip().startswith("=") and _to_decimal(v) is None
        }
        if len(str_cells) < 2:
            continue
        if fallback_row == 0:
            fallback_row = r
            fallback_headers = str_cells

        header_hits = 0
        data_val_hits = 0
        for _c, v in non_empty.items():
            if isinstance(v, str):
                sv = v.strip()
                if sv.startswith("="):
                    data_val_hits += 1
                    continue
                if _METADATA_VALUE_CELL_RE.search(sv) or _to_decimal(sv) is not None:
                    data_val_hits += 1
                    continue
                if _TABLE_HEADER_TOKEN_RE.search(sv):
                    header_hits += 1
            else:
                data_val_hits += 1

        if header_hits >= 2:
            cols_sorted = sorted(non_empty.keys())
            has_internal_gap = any(cols_sorted[i + 1] - cols_sorted[i] > 1 for i in range(len(cols_sorted) - 1))
            gap_penalty = 2 if (has_internal_gap and data_val_hits >= 1) else 0
            # Penalize metadata rows heavily when data-like values appear alongside labels
            score_primary = header_hits - (2 * data_val_hits) - gap_penalty
            score_ratio = header_hits / max(1, len(non_empty))
            cand = (score_primary, score_ratio, header_hits)
            if cand > best_score:
                best_score = cand
                best_row = r
                best_headers = {c: str(v).strip() for c, v in non_empty.items() if not (isinstance(v, str) and v.startswith("="))}

    if best_row > 0 and best_score[2] >= 2 and best_score[0] >= 1:
        return best_row, best_headers
    return fallback_row, fallback_headers


def _extract_commercial_term_facts(
    base_lbl: str, s_val: str, src_cell: str, raw_facts: list[dict[str, Any]]
) -> None:
    raw_facts.append(
        {
            "label": base_lbl,
            "value": s_val,
            "numeric_value": None,
            "unit": "",
            "source_ref": src_cell,
            "category": "commercial_term",
            "raw_text": s_val,
        }
    )
    s_norm = normalize_arabic_digits(s_val)
    seen_term_nums: set[tuple[str, str]] = set()
    for pm in _COMMERCIAL_PCT_RE.finditer(s_norm):
        pnum = _fmt_dec(Decimal(pm.group(1)))
        if (pnum, "%") not in seen_term_nums:
            seen_term_nums.add((pnum, "%"))
            raw_facts.append(
                {
                    "label": f"{base_lbl} (%)",
                    "value": pnum,
                    "numeric_value": pnum,
                    "unit": "%",
                    "source_ref": src_cell,
                    "category": "commercial_term",
                    "raw_text": pm.group(0),
                }
            )
    for dm in _COMMERCIAL_NET_DAYS_RE.finditer(s_norm):
        dnum = _fmt_dec(Decimal(dm.group(1) or dm.group(2)))
        if (dnum, "days") not in seen_term_nums:
            seen_term_nums.add((dnum, "days"))
            raw_facts.append(
                {
                    "label": f"{base_lbl} (days)",
                    "value": dnum,
                    "numeric_value": dnum,
                    "unit": "days",
                    "source_ref": src_cell,
                    "category": "commercial_term",
                    "raw_text": dm.group(0),
                }
            )
    for mm in _COMMERCIAL_MONTHS_RE.finditer(s_norm):
        mnum = _fmt_dec(Decimal(mm.group(1)))
        if (mnum, "months") not in seen_term_nums:
            seen_term_nums.add((mnum, "months"))
            raw_facts.append(
                {
                    "label": f"{base_lbl} (months)",
                    "value": mnum,
                    "numeric_value": mnum,
                    "unit": "months",
                    "source_ref": src_cell,
                    "category": "commercial_term",
                    "raw_text": mm.group(0),
                }
            )


def extract_xlsx_facts(path: Path) -> tuple[list[dict[str, Any]], str]:
    """Read an XLSX workbook with formula evaluation in pure Python Decimal and return (facts, markdown_text)."""
    from openpyxl import load_workbook

    wb_raw = load_workbook(str(path), data_only=False)
    wb_val = load_workbook(str(path), data_only=True)
    raw_sheets: dict[str, dict[tuple[int, int], Any]] = {}
    cached_sheets: dict[str, dict[tuple[int, int], Any]] = {}
    sheet_dims: dict[str, tuple[int, int]] = {}
    try:
        for name in wb_raw.sheetnames:
            ws_r = wb_raw[name]
            ws_v = wb_val[name] if name in wb_val.sheetnames else None
            rmap: dict[tuple[int, int], Any] = {}
            cmap: dict[tuple[int, int], Any] = {}
            max_r = 0
            max_c = 0
            for row in ws_r.iter_rows():
                for cell in row:
                    if cell.value is not None:
                        rmap[(cell.row, cell.column)] = cell.value
                        max_r = max(max_r, cell.row)
                        max_c = max(max_c, cell.column)
            if ws_v is not None:
                for row in ws_v.iter_rows():
                    for cell in row:
                        if cell.value is not None:
                            cmap[(cell.row, cell.column)] = cell.value
            raw_sheets[name] = rmap
            cached_sheets[name] = cmap
            sheet_dims[name] = (max_r, max_c)
    finally:
        wb_raw.close()
        wb_val.close()

    evaluator = _SafeExcelEvaluator(raw_sheets, cached_sheets)
    raw_facts: list[dict[str, Any]] = []
    sheet_md_blocks: list[str] = []

    for sheet_name, rmap in raw_sheets.items():
        max_r, max_c = sheet_dims[sheet_name]
        if max_r == 0 or max_c == 0:
            continue

        # Locate the true table header row (skipping top title banners & Key:Value metadata blocks)
        header_row_idx, headers = _detect_excel_header_row(rmap, max_r, max_c)

        # Identify semantic columns for clearer fact labels and filtering
        item_code_col = next((c for c, h in headers.items() if _ITEM_CODE_HEADER_RE.search(h)), None)
        supplier_col = next((c for c, h in headers.items() if _SUPPLIER_HEADER_RE.search(h)), None)

        meta_lines: list[str] = []
        md_rows: list[str] = []
        for r in range(1, max_r + 1):
            non_empty_cols: list[int] = [
                c for c in range(1, max_c + 1)
                if rmap.get((r, c)) is not None or (r, c) in cached_sheets.get(sheet_name, {})
            ]
            if not non_empty_cols:
                continue

            # Split metadata/title rows above the detected table header into clean Key: Value lines
            if header_row_idx > 1 and r < header_row_idx:
                if len(non_empty_cols) == 1:
                    c0 = non_empty_cols[0]
                    title_txt = str(rmap.get((r, c0)) or "").strip()
                    if title_txt:
                        meta_lines.append(title_txt)
                    continue
                idx_ne = 0
                while idx_ne < len(non_empty_cols):
                    c_key = non_empty_cols[idx_ne]
                    v_key = rmap.get((r, c_key))
                    k_str = str(v_key if v_key is not None else "").strip().rstrip(":：").strip()
                    if idx_ne + 1 < len(non_empty_cols) and non_empty_cols[idx_ne + 1] == c_key + 1:
                        c_val = non_empty_cols[idx_ne + 1]
                        v_val = rmap.get((r, c_val))
                        if isinstance(v_val, str) and v_val.startswith("="):
                            ev = evaluator.eval_cell(sheet_name, r, c_val)
                            v_str = _fmt_dec(ev) if isinstance(ev, Decimal) else str(ev or "").strip()
                        else:
                            v_str = str(v_val if v_val is not None else cached_sheets.get(sheet_name, {}).get((r, c_val), "")).strip()
                        if k_str and v_str:
                            meta_lines.append(f"{k_str}: {v_str}")
                            src_cell = f"Sheet: {sheet_name}!{_idx_to_col_letters(c_val)}{r}"
                            if _COMMERCIAL_TERM_HEADER_RE.search(k_str):
                                _extract_commercial_term_facts(k_str, v_str, src_cell, raw_facts)
                            elif not _IDENTITY_COL_HEADER_RE.search(k_str) and not _METADATA_VALUE_CELL_RE.search(v_str) and not _is_identity_number(v_str):
                                m_dec = _to_decimal(v_str)
                                if m_dec is not None:
                                    raw_facts.append(
                                        {
                                            "label": k_str,
                                            "value": _fmt_dec(m_dec),
                                            "numeric_value": _fmt_dec(m_dec),
                                            "unit": _norm_unit(v_str, k_str, value=m_dec),
                                            "source_ref": src_cell,
                                            "category": "metric",
                                            "raw_text": v_str,
                                        }
                                    )
                        elif k_str:
                            meta_lines.append(k_str)
                        idx_ne += 2
                    else:
                        if k_str:
                            meta_lines.append(k_str)
                        idx_ne += 1
                continue

            row_vals: list[str] = []

            # Detect standalone key-value rows (e.g. 'الميزانية المعتمدة (شاملة الضريبة): | 160000')
            is_standalone_kv = False
            kv_label = ""
            if r != header_row_idx and len(non_empty_cols) == 2:
                c1, c2 = non_empty_cols
                v1 = rmap.get((r, c1))
                v2 = rmap.get((r, c2))
                v1_str = str(v1 or "").strip()
                v2_dec = _to_decimal(v2 if not (isinstance(v2, str) and v2.startswith("=")) else cached_sheets.get(sheet_name, {}).get((r, c2)))
                if v1_str and _to_decimal(v1_str) is None and (v2_dec is not None or (isinstance(v2, str) and v2.startswith("="))):
                    if v1_str.endswith((":", "：")) or _BUDGET_LABEL_RE.search(v1_str) or (r > header_row_idx + 1 and not any((r - 1, cc) in rmap for cc in range(1, max_c + 1))):
                        is_standalone_kv = True
                        kv_label = v1_str.rstrip(":：").strip()

            # Pre-build rich row label distinguishing Item Code vs Supplier
            row_label = ""
            if is_standalone_kv:
                row_label = kv_label
            elif r != header_row_idx:
                code_txt = str(rmap.get((r, item_code_col)) or "").strip() if item_code_col else ""
                sup_txt = str(rmap.get((r, supplier_col)) or "").strip() if supplier_col else ""
                if code_txt and sup_txt and item_code_col != supplier_col:
                    row_label = f"Item {code_txt} | Supplier: {sup_txt}"
                elif sup_txt:
                    row_label = f"Supplier: {sup_txt}"
                else:
                    for cc in range(1, max_c + 1):
                        vv = rmap.get((r, cc))
                        if vv is not None and not (isinstance(vv, str) and vv.startswith("=")):
                            sv = str(vv).strip()
                            if sv and _to_decimal(sv) is None:
                                row_label = sv[:80]
                                break

            for c in range(1, max_c + 1):
                raw_v = rmap.get((r, c))
                if raw_v is None and (r, c) not in cached_sheets.get(sheet_name, {}):
                    row_vals.append("")
                    continue
                if isinstance(raw_v, str) and raw_v.startswith("="):
                    evaluated = evaluator.eval_cell(sheet_name, r, c)
                    if isinstance(evaluated, Decimal):
                        val_str = _fmt_dec(evaluated)
                        col_ltr = _idx_to_col_letters(c)
                        hdr = headers.get(c, col_ltr)
                        lbl = kv_label if is_standalone_kv else (f"{row_label} — {hdr}".strip(" —") if row_label else hdr)
                        rngs = evaluator.ranges_used.get((sheet_name, r, c), [])
                        is_simple_agg = bool(re.match(r"^=\s*(?:SUM|AVERAGE|AVG|MIN|MAX)\s*\(", raw_v, re.IGNORECASE)) and "!" not in raw_v
                        src_ref = rngs[0] if (is_simple_agg and rngs) else f"Sheet: {sheet_name}!{col_ltr}{r}"
                        unit = _norm_unit("", kv_label if is_standalone_kv else hdr, value=evaluated)
                        raw_facts.append(
                            {
                                "label": f"{lbl} (Formula {raw_v})",
                                "value": val_str,
                                "numeric_value": val_str,
                                "unit": unit,
                                "source_ref": src_ref,
                                "category": "derived_total",
                                "raw_text": f"{col_ltr}{r}={raw_v} -> {val_str}",
                            }
                        )
                        row_vals.append(val_str)
                    else:
                        s_val = str(evaluated or "")
                        row_vals.append(s_val)
                else:
                    raw_for_dec = raw_v if raw_v is not None else cached_sheets.get(sheet_name, {}).get((r, c))
                    dec = _to_decimal(raw_for_dec)
                    col_ltr = _idx_to_col_letters(c)
                    hdr = headers.get(c, col_ltr)
                    if dec is not None and r != header_row_idx:
                        val_str = _fmt_dec(dec)
                        row_vals.append(val_str)
                        # Skip identity columns (CR/VAT/Phone/National ID/IBAN) from numeric ledger,
                        # while keeping them in eval_md so privacy_xray masks every PII entity.
                        if _IDENTITY_COL_HEADER_RE.search(hdr) or _is_identity_number(str(raw_for_dec)):
                            continue
                        if is_standalone_kv:
                            lbl = kv_label
                            unit = _norm_unit(str(raw_v or ""), kv_label, value=dec) or _norm_unit("", hdr, value=dec)
                        else:
                            lbl = f"{row_label} — {hdr}".strip(" —") if row_label else hdr
                            unit = _norm_unit(str(raw_v or ""), hdr, value=dec)
                        raw_facts.append(
                            {
                                "label": lbl,
                                "value": val_str,
                                "numeric_value": val_str,
                                "unit": unit,
                                "source_ref": f"Sheet: {sheet_name}!{col_ltr}{r}",
                                "category": "metric" if is_standalone_kv else "xlsx_cell",
                                "raw_text": str(raw_v),
                            }
                        )
                    else:
                        s_val = str(raw_v if raw_v is not None else "").strip()
                        row_vals.append(s_val)
                        # Extract commercial term clauses (payment terms, delay penalty, warranty)
                        if s_val and r != header_row_idx and _COMMERCIAL_TERM_HEADER_RE.search(hdr):
                            base_lbl = f"{row_label} — {hdr}" if row_label else hdr
                            src_cell = f"Sheet: {sheet_name}!{col_ltr}{r}"
                            _extract_commercial_term_facts(base_lbl, s_val, src_cell, raw_facts)
            if r == header_row_idx:
                md_rows.append("| " + " | ".join(row_vals) + " |")
                md_rows.append("| " + " | ".join(["---"] * max_c) + " |")
            else:
                md_rows.append("| " + " | ".join(row_vals) + " |")
        if meta_lines or md_rows:
            block_parts = [f"# Sheet: {sheet_name}"]
            if meta_lines:
                block_parts.append("\n".join(meta_lines))
            if md_rows:
                block_parts.append("\n".join(md_rows))
            sheet_md_blocks.append("\n\n".join(block_parts))

    return raw_facts, "\n\n".join(sheet_md_blocks)


# ---------------------------------------------------------------------------
# Upload Helper (reuses doc_parser safely & captures XLSX formulas pre-unlink)
# ---------------------------------------------------------------------------

async def parse_upload_to_doc_descriptor(upload: UploadFile) -> dict[str, Any]:
    filename = Path(upload.filename or "document.txt").name
    ext = Path(filename).suffix.lower()
    if ext not in doc_parser.ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported extension '{ext}'. Allowed: {', '.join(sorted(doc_parser.ALLOWED_EXTENSIONS))}",
        )
    raw = await upload.read()
    if len(raw) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="File exceeds the 25 MB maximum size.",
        )

    tmp_path = config.UPLOADS_TMP_DIR / f"{uuid.uuid4().hex}{ext}"
    xlsx_facts: list[dict[str, Any]] = []
    try:
        tmp_path.write_bytes(raw)
        extracted, ocr_conf, ocr_eng, ocr_warns = doc_parser.extract_text_and_meta(tmp_path, ext)
        if ext == ".xlsx":
            try:
                xlsx_facts, eval_md = extract_xlsx_facts(tmp_path)
                if eval_md:
                    extracted = eval_md
            except Exception:
                xlsx_facts = []
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Could not parse file '{filename}': {exc}",
        ) from exc
    finally:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass

    return {
        "filename": filename,
        "size_bytes": len(raw),
        "text": extracted,
        "xlsx_facts": xlsx_facts,
        "ocr_confidence": ocr_conf,
        "ocr_engine": ocr_eng,
        "ocr_warnings": ocr_warns,
    }


# ---------------------------------------------------------------------------
# Generic Markdown / CSV / TSV Table Extraction
# ---------------------------------------------------------------------------

def _split_csv_safe(line: str) -> list[str]:
    try:
        return [c.strip() for c in next(csv.reader(io.StringIO(line)))]
    except Exception:
        return [c.strip() for c in line.split(",")]


def extract_structured_tables(text: str, filename: str = "document") -> list[dict[str, Any]]:
    """Extract Markdown pipe, TSV, and CSV tables with page/sheet/table provenance."""
    lines = normalize_arabic_digits(text or "").splitlines()
    tables: list[dict[str, Any]] = []
    cur_page: int | None = None
    cur_sheet: str | None = None
    cur_table_idx = 0
    i = 0
    n = len(lines)

    def _src_prefix() -> str:
        if cur_sheet:
            return f"Sheet: {cur_sheet}"
        if cur_page is not None:
            return f"PDF Page {cur_page}, Table {max(1, cur_table_idx)}"
        if filename.lower().endswith(".csv"):
            return "CSV"
        return f"Table {max(1, cur_table_idx)}"

    while i < n:
        s = lines[i].strip()
        pm = _PAGE_MARKER_RE.match(s)
        if pm:
            cur_page = int(pm.group(1))
            cur_table_idx = 0
            i += 1
            continue
        tm = _TABLE_MARKER_RE.match(s)
        if tm:
            cur_table_idx = int(tm.group(1))
            i += 1
            continue
        sm = _SHEET_MARKER_RE.match(s)
        if sm:
            cur_sheet = sm.group(1).strip()
            cur_table_idx = 0
            i += 1
            continue

        # Markdown pipe table (skip title banner row when followed by header + '---' separator)
        if "|" in s and i + 1 < n and "|" in lines[i + 1]:
            if not _PURE_SEP_RE.match(lines[i + 1].strip()) and i + 2 < n and _PURE_SEP_RE.match(lines[i + 2].strip()):
                i += 1
                continue
            headers = [c.strip() for c in s.strip("|").split("|")]
            j = i + 1
            if _PURE_SEP_RE.match(lines[j].strip()):
                j += 1
            rows: list[list[str]] = []
            while j < n and "|" in lines[j].strip() and not lines[j].strip().startswith(("[Page", "[Extracted", "# Sheet:")):
                rcells = [c.strip() for c in lines[j].strip().strip("|").split("|")]
                if not _PURE_SEP_RE.match(lines[j].strip()) and any(c for c in rcells):
                    rows.append(rcells)
                j += 1
            if len(headers) >= 2 and rows:
                if cur_table_idx == 0:
                    cur_table_idx = len(tables) + 1
                tables.append(
                    {
                        "source": _src_prefix(),
                        "format": "pipe",
                        "headers": headers,
                        "rows": rows,
                    }
                )
                i = j
                continue

        # TSV block
        if "\t" in s and i + 1 < n and "\t" in lines[i + 1]:
            headers = [c.strip() for c in s.split("\t")]
            j = i + 1
            rows = []
            while j < n and "\t" in lines[j]:
                rows.append([c.strip() for c in lines[j].split("\t")])
                j += 1
            if len(headers) >= 2 and rows:
                if cur_table_idx == 0:
                    cur_table_idx = len(tables) + 1
                tables.append(
                    {
                        "source": _src_prefix(),
                        "format": "tsv",
                        "headers": headers,
                        "rows": rows,
                    }
                )
                i = j
                continue

        # CSV block
        if "," in s and not s.startswith("#") and i + 1 < n and "," in lines[i + 1] and not re.search(r"\d,\d{3}", s):
            headers = _split_csv_safe(s)
            if len(headers) >= 2:
                j = i + 1
                rows = []
                while j < n and lines[j].strip() and "," in lines[j] and not lines[j].strip().startswith("#"):
                    rcells = _split_csv_safe(lines[j])
                    if len(rcells) >= 2:
                        rows.append(rcells)
                    j += 1
                if rows:
                    if cur_table_idx == 0:
                        cur_table_idx = len(tables) + 1
                    tables.append(
                        {
                            "source": _src_prefix(),
                            "format": "csv",
                            "headers": headers,
                            "rows": rows,
                        }
                    )
                    i = j
                    continue

        i += 1

    return tables


def extract_entities(text: str, filename: str = "document") -> dict[str, list[dict[str, str]]]:
    """Extract normalized procurement/financial identity markers with line provenance."""
    entities: dict[str, list[dict[str, str]]] = {
        "IBAN": [],
        "CR": [],
        "VAT": [],
        "EMAIL": [],
        "BANK_NAME": [],
    }
    seen: dict[str, set[str]] = {k: set() for k in entities}
    lines = normalize_arabic_digits(text or "").splitlines()

    def _add(kind: str, val: str, line_no: int) -> None:
        cleaned = val.strip()
        if not cleaned:
            return
        norm = re.sub(r"[\s-]+", "", cleaned).upper() if kind == "IBAN" else cleaned.lower()
        if norm in seen[kind]:
            return
        seen[kind].add(norm)
        store_val = re.sub(r"[\s-]+", "", cleaned).upper() if kind == "IBAN" else cleaned
        entities[kind].append({"value": store_val, "source_ref": f"{filename}, Line {line_no}"})

    for idx, line in enumerate(lines, start=1):
        for m in _IBAN_RE.finditer(line):
            compact = re.sub(r"[\s-]+", "", m.group(0)).upper()
            if len(compact) == 24 and compact[:2] == "SA" and compact[2:4].isdigit():
                _add("IBAN", compact, idx)
        for m in _VAT_RE.finditer(line):
            _add("VAT", m.group(0), idx)
        for m in _CR_RE.finditer(line):
            _add("CR", m.group(1), idx)
        for m in _EMAIL_RE.finditer(line):
            _add("EMAIL", m.group(0), idx)
        bm = _BANK_LABEL_RE.search(line)
        if bm:
            _add("BANK_NAME", bm.group(1).strip(" .:-"), idx)
        else:
            km = _KNOWN_BANK_RE.search(line)
            if km:
                _add("BANK_NAME", km.group(0), idx)

    return entities


def _is_total_row_label(label: str) -> bool:
    ll = label.strip().lower()
    return ll in (
        "total", "totals", "grand total", "subtotal", "sub-total", "sum",
        "الإجمالي", "الاجمالي", "المجموع", "الإجمالي الكلي", "الاجمالي الكلي",
    )


def _is_identity_number(val_str: str) -> bool:
    compact = val_str.replace(",", "").replace(".", "").lstrip("+-")
    return compact.isdigit() and len(compact) in (10, 15)


def _compute_procurement_summary_facts(
    tables: list[dict[str, Any]],
    existing_facts: list[dict[str, Any]],
    text: str,
    doc_prefix: str = "",
) -> list[dict[str, Any]]:
    """Compute high-level deterministic RFQ supplier bundle totals, budget variance, and Split Award facts."""
    # Find the richest multi-supplier quote table (most data rows with >= 2 suppliers)
    best_tbl: dict[str, Any] | None = None
    best_meta: dict[str, Any] = {}
    for tbl in tables:
        headers = tbl.get("headers") or []
        rows = tbl.get("rows") or []
        if len(rows) < 2:
            continue
        sup_col = next((i for i, h in enumerate(headers) if _SUPPLIER_HEADER_RE.search(h)), None)
        if sup_col is None:
            continue
        pre_tax_col = next((i for i, h in enumerate(headers) if _PRE_TAX_COL_RE.search(h)), None)
        vat_col = next(
            (i for i, h in enumerate(headers) if _VAT_COL_RE.search(h) and not _PRE_TAX_COL_RE.search(h) and not _INCL_VAT_TOTAL_COL_RE.search(h.replace("ضريبة", "").replace("الضريبة", ""))),
            None,
        )
        # Prefer explicit incl-VAT total column, otherwise any total that isn't pre-tax/VAT
        total_col = next(
            (i for i, h in enumerate(headers) if re.search(r"incl\.?\s*vat|after\s*vat|grand\s*total|شامل\s*الضريبة|الإجمالي\s*شامل|الاجمالي\s*شامل", h, re.IGNORECASE)),
            None,
        )
        if total_col is None:
            total_col = next(
                (i for i, h in enumerate(headers) if _INCL_VAT_TOTAL_COL_RE.search(h) and i != pre_tax_col and i != vat_col and not _VAT_COL_RE.search(h)),
                None,
            )
        if total_col is None:
            continue
        item_col = next((i for i, h in enumerate(headers) if _ITEM_CODE_HEADER_RE.search(h)), None)
        if item_col is None:
            item_col = next((i for i, h in enumerate(headers) if _ITEM_DESC_HEADER_RE.search(h) and i != sup_col), None)
        lead_col = next((i for i, h in enumerate(headers) if _LEAD_TIME_COL_RE.search(h)), None)
        # Require >= 2 distinct suppliers with numeric totals
        distinct_sups: set[str] = set()
        for r in rows:
            if sup_col < len(r) and total_col < len(r):
                sname = r[sup_col].strip()
                if sname and not _is_total_row_label(sname) and _to_decimal(r[total_col]) is not None:
                    distinct_sups.add(sname)
        if len(distinct_sups) < 2:
            continue
        score = len(rows) * 10 + (50 if item_col is not None else 0) + (20 if lead_col is not None else 0)
        if score > best_meta.get("score", -1):
            best_tbl = tbl
            best_meta = {
                "score": score,
                "sup_col": sup_col,
                "item_col": item_col,
                "pre_tax_col": pre_tax_col,
                "vat_col": vat_col,
                "total_col": total_col,
                "lead_col": lead_col,
            }

    if best_tbl is None:
        return []

    headers = best_tbl["headers"]
    rows = best_tbl["rows"]
    src = best_tbl.get("source") or "RFQ Table"
    sup_col = best_meta["sup_col"]
    item_col = best_meta["item_col"]
    pre_tax_col = best_meta["pre_tax_col"]
    vat_col = best_meta["vat_col"]
    total_col = best_meta["total_col"]
    lead_col = best_meta["lead_col"]
    cur_unit = _norm_unit("", headers[total_col]) or "SAR"

    sup_totals: dict[str, Decimal] = {}
    sup_pretax: dict[str, Decimal] = {}
    sup_vat: dict[str, Decimal] = {}
    sup_leads: dict[str, list[Decimal]] = {}
    sup_counts: dict[str, int] = {}
    item_quotes: dict[str, list[tuple[str, Decimal]]] = {}
    quote_rows = 0

    for r in rows:
        if sup_col >= len(r) or total_col >= len(r):
            continue
        sname = r[sup_col].strip()
        if not sname or _is_total_row_label(sname):
            continue
        tval = _to_decimal(r[total_col])
        if tval is None:
            continue
        quote_rows += 1
        sup_totals[sname] = sup_totals.get(sname, _ZERO) + tval
        sup_counts[sname] = sup_counts.get(sname, 0) + 1
        if pre_tax_col is not None and pre_tax_col < len(r):
            pv = _to_decimal(r[pre_tax_col])
            if pv is not None:
                sup_pretax[sname] = sup_pretax.get(sname, _ZERO) + pv
        if vat_col is not None and vat_col < len(r):
            vv = _to_decimal(r[vat_col])
            if vv is not None:
                sup_vat[sname] = sup_vat.get(sname, _ZERO) + vv
        if lead_col is not None and lead_col < len(r):
            lv = _to_decimal(r[lead_col])
            if lv is not None:
                sup_leads.setdefault(sname, []).append(lv)
        if item_col is not None and item_col < len(r):
            icode = r[item_col].strip()
            if icode and not _is_total_row_label(icode):
                item_quotes.setdefault(icode, []).append((sname, tval))

    if len(sup_totals) < 2:
        return []

    # Detect approved budget from existing facts or raw text
    budget_val: Decimal | None = None
    budget_src = src
    for ef in existing_facts:
        if _BUDGET_LABEL_RE.search(str(ef.get("label") or "")) and ef.get("numeric_value") is not None:
            # Skip variance/difference formulas (e.g. 'الفرق عن الميزانية')
            if re.search(r"فرق|variance|diff|formula", str(ef.get("label") or ""), re.IGNORECASE):
                continue
            bd = _to_decimal(ef.get("numeric_value"))
            if bd is not None and bd > _ZERO:
                budget_val = bd
                budget_src = str(ef.get("source_ref") or src)
                break
    if budget_val is None:
        bm = re.search(r"(?:الميزانية(?:\s+المعتمدة)?|approved\s+budget|budget)[^0-9\n]{0,40}(\d[\d,]*(?:\.\d+)?)", normalize_arabic_digits(text or ""), re.IGNORECASE)
        if bm:
            bd = _to_decimal(bm.group(1))
            if bd is not None and bd > _ZERO:
                budget_val = bd

    summary_facts: list[dict[str, Any]] = []

    # Coverage summary
    if item_quotes:
        counts_per_item = [len(qs) for qs in item_quotes.values()]
        min_q, max_q = min(counts_per_item), max(counts_per_item)
        single_src = [ic for ic, qs in item_quotes.items() if len(qs) < 2]
        if min_q == max_q:
            cov_txt = (
                f"{len(item_quotes)} items × {min_q} suppliers each "
                f"({quote_rows} quotes total; {'zero single-source items' if not single_src else 'single-source: ' + ', '.join(single_src)})"
            )
        else:
            cov_txt = (
                f"{len(item_quotes)} items across {len(sup_totals)} suppliers "
                f"({quote_rows} quotes total; min {min_q}/max {max_q} per item; "
                f"{'zero single-source items' if not single_src else 'single-source: ' + ', '.join(single_src)})"
            )
    else:
        cov_txt = f"{len(sup_totals)} suppliers across {quote_rows} quote rows"
    summary_facts.append(
        {
            "label": f"{doc_prefix}RFQ Bid Coverage",
            "value": cov_txt,
            "numeric_value": None,
            "unit": "",
            "source_ref": f"{src} (Python Aggregation)",
            "category": "summary",
            "raw_text": cov_txt,
        }
    )

    if budget_val is not None:
        summary_facts.append(
            {
                "label": f"{doc_prefix}Approved Budget (Incl. VAT)",
                "value": _fmt_dec(budget_val),
                "numeric_value": _fmt_dec(budget_val),
                "unit": cur_unit,
                "source_ref": budget_src,
                "category": "summary",
                "raw_text": _fmt_dec(budget_val),
            }
        )

    # Sort suppliers ascending by total price
    sorted_sups = sorted(sup_totals.items(), key=lambda kv: kv[1])
    for sname, stot in sorted_sups:
        summary_facts.append(
            {
                "label": f"{doc_prefix}Supplier Bundle Total (Incl. VAT) — {sname}",
                "value": _fmt_dec(stot),
                "numeric_value": _fmt_dec(stot),
                "unit": cur_unit,
                "source_ref": f"{src} (Python SUM across {sup_counts[sname]} items)",
                "category": "summary",
                "raw_text": _fmt_dec(stot),
            }
        )
        if sname in sup_pretax:
            summary_facts.append(
                {
                    "label": f"{doc_prefix}Supplier Pre-Tax Total — {sname}",
                    "value": _fmt_dec(sup_pretax[sname]),
                    "numeric_value": _fmt_dec(sup_pretax[sname]),
                    "unit": cur_unit,
                    "source_ref": f"{src} (Python SUM)",
                    "category": "summary",
                    "raw_text": _fmt_dec(sup_pretax[sname]),
                }
            )
        if sname in sup_vat:
            summary_facts.append(
                {
                    "label": f"{doc_prefix}Supplier VAT Total — {sname}",
                    "value": _fmt_dec(sup_vat[sname]),
                    "numeric_value": _fmt_dec(sup_vat[sname]),
                    "unit": cur_unit,
                    "source_ref": f"{src} (Python SUM)",
                    "category": "summary",
                    "raw_text": _fmt_dec(sup_vat[sname]),
                }
            )
        if sname in sup_leads and sup_leads[sname]:
            avg_lead = (sum(sup_leads[sname], _ZERO) / Decimal(len(sup_leads[sname]))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            summary_facts.append(
                {
                    "label": f"{doc_prefix}Supplier Average Lead Time — {sname}",
                    "value": _fmt_dec(avg_lead),
                    "numeric_value": _fmt_dec(avg_lead),
                    "unit": "days",
                    "source_ref": f"{src} (Python AVG)",
                    "category": "summary",
                    "raw_text": _fmt_dec(avg_lead),
                }
            )
        if budget_val is not None:
            variance = budget_val - stot
            summary_facts.append(
                {
                    "label": f"{doc_prefix}Supplier Budget Variance (Budget - Total) — {sname}",
                    "value": _fmt_dec(variance),
                    "numeric_value": _fmt_dec(variance),
                    "unit": cur_unit,
                    "source_ref": f"{src} vs Budget (Python Delta)",
                    "category": "summary",
                    "raw_text": _fmt_dec(variance),
                }
            )

    cheapest_sup, cheapest_tot = sorted_sups[0]
    highest_sup, highest_tot = sorted_sups[-1]
    summary_facts.append(
        {
            "label": f"{doc_prefix}Cheapest Full-Bundle Supplier ({cheapest_sup})",
            "value": _fmt_dec(cheapest_tot),
            "numeric_value": _fmt_dec(cheapest_tot),
            "unit": cur_unit,
            "source_ref": f"{src} (Python MIN)",
            "category": "summary",
            "raw_text": f"{cheapest_sup}: {_fmt_dec(cheapest_tot)} {cur_unit}",
        }
    )
    spread = highest_tot - cheapest_tot
    summary_facts.append(
        {
            "label": f"{doc_prefix}Full-Bundle Price Spread ({highest_sup} - {cheapest_sup})",
            "value": _fmt_dec(spread),
            "numeric_value": _fmt_dec(spread),
            "unit": cur_unit,
            "source_ref": f"{src} (Python Delta)",
            "category": "summary",
            "raw_text": _fmt_dec(spread),
        }
    )

    if sup_leads:
        avg_lead_list = [
            (sname, (sum(vals, _ZERO) / Decimal(len(vals))).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
            for sname, vals in sup_leads.items()
            if vals
        ]
        fastest_sup, fastest_avg = min(avg_lead_list, key=lambda kv: kv[1])
        summary_facts.append(
            {
                "label": f"{doc_prefix}Fastest Average Lead-Time Supplier ({fastest_sup})",
                "value": _fmt_dec(fastest_avg),
                "numeric_value": _fmt_dec(fastest_avg),
                "unit": "days",
                "source_ref": f"{src} (Python MIN AVG)",
                "category": "summary",
                "raw_text": f"{fastest_sup}: {_fmt_dec(fastest_avg)} days",
            }
        )

    # Split Award calculation (cheapest supplier per item)
    if len(item_quotes) >= 2:
        split_total = _ZERO
        breakdown_parts: list[str] = []
        item_winners: list[tuple[str, str, Decimal]] = []
        for icode, quotes in item_quotes.items():
            wsup, wprice = min(quotes, key=lambda kv: kv[1])
            split_total += wprice
            breakdown_parts.append(f"{icode}: {wsup} ({_fmt_dec(wprice)} {cur_unit})")
            item_winners.append((icode, wsup, wprice))
        summary_facts.append(
            {
                "label": f"{doc_prefix}Split Award Optimal Total (Cheapest per Item)",
                "value": _fmt_dec(split_total),
                "numeric_value": _fmt_dec(split_total),
                "unit": cur_unit,
                "source_ref": f"{src} (Python Split Award)",
                "category": "summary",
                "raw_text": _fmt_dec(split_total),
            }
        )
        savings = cheapest_tot - split_total
        summary_facts.append(
            {
                "label": f"{doc_prefix}Split Award Savings vs Cheapest Full Bundle",
                "value": _fmt_dec(savings),
                "numeric_value": _fmt_dec(savings),
                "unit": cur_unit,
                "source_ref": f"{src} (Python Delta)",
                "category": "summary",
                "raw_text": _fmt_dec(savings),
            }
        )
        if budget_val is not None:
            split_var = budget_val - split_total
            summary_facts.append(
                {
                    "label": f"{doc_prefix}Split Award Budget Variance (Budget - Split Award)",
                    "value": _fmt_dec(split_var),
                    "numeric_value": _fmt_dec(split_var),
                    "unit": cur_unit,
                    "source_ref": f"{src} vs Budget (Python Delta)",
                    "category": "summary",
                    "raw_text": _fmt_dec(split_var),
                }
            )
        summary_facts.append(
            {
                "label": f"{doc_prefix}Split Award Breakdown",
                "value": " | ".join(breakdown_parts),
                "numeric_value": None,
                "unit": "",
                "source_ref": f"{src} (Python Split Award)",
                "category": "summary",
                "raw_text": " | ".join(breakdown_parts),
            }
        )
        for icode, wsup, wprice in item_winners:
            summary_facts.append(
                {
                    "label": f"{doc_prefix}Split Award Item Winner — Item {icode} ({wsup})",
                    "value": _fmt_dec(wprice),
                    "numeric_value": _fmt_dec(wprice),
                    "unit": cur_unit,
                    "source_ref": f"{src} (Python MIN per Item)",
                    "category": "summary",
                    "raw_text": f"{icode}: {wsup} ({_fmt_dec(wprice)} {cur_unit})",
                }
            )

    return summary_facts


def build_fact_ledger(documents: list[dict[str, Any]]) -> dict[str, Any]:
    """Build a 100% generic, deterministic Decimal Verified Facts Ledger across one or more documents."""
    raw_facts: list[dict[str, Any]] = []
    all_tables: list[dict[str, Any]] = []
    tools_used_all: list[str] = []
    domain_results_all: dict[str, Any] = {}
    merged_entities: dict[str, list[dict[str, str]]] = {
        "IBAN": [],
        "CR": [],
        "VAT": [],
        "EMAIL": [],
        "BANK_NAME": [],
    }

    for doc in documents:
        filename = str(doc.get("filename") or "document")
        text = str(doc.get("text") or "")
        xlsx_facts = list(doc.get("xlsx_facts") or [])
        multi_doc = len(documents) > 1
        doc_prefix = f"[{filename}] " if multi_doc else ""

        # 1. XLSX cell & formula facts
        for xf in xlsx_facts:
            raw_facts.append(
                {
                    "label": f"{doc_prefix}{xf['label']}",
                    "value": xf["value"],
                    "numeric_value": xf.get("numeric_value"),
                    "unit": xf.get("unit", ""),
                    "source_ref": f"{filename} · {xf['source_ref']}" if multi_doc else xf["source_ref"],
                    "category": xf.get("category", "xlsx_cell"),
                    "raw_text": xf.get("raw_text", ""),
                }
            )

        # 2. Structured Markdown/CSV/TSV tables (skip cell duplication if XLSX facts already cover cells)
        tables = extract_structured_tables(text, filename=filename)
        for tbl in tables:
            all_tables.append({**tbl, "filename": filename})
            headers = tbl["headers"]
            rows = tbl["rows"]
            src = tbl["source"]
            if xlsx_facts:
                continue

            label_col = next((idx for idx, h in enumerate(headers) if _LABEL_HEADER_RE.search(h)), 0)
            col_sums: dict[int, Decimal] = {}
            qty_col = next((idx for idx, h in enumerate(headers) if _QTY_HEADER_RE.search(h)), None)
            price_col = next((idx for idx, h in enumerate(headers) if _UNIT_PRICE_HEADER_RE.search(h)), None)
            total_col = next((idx for idx, h in enumerate(headers) if _LINE_TOTAL_HEADER_RE.search(h) and idx != price_col), None)

            for r_idx, row in enumerate(rows, start=1):
                r_label = row[label_col].strip() if label_col < len(row) else f"Row {r_idx}"
                is_tot = _is_total_row_label(r_label)
                for c_idx, cell in enumerate(row):
                    if c_idx >= len(headers) or c_idx == label_col:
                        continue
                    hdr = headers[c_idx]
                    dec = _to_decimal(cell)
                    if dec is None:
                        continue
                    if _is_identity_number(str(cell)):
                        continue
                    val_str = _fmt_dec(dec)
                    unit = _norm_unit(cell, hdr, value=dec)
                    row_src = (
                        f"CSV Row {r_idx + 1}, Col: {hdr}"
                        if src == "CSV"
                        else f"{src}, Row {r_idx}, Col: {hdr}"
                    )
                    if multi_doc:
                        row_src = f"{filename} · {row_src}"
                    raw_facts.append(
                        {
                            "label": f"{doc_prefix}{r_label} — {hdr}",
                            "value": val_str,
                            "numeric_value": val_str,
                            "unit": unit,
                            "source_ref": row_src,
                            "category": "derived_total" if is_tot else "table_cell",
                            "raw_text": cell,
                        }
                    )
                    if not is_tot and unit != "%":
                        col_sums[c_idx] = col_sums.get(c_idx, _ZERO) + dec

                # Check deterministic Qty * Unit Price if columns exist
                if not is_tot and qty_col is not None and price_col is not None and qty_col < len(row) and price_col < len(row):
                    qv = _to_decimal(row[qty_col])
                    pv = _to_decimal(row[price_col])
                    if qv is not None and pv is not None and qv > _ZERO and pv > _ZERO:
                        expected_line = (qv * pv).quantize(_TWO, rounding=ROUND_HALF_UP)
                        raw_facts.append(
                            {
                                "label": f"{doc_prefix}{r_label} — Computed Line Total (Qty×Price)",
                                "value": _fmt_dec(expected_line),
                                "numeric_value": _fmt_dec(expected_line),
                                "unit": _norm_unit(row[price_col], headers[price_col], value=expected_line) or "SAR",
                                "source_ref": f"{src}, Row {r_idx} (computed)",
                                "category": "derived_total",
                                "raw_text": f"{_fmt_dec(qv)} * {_fmt_dec(pv)}",
                            }
                        )
                        if total_col is not None and total_col < len(row):
                            tv = _to_decimal(row[total_col])
                            if tv is not None and abs(tv - expected_line) > Decimal("0.05"):
                                delta = tv - expected_line
                                raw_facts.append(
                                    {
                                        "label": f"{doc_prefix}{r_label} — Line Arithmetic Delta",
                                        "value": _fmt_dec(delta),
                                        "numeric_value": _fmt_dec(delta),
                                        "unit": "SAR",
                                        "source_ref": f"{src}, Row {r_idx} (check)",
                                        "category": "derived_total",
                                        "raw_text": f"stated={_fmt_dec(tv)} expected={_fmt_dec(expected_line)}",
                                    }
                                )

            # Emit deterministic column sums for monetary/quantity columns when >= 2 data rows
            if len(rows) >= 2:
                for c_idx, csum in col_sums.items():
                    hdr = headers[c_idx]
                    unit = _norm_unit("", hdr, value=csum)
                    if unit in _MONETARY_UNITS or unit == "units":
                        raw_facts.append(
                            {
                                "label": f"{doc_prefix}Sum of {hdr}",
                                "value": _fmt_dec(csum),
                                "numeric_value": _fmt_dec(csum),
                                "unit": unit,
                                "source_ref": f"{src}, Col: {hdr} (Python SUM)",
                                "category": "derived_total",
                                "raw_text": "",
                            }
                        )

        # 2b. High-level multi-supplier RFQ / procurement summary facts (always surfaced first)
        doc_tables = [t for t in all_tables if t.get("filename") == filename]
        rfq_summary_facts = _compute_procurement_summary_facts(doc_tables, raw_facts, text, doc_prefix=doc_prefix)
        has_rfq_summary = bool(rfq_summary_facts)
        if has_rfq_summary:
            raw_facts.extend(rfq_summary_facts)

        # 3. Existing domain_tools deterministic Decimal engines
        tools_used, domain_res, _ = domain_tools.detect_and_run_verified_calculations(text)
        for t in tools_used:
            if t not in tools_used_all:
                tools_used_all.append(t)
        if domain_res:
            domain_results_all[filename] = domain_res
            if "income_statement" in domain_res:
                st = domain_res["income_statement"]
                totals = st["totals"]
                for k, lbl, u in (
                    ("revenue", "Consolidated Revenue", "SAR"),
                    ("cogs", "Consolidated COGS", "SAR"),
                    ("opex", "Consolidated OpEx", "SAR"),
                    ("payroll", "Consolidated Payroll", "SAR"),
                    ("total_costs", "Consolidated Total Costs", "SAR"),
                    ("gross_profit", "Consolidated Gross Profit", "SAR"),
                    ("net_profit", "Consolidated Net Profit", "SAR"),
                    ("gross_margin_pct", "Consolidated Gross Margin", "%"),
                    ("net_margin_pct", "Consolidated Net Margin", "%"),
                ):
                    if k in totals:
                        raw_facts.append(
                            {
                                "label": f"{doc_prefix}{lbl}",
                                "value": totals[k],
                                "numeric_value": totals[k],
                                "unit": u,
                                "source_ref": f"{filename} · domain_tools:income_statement",
                                "category": "domain_calc",
                                "raw_text": "",
                            }
                        )
            # Do not sum competing RFQ suppliers' quotes into a misleading VAT invoice total
            if "vat_invoices" in domain_res and not has_rfq_summary:
                vt = domain_res["vat_invoices"]["totals"]
                for k, lbl in (
                    ("net_amount", "VAT Invoices Pre-Tax Subtotal"),
                    ("vat_amount", "VAT Invoices 15% VAT Total"),
                    ("gross_total", "VAT Invoices Gross Total"),
                ):
                    if k in vt:
                        raw_facts.append(
                            {
                                "label": f"{doc_prefix}{lbl}",
                                "value": vt[k],
                                "numeric_value": vt[k],
                                "unit": "SAR",
                                "source_ref": f"{filename} · domain_tools:saudi_vat",
                                "category": "domain_calc",
                                "raw_text": "",
                            }
                        )
            if "executive_payroll" in domain_res:
                ep = domain_res["executive_payroll"]
                for k, lbl in (
                    ("monthly_total", "Payroll Monthly Total"),
                    ("annual_base_total", "Payroll Annual Base Total"),
                    ("annual_bonus_total", "Payroll Annual Bonus Total"),
                    ("annual_grand_total", "Payroll Annual Grand Total"),
                ):
                    if k in ep:
                        raw_facts.append(
                            {
                                "label": f"{doc_prefix}{lbl}",
                                "value": ep[k],
                                "numeric_value": ep[k],
                                "unit": "SAR",
                                "source_ref": f"{filename} · domain_tools:executive_payroll",
                                "category": "domain_calc",
                                "raw_text": "",
                            }
                        )

        # 4. Labeled key-value numeric facts
        lines = normalize_arabic_digits(text).splitlines()
        for idx, line in enumerate(lines, start=1):
            for m in _KV_NUMERIC_RE.finditer(line):
                lbl = m.group("label").strip()
                raw_num = m.group("num")
                if _is_identity_number(raw_num):
                    continue
                dec = _to_decimal(raw_num)
                if dec is None:
                    continue
                val_str = _fmt_dec(dec)
                raw_unit = m.group("post_unit") or m.group("pre_unit") or ""
                unit = _norm_unit(raw_unit, lbl, value=dec)
                raw_facts.append(
                    {
                        "label": f"{doc_prefix}{lbl}",
                        "value": val_str,
                        "numeric_value": val_str,
                        "unit": unit,
                        "source_ref": f"{filename}, Line {idx}" if multi_doc else f"Line {idx}",
                        "category": "metric",
                        "raw_text": m.group(0).strip(),
                    }
                )

        # 5. Entity identifiers
        ents = extract_entities(text, filename=filename)
        for kind, items in ents.items():
            for item in items:
                merged_entities[kind].append(item)
                raw_facts.append(
                    {
                        "label": f"{doc_prefix}{kind}",
                        "value": item["value"],
                        "numeric_value": None,
                        "unit": "",
                        "source_ref": item["source_ref"],
                        "category": "identity",
                        "raw_text": item["value"],
                    }
                )

    # Stable priority sort: summary -> commercial_term -> domain_calc -> metric -> derived_total -> cells -> identity
    _cat_prio = {
        "summary": 0,
        "commercial_term": 1,
        "domain_calc": 2,
        "metric": 3,
        "derived_total": 4,
        "table_cell": 5,
        "xlsx_cell": 5,
        "identity": 6,
    }

    def _fact_sort_key(rf: dict[str, Any]) -> tuple[int, int]:
        cat = str(rf.get("category") or "metric")
        p = _cat_prio.get(cat, 5)
        src_l = str(rf.get("source_ref") or "").lower()
        sub = 0 if (cat == "derived_total" and any(k in src_l for k in ("summary", "budget", "ملخص", "ميزانية"))) else 1
        return (p, sub)

    raw_facts.sort(key=_fact_sort_key)

    # Deduplicate while preserving priority order and assign F-01, F-02, ...
    deduped: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, str]] = set()
    for rf in raw_facts:
        key = (rf["label"].lower().strip(), str(rf["value"]).strip(), rf["unit"].strip())
        if key in seen_keys:
            continue
        seen_keys.add(key)
        fact_id = f"F-{len(deduped) + 1:02d}"
        vf = VerifiedFact(
            fact_id=fact_id,
            label=rf["label"],
            value=str(rf["value"]),
            numeric_value=rf.get("numeric_value"),
            unit=rf.get("unit", ""),
            source_ref=rf.get("source_ref", ""),
            category=rf.get("category", "metric"),
            raw_text=rf.get("raw_text", ""),
        )
        deduped.append(vf.to_dict())

    return {
        "facts": deduped,
        "fact_count": len(deduped),
        "tables": all_tables,
        "domain_tools_used": tools_used_all,
        "domain_results": domain_results_all,
        "entities": merged_entities,
    }


def format_fact_ledger_for_llm(ledger: dict[str, Any], *, k_factor: float | None = None, max_facts: int = 200) -> str:
    """Format verified facts into a compact, citable XML ledger for LLM grounding."""
    facts: list[dict[str, Any]] = list(ledger.get("facts") or [])[:max_facts]
    lines = ['<VERIFIED_FACT_LEDGER rule="cite [F-XX] for every numeric claim; start from [SUMMARY] facts; never confuse Item Code with Supplier; never recompute or invent figures">']
    for f in facts:
        val_disp = str(f.get("value") or "")
        unit = str(f.get("unit") or "")
        num_str = f.get("numeric_value")
        if k_factor and k_factor > 0 and num_str is not None and unit in _MONETARY_UNITS:
            dec = _to_decimal(num_str)
            if dec is not None:
                scaled = float(dec) * k_factor
                val_disp = f"[AMT:{_format_scaled_inner(scaled)}]"
        unit_suffix = f" {unit}" if unit else ""
        cat = str(f.get("category") or "")
        cat_tag = " [SUMMARY]" if cat == "summary" else (" [COMMERCIAL_TERM]" if cat == "commercial_term" else "")
        lines.append(f"[{f['fact_id']}]{cat_tag} {f['label']} = {val_disp}{unit_suffix} (Source: {f['source_ref']})")
    lines.append("</VERIFIED_FACT_LEDGER>")
    return "\n".join(lines)
