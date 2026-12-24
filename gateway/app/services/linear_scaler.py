from __future__ import annotations

import csv
import io
import re
import secrets

from gateway.app.services.pii_engine import RedactionVault

_EXISTING_TAG_RE = re.compile(r"\[(?:ID|IBAN|VAT|CR|PHONE|EMAIL|ORG|TERM|PERSON)_\d+\]|\[AMT:[^\]]+\]")

_FORBIDDEN_HEADER_KEYWORDS = (
    "qty", "quantity", "units", "unit", "count", "headcount", "employees",
    "year", "date", "month", "day", "quarter", "period",
    "percent", "pct", "rate", "ratio", "margin%", "%",
    "id", "code", "no", "number", "sku", "index", "rank",
    "عدد", "كمية", "الكمية", "وحدات", "سنة", "السنة", "عام", "العام",
    "تاريخ", "شهر", "نسبة", "معدل", "رقم", "هوية", "كود",
)

_FINANCIAL_HEADER_KEYWORDS = (
    "revenue", "sales", "cost", "expense", "profit", "ebitda", "ebit",
    "salary", "salaries", "wage", "payroll", "compensation", "bonus",
    "budget", "amount", "total", "price", "value", "balance",
    "asset", "liability", "equity", "cash", "capex", "opex",
    "income", "net", "gross", "spend", "spending", "invoice", "payment",
    "contract", "fee", "tax", "sar", "usd", "eur", "gbp", "aed",
    "إيراد", "ايراد", "إيرادات", "ايرادات", "مبيعات", "تكلفة", "تكاليف",
    "مصروف", "مصروفات", "ربح", "أرباح", "ارباح", "صافي",
    "راتب", "رواتب", "أجر", "ميزانية", "مبلغ", "إجمالي", "اجمالي",
    "قيمة", "سعر", "رصيد", "أصول", "اصول", "التزامات", "تدفق",
    "دخل", "عقد", "عقود", "فاتورة", "دفعة", "ريال", "ضريبة",
)

_PURE_NUMBER_RE = re.compile(
    r"^\s*(?:(?:SAR|USD|EUR|GBP|AED|ر\.س|\$|€|£)\s*)?([-+]?\d{1,3}(?:,\d{3})*(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)(?:\s*(?:SAR|USD|EUR|GBP|AED|ر\.س|ريال))?\s*$",
    re.IGNORECASE,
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


def _classify_column(header: str) -> str:
    h = header.strip().lower()
    if not h:
        return "neutral"
    for kw in _FORBIDDEN_HEADER_KEYWORDS:
        if kw in h:
            return "forbidden"
    for kw in _FINANCIAL_HEADER_KEYWORDS:
        if kw in h:
            return "financial"
    return "neutral"


def _is_year_like(val: float, raw_cell: str) -> bool:
    cleaned = raw_cell.strip()
    if cleaned.isdigit() and len(cleaned) == 4:
        yr = int(cleaned)
        if 1990 <= yr <= 2035:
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
    try:
        val = float(num_str)
    except ValueError:
        return cell, False
    scaled = val * k
    return f"[AMT:{_format_scaled_inner(scaled)}]", True


def _scale_csv_block(lines: list[str], k: float) -> tuple[list[str], int]:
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
    col_types = [_classify_column(h) for h in headers]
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


def _scale_markdown_table(lines: list[str], k: float) -> tuple[list[str], int]:
    """Scale monetary columns in a Markdown pipe table."""
    if len(lines) < 3:
        return lines, 0
    headers = [c.strip() for c in lines[0].strip().strip("|").split("|")]
    col_types = [_classify_column(h) for h in headers]
    if "financial" not in col_types:
        return lines, 0

    scaled_count = 0
    out_lines = [lines[0], lines[1]]
    for line in lines[2:]:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        new_cells = list(cells)
        for idx, cell in enumerate(cells):
            if idx < len(col_types) and col_types[idx] == "financial":
                new_cell, did_scale = _scale_cell_value(cell, k)
                if did_scale:
                    new_cells[idx] = new_cell
                    scaled_count += 1
        out_lines.append("| " + " | ".join(new_cells) + " |")
    return out_lines, scaled_count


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


def _scale_delimited_table(lines: list[str], k: float, sep: str = "|") -> tuple[list[str], int]:
    """Scale monetary columns in pipe- or tab-separated tables without requiring a Markdown |---| separator."""
    if len(lines) < 2:
        return lines, 0

    def _split(ln: str) -> list[str]:
        if sep == "|":
            return [c.strip() for c in ln.strip().strip("|").split("|")]
        return [c.strip() for c in ln.split(sep)]

    headers = _split(lines[0])
    if len(headers) < 2:
        return lines, 0
    col_types = [_classify_column(h) for h in headers]
    if "financial" not in col_types:
        return lines, 0

    scaled_count = 0
    out_lines = [lines[0]]
    for line in lines[1:]:
        if sep == "|" and re.match(r"^\s*\|?[\s:\-|]+\|[\s:\-|]*$", line):
            out_lines.append(line)
            continue
        cells = _split(line)
        new_cells = list(cells)
        row_changed = False
        for idx, cell in enumerate(cells):
            if idx < len(col_types) and col_types[idx] == "financial":
                new_cell, did_scale = _scale_cell_value(cell, k)
                if did_scale:
                    new_cells[idx] = new_cell
                    scaled_count += 1
                    row_changed = True
        if row_changed:
            if sep == "|":
                has_start = line.lstrip().startswith("|")
                has_end = line.rstrip().endswith("|")
                rebuilt = " | ".join(new_cells)
                if has_start:
                    rebuilt = "| " + rebuilt
                if has_end:
                    rebuilt = rebuilt + " |"
                out_lines.append(rebuilt)
            else:
                out_lines.append(sep.join(new_cells))
        else:
            out_lines.append(line)
    return out_lines, scaled_count


# Labeled financial line pattern (e.g. "إجمالي الإيرادات: 10,000,000" or "Total Payroll: 1,400,000")
_FIN_LABEL_WORDS = (
    r"(?:إجمالي\s+الإيرادات|اجمالي\s+الايرادات|الإيرادات|الايرادات|إجمالي\s+التكاليف|اجمالي\s+التكاليف|"
    r"التكاليف|تكلفة\s+البضاعة|تكلفه\s+البضاعه|تكلفة\s+المبيعات|المصروفات(?:\s+التشغيلية)?|"
    r"مصاريف(?:\s+تشغيلية)?|إجمالي\s+الرواتب|اجمالي\s+الرواتب|مسير\s+الرواتب|الرواتب|صافي\s+الربح|"
    r"مجمل\s+الربح|إجمالي\s+الربح|قيمة\s+العقد|قيمة\s+الفاتورة|الضريبة|الميزانية|المبلغ|الراتب|"
    r"Total\s+Revenue|Revenue|Total\s+Costs?|COGS|OpEx|Operating\s+Expenses?|Total\s+Payroll|Payroll|"
    r"Gross\s+Profit|Net\s+Profit|Net\s+Income|EBITDA|Total\s+Budget|Budget|Contract\s+Value|"
    r"Invoice\s+Total|Subtotal|Grand\s+Total|Total\s+Amount|Salary|Salaries)"
)
_LABELED_FIN_VALUE_RE = re.compile(
    rf"(?P<label>(?<![A-Za-z0-9_\u0600-\u06FF]){_FIN_LABEL_WORDS}[ \t]*[:：][ \t]*(?:(?:SAR|USD|EUR|GBP|AED|ر\.س|\$|€|£)[ \t]*)?)(?P<num>[-+]?\d{{1,3}}(?:,\d{{3}})+(?:\.\d+)?|[-+]?\d+(?:\.\d+)?)(?![ \t]*%|\d|[A-Za-z0-9_])",
    re.IGNORECASE,
)


def _scale_labeled_financial_lines(text: str, k: float) -> tuple[str, int]:
    cnt = 0

    def _rep(m: re.Match[str]) -> str:
        nonlocal cnt
        raw_num = m.group("num")
        compact = raw_num.replace(",", "").lstrip("+-")
        # Skip pure 10-digit/15-digit identifiers (ID/CR/VAT) and years 1990-2035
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
    """Scale monetary CSV/Markdown table columns and inline currency figures using vault.k_factor."""
    if not enabled:
        return text, 0

    k = vault.k_factor if vault.k_factor is not None else generate_scaling_factor()
    total_scaled = 0

    # Step 1: Process structured blocks (Markdown tables and CSV blocks)
    raw_lines = text.splitlines()
    processed_lines: list[str] = []
    i = 0
    n = len(raw_lines)
    while i < n:
        line = raw_lines[i]
        # Markdown table detection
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
            new_block, cnt = _scale_markdown_table(block, k)
            processed_lines.extend(new_block)
            total_scaled += cnt
            i = j
            continue

        # Pipe-separated table without Markdown separator row (common from PDF layout extraction)
        if "|" in line and i + 1 < n and "|" in raw_lines[i + 1]:
            header_cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if len(header_cells) >= 2 and "financial" in [_classify_column(h) for h in header_cells]:
                block = [line]
                j = i + 1
                while j < n and raw_lines[j].strip() and "|" in raw_lines[j]:
                    block.append(raw_lines[j])
                    j += 1
                new_block, cnt = _scale_delimited_table(block, k, sep="|")
                if cnt > 0:
                    processed_lines.extend(new_block)
                    total_scaled += cnt
                    i = j
                    continue

        # Tab-separated table detection
        if "\t" in line and i + 1 < n and "\t" in raw_lines[i + 1]:
            header_cells = [c.strip() for c in line.split("\t")]
            if len(header_cells) >= 2 and "financial" in [_classify_column(h) for h in header_cells]:
                block = [line]
                j = i + 1
                while j < n and raw_lines[j].strip() and "\t" in raw_lines[j]:
                    block.append(raw_lines[j])
                    j += 1
                new_block, cnt = _scale_delimited_table(block, k, sep="\t")
                if cnt > 0:
                    processed_lines.extend(new_block)
                    total_scaled += cnt
                    i = j
                    continue

        # CSV block detection (2+ consecutive lines with same comma count >= 1)
        if "," in line and not line.strip().startswith("#"):
            comma_cnt = line.count(",")
            j = i + 1
            while j < n and raw_lines[j].strip() and raw_lines[j].count(",") == comma_cnt:
                j += 1
            if j - i >= 2:
                block = raw_lines[i:j]
                new_block, cnt = _scale_csv_block(block, k)
                processed_lines.extend(new_block)
                total_scaled += cnt
                i = j
                continue

        processed_lines.append(line)
        i += 1

    out = "\n".join(processed_lines)

    # Step 2: Scale inline currency-linked figures outside tags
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
        "[PHONE_1], [EMAIL_1], [TERM_1] EXACTLY verbatim whenever referencing those entities. Never modify, "
        "translate, split, or guess the underlying values.\n"
    )
    if scaling_applied:
        base += (
            "2. Monetary figures in this prompt have been linearly scaled and wrapped in [AMT:number] tags.\n"
            "3. Perform ALL mathematical calculations (totals, differences, averages, margins, sums, projections) "
            "directly on the exact numbers inside [AMT:...].\n"
            "4. NEVER abbreviate monetary outputs (NEVER write 1.2M, 500K, or round away precision). "
            "Wrap EVERY monetary figure you output in [AMT:exact_number] (e.g. [AMT:123456.78]).\n"
            "5. NEVER wrap percentages (e.g. 24.5%), years (e.g. 2025), ratios, or unit counts in [AMT:...].\n"
        )
    base += "Respond clearly in clean, natural Arabic or English matching the user's language."
    return base
