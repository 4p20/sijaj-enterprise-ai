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


def _norm_unit(raw_unit: str | None, fallback_header: str = "") -> str:
    if raw_unit:
        u = raw_unit.strip().lower()
        if u in _UNIT_ALIASES:
            return _UNIT_ALIASES[u]
    hdr = (fallback_header or "").lower()
    if "%" in hdr or "margin" in hdr or "percent" in hdr or "pct" in hdr or "هامش" in hdr or "نسبة" in hdr:
        return "%"
    if "day" in hdr or "يوم" in hdr or "أيام" in hdr or "ايام" in hdr or "lead time" in hdr:
        return "days"
    if any(k in hdr for k in ("qty", "quantity", "unit", "كمية", "وحدات")):
        return "units"
    for cur in ("usd", "eur", "aed", "gbp", "qar", "kwd"):
        if re.search(rf"\b{cur}\b", hdr):
            return cur.upper()
    if "sar" in hdr or "ريال" in hdr or "ر.س" in hdr:
        return "SAR"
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

    def _expand_range(self, ref: str, current_sheet: str, origin: tuple[str, int, int] | None = None) -> list[Decimal]:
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
            v = self.eval_cell(sh, r, c)
            return [v] if isinstance(v, Decimal) else []
        if len(parts) == 2:
            m1, m2 = _LOCAL_REF_RE.match(parts[0]), _LOCAL_REF_RE.match(parts[1])
            if not m1 or not m2:
                return []
            c1, r1 = _col_letters_to_idx(m1.group(1)), int(m1.group(2))
            c2, r2 = _col_letters_to_idx(m2.group(1)), int(m2.group(2))
            out: list[Decimal] = []
            for r in range(min(r1, r2), max(r1, r2) + 1):
                for c in range(min(c1, c2), max(c1, c2) + 1):
                    v = self.eval_cell(sh, r, c)
                    if isinstance(v, Decimal):
                        out.append(v)
            return out
        return []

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
                    args.append(("range", self._expand_range(ref_tok, current_sheet, origin=origin)))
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
                else:
                    d = _to_decimal(val)
                    if d is not None:
                        nums.append(d)
            return nums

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

        # Identify header row (first row with >= 2 non-empty string cells)
        header_row_idx = 0
        headers: dict[int, str] = {}
        for r in range(1, min(max_r + 1, 10)):
            str_cells = {c: str(rmap[(r, c)]).strip() for c in range(1, max_c + 1) if (r, c) in rmap and isinstance(rmap[(r, c)], str) and not str(rmap[(r, c)]).startswith("=")}
            if len(str_cells) >= 2:
                header_row_idx = r
                headers = str_cells
                break

        md_rows: list[str] = []
        for r in range(1, max_r + 1):
            row_vals: list[str] = []
            has_any = False
            row_label = ""
            for c in range(1, max_c + 1):
                raw_v = rmap.get((r, c))
                if raw_v is None and (r, c) not in cached_sheets.get(sheet_name, {}):
                    row_vals.append("")
                    continue
                has_any = True
                if isinstance(raw_v, str) and raw_v.startswith("="):
                    evaluated = evaluator.eval_cell(sheet_name, r, c)
                    if isinstance(evaluated, Decimal):
                        val_str = _fmt_dec(evaluated)
                        col_ltr = _idx_to_col_letters(c)
                        hdr = headers.get(c, col_ltr)
                        lbl = f"{row_label} — {hdr}".strip(" —") if row_label else hdr
                        rngs = evaluator.ranges_used.get((sheet_name, r, c), [])
                        src_ref = rngs[0] if rngs else f"Sheet: {sheet_name}!{col_ltr}{r}"
                        unit = _norm_unit("", hdr)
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
                    dec = _to_decimal(raw_v if raw_v is not None else cached_sheets.get(sheet_name, {}).get((r, c)))
                    if dec is not None and r != header_row_idx:
                        val_str = _fmt_dec(dec)
                        col_ltr = _idx_to_col_letters(c)
                        hdr = headers.get(c, col_ltr)
                        lbl = f"{row_label} — {hdr}".strip(" —") if row_label else hdr
                        unit = _norm_unit(str(raw_v or ""), hdr)
                        raw_facts.append(
                            {
                                "label": lbl,
                                "value": val_str,
                                "numeric_value": val_str,
                                "unit": unit,
                                "source_ref": f"Sheet: {sheet_name}!{col_ltr}{r}",
                                "category": "xlsx_cell",
                                "raw_text": str(raw_v),
                            }
                        )
                        row_vals.append(val_str)
                    else:
                        s_val = str(raw_v if raw_v is not None else "").strip()
                        if not row_label and s_val and not _to_decimal(s_val):
                            row_label = s_val[:60]
                        row_vals.append(s_val)
            if has_any:
                if r == header_row_idx:
                    md_rows.append("| " + " | ".join(row_vals) + " |")
                    md_rows.append("| " + " | ".join(["---"] * max_c) + " |")
                else:
                    md_rows.append("| " + " | ".join(row_vals) + " |")
        if md_rows:
            sheet_md_blocks.append(f"# Sheet: {sheet_name}\n" + "\n".join(md_rows))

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

        # Markdown pipe table
        if "|" in s and i + 1 < n and "|" in lines[i + 1]:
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
                    unit = _norm_unit(cell, hdr)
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
                                "unit": _norm_unit(row[price_col], headers[price_col]) or "SAR",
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
                    unit = _norm_unit("", hdr)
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
            if "vat_invoices" in domain_res:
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
                unit = _norm_unit(raw_unit, lbl)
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

    # Deduplicate while preserving order and assign F-01, F-02, ...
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


def format_fact_ledger_for_llm(ledger: dict[str, Any], *, k_factor: float | None = None, max_facts: int = 80) -> str:
    """Format verified facts into a compact, citable XML ledger for LLM grounding."""
    facts: list[dict[str, Any]] = list(ledger.get("facts") or [])[:max_facts]
    lines = ['<VERIFIED_FACT_LEDGER rule="cite [F-XX] for every numeric claim; never recompute or invent figures">']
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
        lines.append(f"[{f['fact_id']}] {f['label']} = {val_disp}{unit_suffix} (Source: {f['source_ref']})")
    lines.append("</VERIFIED_FACT_LEDGER>")
    return "\n".join(lines)
