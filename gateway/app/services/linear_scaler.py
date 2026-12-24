from __future__ import annotations

import csv
import io
import re
import secrets

from gateway.app.services.pii_engine import RedactionVault, normalize_arabic

_EXISTING_TAG_RE = re.compile(r"\[(?:ID|IBAN|VAT|CR|PHONE|EMAIL|ORG|TERM|PERSON)_\d+\]|\[AMT:[^\]]+\]")
_TERM_TAG_RE = re.compile(r"\[TERM_\d+\]")

# Word-bounded ASCII forbidden keywords (prevents "id" matching "paid"/"ebitda", "no" matching "nominal", etc.)
_FORBIDDEN_ASCII_RE = re.compile(
    r"(?<![a-z])(?:qty|quantity|units?|count|headcount|employees?|year|date|month|day|quarter|period|"
    r"percent|pct|rate|ratio|id|code|no|num|number|sku|index|rank|cr|iban|phone|mobile|tel)(?![a-z])",
    re.IGNORECASE,
)
_FORBIDDEN_AR_KEYWORDS = (
    "عدد", "كميه", "الكميه", "وحدات", "الوحدات", "سنه", "السنه", "عام", "العام",
    "تاريخ", "شهر", "نسبه", "معدل", "رقم", "هويه", "الهويه", "اقامه", "كود",
    "سجل", "ايبان", "جوال", "هاتف",
)
_ID_LIKE_HEADER_ASCII_RE = re.compile(
    r"(?<![a-z])(?:id|code|no|num|number|sku|index|rank|cr|iban|phone|mobile|tel|vat|tax)(?![a-z])",
    re.IGNORECASE,
)
_ID_LIKE_HEADER_AR = (
    "رقم", "هويه", "الهويه", "اقامه", "كود", "سجل", "ايبان", "جوال", "هاتف", "معرف",
)
_TAX_FORBIDDEN_PAIR_RE = re.compile(
    r"(?<![a-z])(?:rate|id|number|num|no|code)(?![a-z])|نسبه|معدل|رقم|كود|%",
    re.IGNORECASE,
)
_TAX_KEYWORDS_RE = re.compile(r"(?<![a-z])(?:vat|tax)(?![a-z])|ضريب|ضريبه|الضريبه", re.IGNORECASE)

_FINANCIAL_ASCII_RE = re.compile(
    r"(?<![a-z])(?:revenue|revenues|sales|cogs|cost|costs|expense|expenses|operating|opex|capex|"
    r"profit|profits|ebitda|ebit|income|net|gross|margin|salary|salaries|wage|wages|payroll|"
    r"compensation|bonus|bonuses|incentive|incentives|commission|commissions|allowance|allowances|"
    r"housing|transport|transportation|overtime|deduction|deductions|gosi|basic|budget|amount|"
    r"total|subtotal|price|value|balance|asset|assets|liability|liabilities|equity|cash|spend|"
    r"spending|invoice|invoices|payment|payments|paid|payable|receivable|due|contract|contracts|"
    r"fee|fees|tax|vat|discount|sar|usd|eur|gbp|aed|qar|kwd)(?![a-z])",
    re.IGNORECASE,
)
_FINANCIAL_AR_KEYWORDS = (
    "ايراد", "ايرادات", "مبيعات", "تكلفه", "تكاليف", "التكاليف", "مصروف", "مصروفات",
    "مصاريف", "نفقات", "تشغيليه", "ربح", "ارباح", "صافي", "مجمل", "راتب", "رواتب",
    "الرواتب", "مسير", "اجر", "اجور", "اساسي", "الاساسي", "بدل", "بدلات", "البدلات",
    "سكن", "نقل", "مكافاه", "مكافات", "حوافز", "بونص", "اضافي", "استقطاع", "استقطاعات",
    "خصم", "خصومات", "تامينات", "مستحق", "المستحق", "ميزانيه", "مبلغ", "المبلغ",
    "اجمالي", "قيمه", "سعر", "رصيد", "اصول", "التزامات", "تدفق", "دخل", "عقد",
    "عقود", "فاتوره", "دفعه", "ريال", "ضريبه",
)

_PURE_NUMBER_RE = re.compile(
    r"^\s*(?:(?:SAR|USD|EUR|GBP|AED|QAR|KWD|ر\.س|\$|€|£)\s*)?([-+]?\d{1,3}(?:,\d{3})*(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)(?:\s*(?:SAR|USD|EUR|GBP|AED|QAR|KWD|ر\.س|ريال))?\s*$",
    re.IGNORECASE,
)

# Inline number token inside a financial cell or whitespace-aligned row (preserves % / currency / tags boundaries)
_INLINE_NUM_TOKEN_RE = re.compile(
    r"(?<![A-Za-z0-9_.\-/])(?P<num>[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)(?P<pct>[ \t]*%)?(?![A-Za-z0-9_.\-/])"
)

# Currency prefix: SAR 1,500,000 or $250,000.50 or ر.س 50000 (horizontal spaces only, word-bounded)
_CURRENCY_PREFIX_RE = re.compile(
    r"(?P<prefix>(?:(?<![A-Za-z0-9_])(?:SAR|USD|EUR|GBP|AED|QAR|KWD|ر\.س)|[$€£])[ \t]*)(?P<num>[-+]?\d{1,3}(?:,\d{3})*(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)(?!\s*%|\d)",
    re.IGNORECASE,
)

# Currency suffix: 1,500,000 SAR or 250000 ريال سعودي or 45,000 ر.س (horizontal spaces only)
_CURRENCY_SUFFIX_RE = re.compile(
    r"(?<![A-Za-z0-9.\-])(?P<num>[-+]?\d{1,3}(?:,\d{3})*(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)(?P<suffix>[ \t]*(?:SAR|USD|EUR|GBP|AED|QAR|KWD|ر\.س|ريال(?:[ \t]+سعودي)?|دولار(?:[ \t]+أمريكي)?|يورو)(?![A-Za-z0-9_]))",
    re.IGNORECASE,
)

# Multi-word header grouping patterns for single-space-separated PDF headers
_MULTIWORD_HEADER_PHRASES = (
    r"Operating\s+Expenses?",
    r"Basic\s+Salary",
    r"Housing\s+Allowance",
    r"Transport(?:ation)?\s+Allowance",
    r"Net\s+Salary",
    r"Gross\s+Salary",
    r"Net\s+Profit",
    r"Gross\s+Profit",
    r"Total\s+Costs?",
    r"Total\s+Revenue",
    r"Total\s+Payroll",
    r"Quantity\s+Units",
    r"Net\s+Margin",
    r"Gross\s+Margin",
    r"Tax\s+Amount",
    r"VAT\s+Amount",
    r"Before\s+Tax",
    r"After\s+Tax",
    r"Employee\s+Name",
    r"Employee\s+ID",
    r"Branch\s+Name",
    r"Cost\s+of\s+Goods(?:\s+Sold)?",
    r"Basic\s+\[TERM_\d+\]",
    r"Net\s+\[TERM_\d+\]",
    r"Gross\s+\[TERM_\d+\]",
    r"Total\s+\[TERM_\d+\]",
    r"اسم\s+الفرع",
    r"اسم\s+الموظف",
    r"إجمالي\s+الإيرادات",
    r"اجمالي\s+الايرادات",
    r"إجمالي\s+التكاليف",
    r"اجمالي\s+التكاليف",
    r"تكلفة\s+البضاعة",
    r"تكلفة\s+المبيعات",
    r"المصروفات\s+التشغيلية",
    r"مسير\s+الرواتب",
    r"إجمالي\s+الرواتب",
    r"الراتب\s+الأساسي",
    r"ال\[TERM_\d+\]\s+الأساسي",
    r"\[TERM_\d+\]\s+الأساسي",
    r"بدل\s+السكن",
    r"بدل\s+النقل",
    r"بدل\s+المواصلات",
    r"صافي\s+الراتب",
    r"صافي\s+ال\[TERM_\d+\]",
    r"صافي\s+الربح",
    r"مجمل\s+الربح",
    r"هامش\s+صافي\s+الربح",
    r"هامش\s+الربح",
    r"عدد\s+الوحدات",
    r"قبل\s+الضريبة",
    r"بعد\s+الضريبة",
    r"مبلغ\s+الضريبة",
    r"قيمة\s+الضريبة",
    r"الرقم\s+الضريبي",
    r"رقم\s+الهوية",
    r"السجل\s+التجاري",
)
_SINGLE_SPACE_HEADER_RE = re.compile(
    rf"(?:{'|'.join(_MULTIWORD_HEADER_PHRASES)}|\[[^\]]+\]|\S+)(?:[ \t]+\((?:SAR|USD|EUR|GBP|AED|%|ريال|ر\.س)\))?",
    re.IGNORECASE,
)

# Continuation line for wrapped 2-line PDF table headers
_HEADER_CONT_UNIT_RE = re.compile(
    r"^\s*(?:\((?:SAR|USD|EUR|GBP|AED|%|ريال|ر\.س)\)|SAR|USD|EUR|Units|Expense|Costs?|Salary|Allowance|Tax|Amount|الأساسي|التشغيلية|السكن|النقل|الربح|الوحدات|الرواتب|المبيعات|\[TERM_\d+\])(?:\s+(?:\((?:SAR|USD|EUR|GBP|AED|%|ريال|ر\.س)\)|SAR|USD|EUR|Units|Expense|Costs?|Salary|Allowance|Tax|Amount|الأساسي|التشغيلية|السكن|النقل|الربح|الوحدات|الرواتب|المبيعات|\[TERM_\d+\]))*\s*$",
    re.IGNORECASE,
)


def generate_scaling_factor() -> float:
    """Generate cryptographically secure k in [0.173, 0.887] avoiding +/-0.02 around 0.25, 0.50, 0.75."""
    low = 173000
    high = 887000
    span = high - low + 1
    while True:
        val = (low + secrets.randbelow(span)) / 1_000_000.0
        if any(abs(val - bad) <= 0.02 for bad in (0.25, 0.50, 0.75)):
            continue
        return val


def _format_scaled_inner(value: float) -> str:
    formatted = f"{value:.6f}".rstrip("0").rstrip(".")
    return formatted if formatted not in ("", "-0") else "0"


def format_unscaled_amount(value: float) -> str:
    """Restore scaled value with smart integer/2-decimal formatting."""
    if abs(value) < 1e-9:
        return "0"
    nearest_int = round(value)
    if abs(value - nearest_int) < 0.01:
        return f"{nearest_int:,}"
    return f"{value:,.2f}"


def _resolve_term_tokens_for_classification(header: str, vault: RedactionVault | None) -> str:
    """Resolve [TERM_n] back to raw words strictly in memory for header classification (never modifies output)."""
    if vault is None or "[TERM_" not in header:
        return header
    return _TERM_TAG_RE.sub(lambda m: vault.token_to_raw.get(m.group(0), m.group(0)), header)


def _normalize_header_text(header: str, vault: RedactionVault | None = None) -> str:
    resolved = _resolve_term_tokens_for_classification(header, vault)
    return normalize_arabic(resolved.strip()).lower()


def _is_id_like_header(header: str, vault: RedactionVault | None = None) -> bool:
    h = _normalize_header_text(header, vault)
    if not h:
        return False
    # Treat pure VAT/Tax amount columns as numeric financial, NOT id-like
    if _TAX_KEYWORDS_RE.search(h) and not _TAX_FORBIDDEN_PAIR_RE.search(h):
        return False
    if _ID_LIKE_HEADER_ASCII_RE.search(h):
        return True
    # Only treat "رقم" as ID-like when not describing a monetary amount
    return any(kw in h for kw in _ID_LIKE_HEADER_AR)


def _classify_column(header: str, vault: RedactionVault | None = None) -> str:
    h = _normalize_header_text(header, vault)
    if not h:
        return "neutral"
    # Replace underscores with spaces so headers like Revenue_SAR / Employee_ID / Net_Salary match word boundaries cleanly
    h_spaced = re.sub(r"[_\-/]+", " ", h)

    # Check VAT/Tax explicitly before forbidden rules
    is_tax = bool(_TAX_KEYWORDS_RE.search(h_spaced))
    if is_tax and not _TAX_FORBIDDEN_PAIR_RE.search(h_spaced) and "%" not in h:
        return "financial"

    if "%" in h or _FORBIDDEN_ASCII_RE.search(h_spaced):
        return "forbidden"
    for kw in _FORBIDDEN_AR_KEYWORDS:
        if kw in h_spaced:
            return "forbidden"

    if _FINANCIAL_ASCII_RE.search(h_spaced):
        return "financial"
    for kw in _FINANCIAL_AR_KEYWORDS:
        if kw in h_spaced:
            return "financial"
    return "neutral"


def _is_year_like(val: float, raw_cell: str) -> bool:
    cleaned = raw_cell.strip()
    if cleaned.isdigit() and len(cleaned) == 4:
        yr = int(cleaned)
        if 1990 <= yr <= 2035:
            return True
    return False


def _is_non_scalable_number_str(raw_num: str, pct_suffix: str = "") -> bool:
    if pct_suffix:
        return True
    compact = raw_num.replace(",", "").lstrip("+-")
    if compact.isdigit() and len(compact) == 4 and 1990 <= int(compact) <= 2035:
        return True
    # Never scale 10-digit/15-digit Saudi IDs, CRs, VAT numbers
    if compact.isdigit() and len(compact) in (10, 15):
        return True
    return False


def _scale_cell_value(cell: str, k: float) -> tuple[str, bool]:
    stripped = cell.strip()
    if not stripped or "%" in stripped or "[" in stripped or "/" in stripped:
        return cell, False
    # Never scale ISO dates
    if re.match(r"^\d{4}-\d{2}-\d{2}", stripped):
        return cell, False
    if _is_year_like(0, stripped):
        return cell, False
    m = _PURE_NUMBER_RE.match(stripped)
    if not m:
        return cell, False
    num_str = m.group(1).replace(",", "")
    compact = num_str.lstrip("+-")
    if compact.isdigit() and len(compact) in (10, 15):
        return cell, False
    try:
        val = float(num_str)
    except ValueError:
        return cell, False
    scaled = val * k
    return f"[AMT:{_format_scaled_inner(scaled)}]", True


def _scale_financial_cell_multi(cell: str, k: float) -> tuple[str, int]:
    """Scale 1 or more monetary numbers inside a financial column cell (handles merged PDF cells)."""
    single, did = _scale_cell_value(cell, k)
    if did:
        return single, 1
    stripped = cell.strip()
    if not stripped:
        return cell, 0
    if re.match(r"^\d{4}-\d{2}-\d{2}", stripped):
        return cell, 0

    count = 0

    def _sub_seg(seg: str) -> str:
        nonlocal count

        def _rep(m: re.Match[str]) -> str:
            nonlocal count
            raw_num = m.group("num")
            pct = m.group("pct") or ""
            if _is_non_scalable_number_str(raw_num, pct):
                return m.group(0)
            try:
                val = float(raw_num.replace(",", ""))
            except ValueError:
                return m.group(0)
            count += 1
            return f"[AMT:{_format_scaled_inner(val * k)}]"

        return _INLINE_NUM_TOKEN_RE.sub(_rep, seg)

    new_cell = _replace_outside_tags(cell, _sub_seg)
    return new_cell, count


def _replace_outside_tags(text: str, replacer) -> str:
    parts: list[str] = []
    last = 0
    for m in _EXISTING_TAG_RE.finditer(text):
        if m.start() > last:
            parts.append(replacer(text[last : m.start()]))
        parts.append(m.group(0))
        last = m.end()
    if last < len(text):
        parts.append(replacer(text[last:]))
    return "".join(parts)


def _scale_csv_block(
    lines: list[str],
    k: float,
    vault: RedactionVault | None = None,
) -> tuple[list[str], int]:
    """Scale monetary columns in a contiguous CSV block."""
    if len(lines) < 2:
        return lines, 0
    try:
        reader = list(csv.reader(io.StringIO("\n".join(lines))))
    except csv.Error:
        return lines, 0
    if len(reader) < 2 or len(reader[0]) < 2:
        return lines, 0
    headers = reader[0]
    col_types = [_classify_column(h, vault) for h in headers]
    if "financial" not in col_types:
        return lines, 0

    scaled_count = 0
    out_buf = io.StringIO()
    writer = csv.writer(out_buf, lineterminator="\n")
    writer.writerow(headers)
    for row in reader[1:]:
        new_row = list(row)
        for idx, cell in enumerate(row):
            if idx < len(col_types) and col_types[idx] == "financial":
                new_cell, did_scale = _scale_cell_value(cell, k)
                if did_scale:
                    new_row[idx] = new_cell
                    scaled_count += 1
        writer.writerow(new_row)
    return out_buf.getvalue().rstrip("\n").split("\n"), scaled_count


def _scale_markdown_table(
    lines: list[str],
    k: float,
    vault: RedactionVault | None = None,
) -> tuple[list[str], int]:
    """Scale monetary columns in a Markdown pipe table."""
    if len(lines) < 3:
        return lines, 0
    headers = [c.strip() for c in lines[0].strip().strip("|").split("|")]
    col_types = [_classify_column(h, vault) for h in headers]
    if "financial" not in col_types:
        return lines, 0

    scaled_count = 0
    out_lines = [lines[0], lines[1]]
    for line in lines[2:]:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        new_cells = list(cells)
        for idx, cell in enumerate(cells):
            if idx < len(col_types) and col_types[idx] == "financial":
                new_cell, cnt = _scale_financial_cell_multi(cell, k)
                if cnt > 0:
                    new_cells[idx] = new_cell
                    scaled_count += cnt
        out_lines.append("| " + " | ".join(new_cells) + " |")
    return out_lines, scaled_count


def _is_separator_line(line: str) -> bool:
    s = line.strip()
    if not s:
        return False
    return bool(re.match(r"^\|?[\s:\-_=|]+\|?$", s) and ("-" in s or "=" in s))


def _is_page_marker(line: str) -> bool:
    return bool(re.match(r"^\s*\[Page\s+\d+\]\s*$", line, re.IGNORECASE))


def _split_header_columns(line: str, vault: RedactionVault | None = None) -> tuple[list[str], str]:
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or stripped.startswith("<"):
        return [], ""
    if "|" in stripped:
        cols = [c.strip() for c in stripped.strip("|").split("|") if c.strip()]
        return (cols, "pipe") if len(cols) >= 2 else ([], "")
    if "\t" in stripped:
        cols = [c.strip() for c in stripped.split("\t") if c.strip()]
        return (cols, "tab") if len(cols) >= 2 else ([], "")
    if re.search(r"[ ]{2,}", stripped):
        cols = [c.strip() for c in re.split(r"[ ]{2,}", stripped) if c.strip()]
        return (cols, "spaces") if len(cols) >= 2 else ([], "")

    # Single-space PDF header fallback: guard against prose sentences / key-value intro lines
    if stripped.endswith((".", "؟", "!", "؛")) or ":" in stripped or "：" in stripped:
        return [], ""
    if re.search(r"\d{1,3}(?:,\d{3})+|\d{4,}", stripped):
        return [], ""

    tokens = [m.group(0).strip() for m in _SINGLE_SPACE_HEADER_RE.finditer(stripped) if m.group(0).strip()]
    if len(tokens) < 3:
        return [], ""
    col_types = [_classify_column(t, vault) for t in tokens]
    fin_cnt = col_types.count("financial")
    typed_cnt = fin_cnt + col_types.count("forbidden")
    if fin_cnt >= 1 and typed_cnt >= 2:
        return tokens, "single_space"
    return [], ""


def _is_table_header_line(line: str, vault: RedactionVault | None = None) -> tuple[list[str], list[str], str] | None:
    stripped = line.strip()
    # Reject key-value metadata lines (e.g. "IBAN: [IBAN_1] | VAT: [VAT_1]") and lines containing entity tokens
    if ":" in stripped or "：" in stripped:
        return None
    if re.search(r"\[(?:ID|IBAN|VAT|CR|PHONE|EMAIL|ORG|PERSON)_\d+\]", stripped):
        return None
    cols, mode = _split_header_columns(line, vault)
    if not cols:
        return None
    # Guard against prose sentences pretending to be pipe/space headers (e.g. containing long data numbers)
    if mode in ("pipe", "tab", "spaces"):
        if re.search(r"\d{1,3}(?:,\d{3})+|\d{5,}", stripped):
            return None
        if len(cols) < 2:
            return None
    col_types = [_classify_column(c, vault) for c in cols]
    if "financial" not in col_types:
        return None
    return cols, col_types, mode


def _collect_outside_tag_number_matches(line: str) -> list[tuple[int, int, str, str]]:
    """Return list of (start, end, raw_num, pct_suffix) for numeric tokens strictly outside [TAG] placeholders."""
    matches: list[tuple[int, int, str, str]] = []
    last = 0
    for tag_m in _EXISTING_TAG_RE.finditer(line):
        if tag_m.start() > last:
            seg = line[last : tag_m.start()]
            for nm in _INLINE_NUM_TOKEN_RE.finditer(seg):
                matches.append((last + nm.start(), last + nm.end(), nm.group("num"), nm.group("pct") or ""))
        last = tag_m.end()
    if last < len(line):
        seg = line[last:]
        for nm in _INLINE_NUM_TOKEN_RE.finditer(seg):
            matches.append((last + nm.start(), last + nm.end(), nm.group("num"), nm.group("pct") or ""))
    return matches


def _apply_replacements(line: str, replacements: list[tuple[int, int, str]]) -> str:
    if not replacements:
        return line
    out = line
    for start, end, repl in sorted(replacements, key=lambda item: item[0], reverse=True):
        out = out[:start] + repl + out[end:]
    return out


def _scale_flexible_row(
    row_line: str,
    headers: list[str],
    col_types: list[str],
    k: float,
    vault: RedactionVault | None = None,
) -> tuple[str, int]:
    """
    Scale a data row against classified table headers even when PDF extraction caused:
    - missing/mismatched pipe delimiters between header and rows
    - single-space-separated rows
    - merged financial numbers inside a single cell
    """
    stripped = row_line.strip()
    if not stripped or _is_separator_line(stripped) or _is_page_marker(stripped):
        return row_line, 0

    # Skip lines with NO digits at all (prose or subheadings)
    if not re.search(r"\d", stripped):
        return row_line, 0

    # Case 1: Pipe- or tab-separated row matching exact header column count
    row_sep = "|" if "|" in row_line else ("\t" if "\t" in row_line else "")
    if row_sep:
        has_start = row_line.lstrip().startswith("|") if row_sep == "|" else False
        has_end = row_line.rstrip().endswith("|") if row_sep == "|" else False
        cells = [c.strip() for c in (row_line.strip().strip("|").split("|") if row_sep == "|" else row_line.split("\t"))]
        if len(cells) == len(col_types):
            new_cells = list(cells)
            scaled_cnt = 0
            for idx, cell in enumerate(cells):
                if col_types[idx] == "financial":
                    new_cell, cnt = _scale_financial_cell_multi(cell, k)
                    if cnt > 0:
                        new_cells[idx] = new_cell
                        scaled_cnt += cnt
            if scaled_cnt > 0:
                if row_sep == "|":
                    rebuilt = " | ".join(new_cells)
                    if has_start:
                        rebuilt = "| " + rebuilt
                    if has_end:
                        rebuilt = rebuilt + " |"
                    return rebuilt, scaled_cnt
                return row_sep.join(new_cells), scaled_cnt
            return row_line, 0

    # Case 2: Mismatched cell count OR whitespace-only row -> numeric slot alignment
    num_matches = _collect_outside_tag_number_matches(row_line)
    if not num_matches:
        return row_line, 0

    # Ignore pure single-number date/year/percentage-only lines
    if len(num_matches) == 1 and _is_non_scalable_number_str(num_matches[0][2], num_matches[0][3]):
        return row_line, 0

    # Build ordered list of numeric column types excluding ID/CR/VAT/IBAN/Phone columns
    numeric_col_types: list[str] = [
        ct
        for hdr, ct in zip(headers, col_types)
        if ct in ("financial", "forbidden") and not _is_id_like_header(hdr, vault)
    ]
    if not numeric_col_types or "financial" not in numeric_col_types:
        return row_line, 0

    replacements: list[tuple[int, int, str]] = []
    # Exact 1-to-1 alignment
    if len(num_matches) == len(numeric_col_types):
        for (start, end, raw_num, pct), ctype in zip(num_matches, numeric_col_types):
            if ctype == "financial" and not _is_non_scalable_number_str(raw_num, pct):
                try:
                    val = float(raw_num.replace(",", ""))
                except ValueError:
                    continue
                replacements.append((start, end, f"[AMT:{_format_scaled_inner(val * k)}]"))
        return _apply_replacements(row_line, replacements), len(replacements)

    # Extra leading numeric tokens (e.g. row index '1', branch code '01', or year '2026'): align trailing slots
    if len(num_matches) > len(numeric_col_types):
        first_neutral = next((i for i, ct in enumerate(col_types) if ct == "neutral"), None)
        last_neutral = max((i for i, ct in enumerate(col_types) if ct == "neutral"), default=-1)
        is_rtl_label = first_neutral is not None and last_neutral == len(col_types) - 1 and col_types[0] != "neutral"
        aligned = num_matches[: len(numeric_col_types)] if is_rtl_label else num_matches[-len(numeric_col_types) :]
        for (start, end, raw_num, pct), ctype in zip(aligned, numeric_col_types):
            if ctype == "financial" and not _is_non_scalable_number_str(raw_num, pct):
                try:
                    val = float(raw_num.replace(",", ""))
                except ValueError:
                    continue
                replacements.append((start, end, f"[AMT:{_format_scaled_inner(val * k)}]"))
        return _apply_replacements(row_line, replacements), len(replacements)

    # Fewer numeric tokens than header slots: ONLY scale all safe numbers if ALL numeric slots are financial
    # (e.g. Payroll table where every numeric column is monetary with no Units/Year/Percent column)
    if all(ct == "financial" for ct in numeric_col_types):
        for start, end, raw_num, pct in num_matches:
            if _is_non_scalable_number_str(raw_num, pct):
                continue
            try:
                val = float(raw_num.replace(",", ""))
            except ValueError:
                continue
            replacements.append((start, end, f"[AMT:{_format_scaled_inner(val * k)}]"))
        return _apply_replacements(row_line, replacements), len(replacements)

    # Partial match where there IS a forbidden numeric column (e.g. Units/Year/Margin%):
    # Scale only trailing/matching cells if the trailing count looks like currency-less monetary rows
    # starting with a label — skip year/pct/10-15 digit IDs safely.
    safe_indices = [
        idx
        for idx, (_s, _e, rn, pct) in enumerate(num_matches)
        if not _is_non_scalable_number_str(rn, pct)
    ]
    if safe_indices:
        # If numeric_col_types starts with financial columns and ends with forbidden (like Units/%)
        fin_positions = [i for i, ct in enumerate(numeric_col_types) if ct == "financial"]
        if len(safe_indices) == len(fin_positions):
            for idx in safe_indices:
                start, end, raw_num, _pct = num_matches[idx]
                try:
                    val = float(raw_num.replace(",", ""))
                except ValueError:
                    continue
                replacements.append((start, end, f"[AMT:{_format_scaled_inner(val * k)}]"))
            return _apply_replacements(row_line, replacements), len(replacements)

    return row_line, 0


# Labeled financial line pattern (e.g. "إجمالي الإيرادات: 10,000,000" or "Total Payroll (SAR): 1,400,000")
_FIN_LABEL_WORDS = (
    r"(?:إجمالي\s+الإيرادات|اجمالي\s+الايرادات|الإيرادات|الايرادات|إجمالي\s+التكاليف|اجمالي\s+التكاليف|"
    r"التكاليف|تكلفة\s+البضاعة|تكلفه\s+البضاعه|تكلفة\s+المبيعات|المصروفات(?:\s+التشغيلية)?|"
    r"مصاريف(?:\s+تشغيلية)?|إجمالي\s+الرواتب|اجمالي\s+الرواتب|مسير\s+الرواتب|الرواتب|"
    r"صافي\s+الراتب|الراتب\s+الأساسي|بدل\s+السكن|بدل\s+النقل|مكافآت|المكافآت|"
    r"صافي\s+الربح|مجمل\s+الربح|إجمالي\s+الربح|قيمة\s+العقد|قيمة\s+الفاتورة|"
    r"قبل\s+الضريبة|بعد\s+الضريبة|مبلغ\s+الضريبة|الضريبة|الميزانية|المبلغ|الراتب|"
    r"Total\s+Revenue|Revenue|Total\s+Costs?|COGS|OpEx|Operating\s+Expenses?|"
    r"Total\s+Payroll|Payroll|Net\s+Salary|Gross\s+Salary|Basic\s+Salary|"
    r"Gross\s+Profit|Net\s+Profit|Net\s+Income|EBITDA|Total\s+Budget|Budget|"
    r"Contract\s+Value|Invoice\s+Total|Before\s+Tax|After\s+Tax|Tax\s+Amount|VAT\s+Amount|"
    r"Subtotal|Grand\s+Total|Total\s+Amount|Salary|Salaries)"
)
_LABELED_FIN_VALUE_RE = re.compile(
    rf"(?P<label>(?<![A-Za-z0-9_\u0600-\u06FF]){_FIN_LABEL_WORDS}(?:[ \t]*\([^)]{{1,12}}\))?[ \t]*[:：][ \t]*(?:(?:SAR|USD|EUR|GBP|AED|QAR|KWD|ر\.س|\$|€|£)[ \t]*)?)(?P<num>[-+]?\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)(?![ \t]*%|\d|[A-Za-z0-9_])",
    re.IGNORECASE,
)


def _scale_labeled_financial_lines(text: str, k: float) -> tuple[str, int]:
    cnt = 0

    def _rep(m: re.Match[str]) -> str:
        nonlocal cnt
        raw_num = m.group("num")
        compact = raw_num.replace(",", "").lstrip("+-")
        if compact.isdigit() and len(compact) in (10, 15):
            return m.group(0)
        if compact.isdigit() and len(compact) == 4 and 1990 <= int(compact) <= 2035:
            return m.group(0)
        try:
            val = float(raw_num.replace(",", ""))
        except ValueError:
            return m.group(0)
        if abs(val) < 100.0:
            return m.group(0)
        cnt += 1
        return f"{m.group('label')}[AMT:{_format_scaled_inner(val * k)}]"

    return _LABELED_FIN_VALUE_RE.sub(_rep, text), cnt


def scale_financial_payload(
    text: str,
    vault: RedactionVault,
    enabled: bool = True,
) -> tuple[str, int]:
    """Scale monetary Markdown/PDF/CSV/tab/whitespace table columns and inline currency figures using vault.k_factor."""
    if not enabled:
        return text, 0

    k = vault.k_factor if vault.k_factor is not None else generate_scaling_factor()
    total_scaled = 0

    # Step 1: Process structured blocks (Markdown tables, flexible PDF tables, CSV blocks)
    raw_lines = text.splitlines()
    processed_lines: list[str] = []
    i = 0
    n = len(raw_lines)
    while i < n:
        line = raw_lines[i]

        # 1A. Classic Markdown table detection (header + |---| separator)
        if (
            "|" in line
            and i + 2 < n
            and re.match(r"^\s*\|?[\s:\-|]+\|[\s:\-|]*$", raw_lines[i + 1])
        ):
            block = [line, raw_lines[i + 1]]
            j = i + 2
            while j < n and "|" in raw_lines[j] and raw_lines[j].strip():
                block.append(raw_lines[j])
                j += 1
            new_block, cnt = _scale_markdown_table(block, k, vault=vault)
            processed_lines.extend(new_block)
            total_scaled += cnt
            i = j
            continue

        # 1B. CSV block detection (strict: skip comma-formatted numbers like 4,000,000)
        if (
            "," in line
            and not line.strip().startswith("#")
            and not re.search(r"\d,\d{3}", line)
            and "|" not in line
        ):
            comma_cnt = line.count(",")
            j = i + 1
            while (
                j < n
                and raw_lines[j].strip()
                and raw_lines[j].count(",") == comma_cnt
            ):
                j += 1
            if j - i >= 2:
                block = raw_lines[i:j]
                new_block, cnt = _scale_csv_block(block, k, vault=vault)
                if cnt > 0:
                    processed_lines.extend(new_block)
                    total_scaled += cnt
                    i = j
                    continue

        # 1C. Flexible PDF/pipe/tab/space table detection (supports 2-line headers, blank lines, [Page N], mismatched delimiters)
        hdr_info = _is_table_header_line(line, vault=vault)
        if hdr_info is not None:
            headers, col_types, _mode = hdr_info
            header_lines = [line]
            j = i + 1

            # Check for wrapped 2-line continuation header
            if j < n and raw_lines[j].strip() and _HEADER_CONT_UNIT_RE.match(raw_lines[j]):
                header_lines.append(raw_lines[j])
                j += 1

            row_outputs: list[str] = []
            table_scaled = 0
            blanks_in_row = 0
            non_matching_in_row = 0
            scan_j = j

            while scan_j < n:
                cur = raw_lines[scan_j]
                cur_s = cur.strip()
                if cur_s.startswith("</ATTACHED_DOCUMENT") or cur_s.startswith("#"):
                    break
                if not cur_s:
                    blanks_in_row += 1
                    if blanks_in_row > 2 and table_scaled > 0:
                        break
                    row_outputs.append(cur)
                    scan_j += 1
                    continue
                blanks_in_row = 0
                if _is_separator_line(cur) or _is_page_marker(cur):
                    row_outputs.append(cur)
                    scan_j += 1
                    continue
                # Stop before a new table header
                if row_outputs and _is_table_header_line(cur, vault=vault) is not None:
                    break

                scaled_row, row_cnt = _scale_flexible_row(cur, headers, col_types, k, vault=vault)
                if row_cnt > 0:
                    table_scaled += row_cnt
                    non_matching_in_row = 0
                    row_outputs.append(scaled_row)
                    scan_j += 1
                else:
                    # Keep unscaled data rows (e.g. repeated header/units-only row), stop after 2 non-matching prose lines
                    if re.search(r"\d", cur_s) and len(cur_s) < 220 and not cur_s.endswith((".", "؟", "!")):
                        row_outputs.append(cur)
                        non_matching_in_row = 0
                        scan_j += 1
                    else:
                        non_matching_in_row += 1
                        if non_matching_in_row >= 2 or (table_scaled == 0 and non_matching_in_row >= 1):
                            break
                        row_outputs.append(cur)
                        scan_j += 1

            if table_scaled > 0:
                # Trim trailing blank lines so original spacing outside the table is preserved
                while row_outputs and not row_outputs[-1].strip():
                    row_outputs.pop()
                    scan_j -= 1
                processed_lines.extend(header_lines)
                processed_lines.extend(row_outputs)
                total_scaled += table_scaled
                i = scan_j
                continue

        processed_lines.append(line)
        i += 1

    out = "\n".join(processed_lines)

    # Step 2: Scale inline currency-linked figures and labeled financial lines outside tags
    def _scale_inline(seg: str) -> str:
        nonlocal total_scaled

        def _rep_prefix(m: re.Match[str]) -> str:
            nonlocal total_scaled
            num_str = m.group("num").replace(",", "")
            try:
                val = float(num_str)
            except ValueError:
                return m.group(0)
            total_scaled += 1
            return f"{m.group('prefix')}[AMT:{_format_scaled_inner(val * k)}]"

        def _rep_suffix(m: re.Match[str]) -> str:
            nonlocal total_scaled
            num_str = m.group("num").replace(",", "")
            try:
                val = float(num_str)
            except ValueError:
                return m.group(0)
            total_scaled += 1
            return f"[AMT:{_format_scaled_inner(val * k)}]{m.group('suffix')}"

        seg = _CURRENCY_PREFIX_RE.sub(_rep_prefix, seg)
        seg = _CURRENCY_SUFFIX_RE.sub(_rep_suffix, seg)
        seg, lbl_cnt = _scale_labeled_financial_lines(seg, k)
        total_scaled += lbl_cnt
        return seg

    out = _replace_outside_tags(out, _scale_inline)

    if total_scaled > 0:
        vault.k_factor = k
        vault.scaling_applied = True
        vault.scaled_count += total_scaled

    return out, total_scaled


def build_masked_cloud_system_prompt(scaling_applied: bool) -> str:
    base = (
        "You are an enterprise AI analyst operating behind the SIYAJ Privacy Proxy.\n"
        "ATTACHED DOCUMENT RULES (MANDATORY):\n"
        "- Any uploaded file has ALREADY been extracted into text and is provided directly inside "
        "<ATTACHED_DOCUMENT filename=\"...\">...</ATTACHED_DOCUMENT> tags in the user message.\n"
        "- NEVER say you cannot open, read, or access uploaded files.\n"
        "- Use ONLY the exact numbers, rows, costs (COGS, Operating Expense/OpEx, Payroll), revenues, "
        "and units found inside <ATTACHED_DOCUMENT>. NEVER invent or assume placeholder numbers.\n"
        "STRICT TOKEN RULES:\n"
        "1. Preserve every redacted entity placeholder such as [ORG_1], [ID_1], [IBAN_1], [VAT_1], [CR_1], "
        "[PHONE_1], [EMAIL_1], [PERSON_1], [TERM_1] EXACTLY verbatim whenever referencing those entities. "
        "Never modify, translate, split, or guess the underlying values.\n"
    )
    if scaling_applied:
        base += (
            "2. Monetary figures in this prompt have been linearly scaled and wrapped in [AMT:number] tags.\n"
            "3. Perform ALL mathematical calculations (totals, differences, averages, margins, sums, projections) "
            "directly on the exact numbers inside [AMT:...].\n"
            "4. NEVER abbreviate monetary outputs (NEVER write 1.2M, 500K, or round away precision). "
            "Wrap EVERY monetary figure you output in [AMT:exact_number] (e.g. [AMT:123456.78]).\n"
            "5. NEVER wrap percentages (e.g. 24.5%), years (e.g. 2025), ratios, or unit counts in [AMT:...].\n"
            "6. ONLY wrap a number in [AMT:...] if it came from or was calculated from [AMT:...] inputs. "
            "NEVER wrap any plain unscaled number (such as a unit count, year, percentage, or unscaled reference number) in [AMT:...].\n"
        )
    base += "Respond clearly in clean, natural Arabic or English matching the user's language."
    return base
