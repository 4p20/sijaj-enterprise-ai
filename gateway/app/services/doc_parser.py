from __future__ import annotations

import csv
import io
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from fastapi import HTTPException, UploadFile, status

from gateway.app import config
from gateway.app.services.ocr_engine import (
    normalize_arabic_digits,
    render_pdf_page_to_temp_image,
    run_ocr_on_image,
)
from gateway.app.services.privacy_router import estimate_tokens

IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
ALLOWED_EXTENSIONS = {".txt", ".md", ".csv", ".pdf", ".docx", ".xlsx"} | IMAGE_EXTENSIONS

_AR_CHAR = r"\u0621-\u064A"
_AR_WORD_RE = re.compile(rf"^[{_AR_CHAR}\u064B-\u065F\u0670]+$")
_IBAN_PROTECT_RE = re.compile(r"\bSA\d{2}(?:\s?[A-Z0-9]{4}){4}\s?[A-Z0-9]{4}\b|\bSA\d{2}[A-Z0-9]{20}\b", re.IGNORECASE)
_HAS_ARABIC_RE = re.compile(rf"[{_AR_CHAR}]")

# Legitimate logical Arabic words ending in 'لا' that must NOT trigger visual-reversal detection
_LOGICAL_LA_ALLOWLIST = {
    "أهلا", "اهلا", "مثلا", "فعلا", "كاملا", "شاملا", "بدلا", "أولا", "اولا",
    "معدلا", "إجمالا", "اجمالا", "تفصيلا", "مثالا", "مسجلا", "مقبولا", "مفعلا",
    "مستقبلا", "طويلا", "قليلا", "جزئيا", "حالا", "قال", "نال", "زال", "مال",
    "فلا", "ولا", "إلا", "الا", "بلا", "لئلا", "كيلا", "هلا", "ألا", "كلا",
    "سلا", "علا", "خلا", "تلا", "جلا", "ملا", "حلا", "ضلا", "طلا", "ظلا",
}

_KNOWN_REVERSED_TOKENS = {
    "ةكرش", "ةسسؤم", "ةعومجم", "ةئيه", "ةرازو", "ةرادإ", "ةرادا",
    "دلاخ", "روصنم", "دمحم", "ديعس", "دباع", "راصنأ", "ناصن",
    "لصيف", "دعس", "يبرح", "يبرحلا", "دمحأ", "دمحا", "دومحم", "فيرش", "فيرشلا",
    "ةراس", "دهف", "يرسود", "يرسودلا", "ناملس", "قراط", "رصان", "رمع", "يلع",
    "ةرون", "ةمطاف", "هللادبع", "نمحرلادبع", "زيرعلادبع", "ديبع", "يميتعلا", "يبيتعلا",
    "يماغلا", "يدماغلا", "ينارهزلا", "يطيبرلا", "يرمشلا", "يناحقلا", "يناطحقلا", "يرمعلا",
    "ىسرملا", "سرملا", "رحبلا", "جيلخلا", "لامشلا", "بونجلا", "ةيقرشلا", "ةيبرغلا",
    "ةضيب", "ةبيط", "راسملا", "تامدخلل", "تامدخلا", "ةيتسجوللا", "ةيلاملا",
    "ةبيارضلا", "تايلمعلا", "ةعانصلل", "ةراجتلل", "ةراجتلا", "ىطسولا", "ةميقلا",
    "رفسلا", "قرشلا", "برغلا", "بونج", "لامش", "ةكرشل", "يلاملا", "يدوعسلا",
    "ةيبرعلا", "ةكلمملا", "ضايرلا", "مامدلا", "ةدج", "عوبني", "عبني", "ىربكلا",
}

_RTL_LABEL_HEADERS = (
    "branch", "اسم الفرع", "الفرع", "فرع", "الجهة", "اسم الجهة", "الشركة",
    "entity", "company", "name", "الاسم", "اسم الموظف", "الموظف", "employee",
    "المشروع", "project", "item", "البند", "الوصف", "description", "القسم", "department",
    "فاتورة", "رقم الفاتورة", "invoice", "المدينة", "region", "city",
)

_RTL_NUMERIC_TAIL_HEADERS = (
    "units", "qty", "quantity", "عدد الوحدات", "الوحدات", "الكمية", "كمية",
    "الضريبة", "vat", "tax", "الإجمالي", "الاجمالي", "total", "المجموع",
    "صافي", "net", "margin", "هامش", "المبلغ", "amount", "الراتب", "salary",
)

# Common visual-order artifact where a token was flipped wrongly around 'لل' / 'ى'
_TOKEN_POSTFIX_MAP = {
    "المرس": "المرسى",
    "شركه": "شركة",
    "مؤسسه": "مؤسسة",
    "مجموعه": "مجموعة",
    "عوبني": "ينبوع",
    "ينبوع": "ينبع",
    "دما": "الدمام",
}


def _strip_diacritics(s: str) -> str:
    return re.sub(r"[\u064B-\u065F\u0670\u0640]", "", s)


def _is_reversed_arabic_token(tok: str) -> bool:
    clean = _strip_diacritics(tok)
    if not clean or not _HAS_ARABIC_RE.search(clean):
        return False
    if clean in _KNOWN_REVERSED_TOKENS:
        return True
    # Ta marbuta NEVER starts a logical Arabic word
    if clean.startswith("ة") and len(clean) >= 2:
        return True
    # Alef maqsura NEVER starts a logical Arabic word
    if clean.startswith("ى") and len(clean) >= 2:
        return True
    # Detached reversed 'ال' -> 'لا' at end of word (length > 3 and not logical allowlist)
    if clean.endswith("لا") and len(clean) > 3 and clean not in _LOGICAL_LA_ALLOWLIST:
        # Exclude words like 'مثلا' handled above; also avoid words ending in 'ألا'/'إلا' forms
        return True
    # Detached reversed 'لل' at end of word (e.g., تامدخلل -> للخدمات, ةراجتلل -> للتجارة)
    if clean.endswith("لل") and len(clean) >= 4:
        return True
    # Reversed hamza-alef initial letters (أحمد -> دمحأ, إبراهيم -> ميهاربإ, أميرة -> ةريمأ)
    if clean.endswith(("أ", "إ", "آ")) and len(clean) >= 4 and clean not in ("يقرأ", "يبدأ", "ينشأ", "مرفأ", "ملجأ", "خطأ", "نبأ"):
        return True
    # Reversed feminine plural ending 'ات' -> 'تا' at start (rarely starts logical business nouns like تامدخ, تايلمع, تاسسؤم)
    if clean.startswith(("تامد", "تاسس", "تايلم", "تاعوم", "تاراس", "تاعيب", "تايراد", "تافير", "تاير")):
        return True
    return False


def _has_visual_arabic_markers(text: str) -> bool:
    if not text or not _HAS_ARABIC_RE.search(text):
        return False
    norm = unicodedata.normalize("NFKC", text)
    for tok in re.findall(rf"[{_AR_CHAR}\u064B-\u065F\u0670]+", norm):
        if _is_reversed_arabic_token(tok):
            return True
    return False


def _reverse_arabic_token(tok: str) -> str:
    # Keep surrounding punctuation attached on the flipped visual side
    rev = tok[::-1]
    return _TOKEN_POSTFIX_MAP.get(rev, rev)


def _should_reverse_arabic_span(ar_tokens: list[str]) -> bool:
    if not ar_tokens:
        return False
    hits = sum(1 for t in ar_tokens if _is_reversed_arabic_token(t))
    if hits >= 1:
        # Single strong marker (leading ة / ى, fused لل, known reversed stem, or reversed ال)
        for t in ar_tokens:
            clean = _strip_diacritics(t)
            if (
                clean in _KNOWN_REVERSED_TOKENS
                or (clean.startswith(("ة", "ى")) and len(clean) >= 2)
                or (clean.endswith("لل") and len(clean) >= 4)
            ):
                return True
        if hits >= 1 and len(ar_tokens) >= 2 and hits / len(ar_tokens) >= 0.34:
            return True
        if hits >= 1 and len(ar_tokens) == 1:
            return True
    return False


def fix_visual_arabic(text: str, *, force_visual_rtl: bool = False) -> str:
    """Restore NFKC Arabic Presentation Forms and logical order for visual-order reversed PDF Arabic.

    Safe on already-logical Arabic: only flips contiguous Arabic runs exhibiting deterministic
    visual-order markers (leading ة/ى, trailing reversed ال/لل/أ/إ, or known reversed business/person stems),
    or when `force_visual_rtl=True` is propagated from a visual-LTR table/page.
    Never reverses Latin words, numbers, or 24-character Saudi IBANs.
    """
    if not text:
        return ""
    norm = unicodedata.normalize("NFKC", text)
    if not _HAS_ARABIC_RE.search(norm):
        return norm

    # Protect 24-char Saudi IBANs from any tokenization damage
    iban_placeholders: dict[str, str] = {}

    def _stash_iban(m: re.Match[str]) -> str:
        raw_iban = re.sub(r"\s+", "", m.group(0)).upper()
        key = f"__IBAN_{len(iban_placeholders)}__"
        iban_placeholders[key] = raw_iban
        return key

    norm = _IBAN_PROTECT_RE.sub(_stash_iban, norm)

    out_lines: list[str] = []
    for line in norm.split("\n"):
        if not _HAS_ARABIC_RE.search(line):
            out_lines.append(line)
            continue

        # Process pipe-delimited cells independently so table columns never mix
        if "|" in line:
            parts = line.split("|")
            fixed_parts = [_fix_visual_arabic_segment(p, force_visual_rtl=force_visual_rtl) for p in parts]
            out_lines.append("|".join(fixed_parts))
        else:
            out_lines.append(_fix_visual_arabic_segment(line, force_visual_rtl=force_visual_rtl))

    result = "\n".join(out_lines)
    for key, val in iban_placeholders.items():
        result = result.replace(key, val)
    return result


def _fix_visual_arabic_segment(segment: str, *, force_visual_rtl: bool = False) -> str:
    if not _HAS_ARABIC_RE.search(segment):
        return segment

    # Tokenize into whitespace, Arabic words, and non-Arabic tokens
    tokens = re.findall(rf"\s+|[{_AR_CHAR}\u064B-\u065F\u0670]+|[^\s{_AR_CHAR}\u064B-\u065F\u0670]+", segment)

    # Identify contiguous Arabic word spans (allowing single spaces between Arabic words)
    ar_word_indices: list[int] = []
    for idx, tok in enumerate(tokens):
        if _AR_WORD_RE.match(tok):
            ar_word_indices.append(idx)

    if not ar_word_indices:
        return segment

    # Group adjacent Arabic words separated only by whitespace
    spans: list[list[int]] = []
    cur: list[int] = [ar_word_indices[0]]
    for idx in ar_word_indices[1:]:
        between = tokens[cur[-1] + 1 : idx]
        if all(b.isspace() for b in between):
            cur.append(idx)
        else:
            spans.append(cur)
            cur = [idx]
    spans.append(cur)

    # Flip spans that contain visual-order reversal markers (or all spans when force_visual_rtl=True)
    new_tokens = list(tokens)
    for span in spans:
        words = [tokens[i] for i in span]
        # Avoid double-flipping a span that already looks strictly logical (starts with ال + ends with ة/ي)
        already_logical = (
            len(words) >= 1
            and not any(_is_reversed_arabic_token(w) for w in words)
            and any(_strip_diacritics(w).startswith("ال") and len(_strip_diacritics(w)) > 3 for w in words)
        )
        if _should_reverse_arabic_span(words) or (force_visual_rtl and not already_logical):
            reversed_words = [_reverse_arabic_token(w) for w in reversed(words)]
            for pos, new_w in zip(span, reversed_words):
                new_tokens[pos] = new_w

    return "".join(new_tokens)


def _cell_looks_numeric(cell: str) -> bool:
    c = cell.strip()
    if not c or c in ("-", "—", "N/A", "n/a"):
        return False
    cleaned = re.sub(r"[,\sSARUSDEURريالرس%$€()+\-.]", "", c, flags=re.IGNORECASE)
    return bool(cleaned == "" and re.search(r"\d", c))


def _is_rtl_label_header(header: str) -> bool:
    hl = header.lower().strip()
    return any(k in hl for k in _RTL_LABEL_HEADERS)


def _is_rtl_numeric_tail_header(header: str) -> bool:
    hl = header.lower().strip()
    return any(k in hl for k in _RTL_NUMERIC_TAIL_HEADERS)


def _should_reverse_table_columns(rows: list[list[str]]) -> bool:
    """Detect RTL tables extracted in visual LTR column order (label column on far right)."""
    if not rows or len(rows[0]) < 3:
        return False
    headers = [c.strip() for c in rows[0]]
    first_h = headers[0]
    last_h = headers[-1]

    # Direct header marker: label header is in the rightmost column while numeric/tail header is in col 0
    if _is_rtl_label_header(last_h) and not _is_rtl_label_header(first_h):
        return True
    if _is_rtl_numeric_tail_header(first_h) and _is_rtl_label_header(last_h):
        return True

    # Data heuristic fallback: majority of data rows have pure numeric in col 0 and Arabic/text label in last col
    data_rows = rows[1:]
    if not data_rows:
        return False
    first_num_count = sum(1 for r in data_rows if len(r) == len(headers) and _cell_looks_numeric(r[0]))
    last_text_count = sum(
        1
        for r in data_rows
        if len(r) == len(headers) and _HAS_ARABIC_RE.search(r[-1]) and not _cell_looks_numeric(r[-1])
    )
    if first_num_count >= max(1, len(data_rows) // 2) and last_text_count >= max(1, len(data_rows) // 2):
        return True
    return False


def _clean_pdf_cell(raw_cell: str | None, *, force_visual_rtl: bool = False) -> str:
    if raw_cell is None:
        return ""
    s = str(raw_cell).replace("\r\n", " ").replace("\r", " ").replace("\n", " ")
    s = re.sub(r"[ \t]{2,}", " ", s).strip()
    s = fix_visual_arabic(s, force_visual_rtl=force_visual_rtl)
    s = normalize_arabic_digits(s)
    # Collapse spaces inside broken IBANs if any
    s = _IBAN_PROTECT_RE.sub(lambda m: re.sub(r"\s+", "", m.group(0)).upper(), s)
    return s.replace("|", "/")


def _table_to_markdown(raw_table: list[list[str | None]]) -> str:
    # Detect if this table uses visual-order reversed Arabic (>=2 reversed marker cells)
    reversed_cell_hits = 0
    for row in raw_table:
        if not row:
            continue
        for c in row:
            if c and _has_visual_arabic_markers(str(c)):
                reversed_cell_hits += 1
    force_rtl = reversed_cell_hits >= 2

    cleaned_rows: list[list[str]] = []
    for row in raw_table:
        if not row:
            continue
        cells = [_clean_pdf_cell(c, force_visual_rtl=force_rtl) for c in row]
        if any(c for c in cells):
            cleaned_rows.append(cells)

    if len(cleaned_rows) < 2:
        return ""

    # Pad ragged rows to consistent width
    width = max(len(r) for r in cleaned_rows)
    if width < 2:
        return ""
    padded = [r + [""] * (width - len(r)) for r in cleaned_rows]

    # Flip RTL visual LTR column order so headers and cells align strictly left-to-right logically
    if _should_reverse_table_columns(padded):
        padded = [list(reversed(r)) for r in padded]

    header = padded[0]
    sep = ["---"] * width
    md_lines = [
        "| " + " | ".join(header) + " |",
        "| " + " | ".join(sep) + " |",
    ]
    for r in padded[1:]:
        md_lines.append("| " + " | ".join(r) + " |")
    return "\n".join(md_lines)


@dataclass
class EphemeralAttachment:
    id: str
    user_id: str
    filename: str
    size_bytes: int
    extracted_text: str
    extracted_chars: int
    estimated_tokens: int
    created_at: float
    ocr_confidence: float | None = None
    ocr_engine: str = ""
    ocr_warnings: list[str] = field(default_factory=list)


_ATTACHMENT_STORE: dict[str, EphemeralAttachment] = {}
_TTL_SECONDS = 1800  # 30 minutes


def _prune_expired() -> None:
    now = time.time()
    expired = [aid for aid, att in _ATTACHMENT_STORE.items() if now - att.created_at > _TTL_SECONDS]
    for aid in expired:
        _ATTACHMENT_STORE.pop(aid, None)


def _clean_extracted_text(raw_text: str, *, preserve_columns: bool = False) -> str:
    """Normalize PDF Unicode/Arabic Presentation Forms, fix visual reversal, and preserve IBANs."""
    if not raw_text:
        return ""
    text = unicodedata.normalize("NFKC", raw_text)
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    cleaned_lines: list[str] = []
    for line in text.split("\n"):
        stripped = line.strip()
        if not stripped:
            cleaned_lines.append("")
            continue
        if preserve_columns:
            stripped = re.sub(r"[ \t]{2,}", " | ", stripped)
        else:
            stripped = re.sub(r"[ \t]{2,}", " ", stripped)
        stripped = fix_visual_arabic(stripped)
        stripped = _IBAN_PROTECT_RE.sub(lambda m: re.sub(r"\s+", "", m.group(0)).upper(), stripped)
        cleaned_lines.append(stripped)

    joined = "\n".join(cleaned_lines)
    joined = re.sub(r"\n{3,}", "\n\n", joined)
    return normalize_arabic_digits(joined.strip())


def _extract_pdf_with_meta(path: Path) -> tuple[str, float | None, str, list[str]]:
    pages: list[str] = []
    ocr_confs: list[float] = []
    ocr_engine = ""
    ocr_warnings: list[str] = []

    # Track 1: Try pdfplumber FIRST for accurate multi-column & RTL table alignment
    pdfplumber_ok = False
    try:
        import pdfplumber

        with pdfplumber.open(str(path)) as pdf:
            for idx, page in enumerate(pdf.pages):
                page_parts: list[str] = []
                md_tables: list[str] = []
                table_bboxes: list[tuple[float, float, float, float]] = []

                try:
                    found_tables = page.find_tables() or []
                    for tbl in found_tables:
                        raw_rows = tbl.extract() or []
                        md = _table_to_markdown(raw_rows)
                        if md:
                            md_tables.append(md)
                            table_bboxes.append(tbl.bbox)
                except Exception:
                    try:
                        for raw_rows in (page.extract_tables() or []):
                            md = _table_to_markdown(raw_rows)
                            if md:
                                md_tables.append(md)
                    except Exception:
                        pass

                # Extract narrative text excluding table regions so numbers aren't duplicated/shifted
                narrative = ""
                try:
                    if table_bboxes:
                        def _outside_tables(obj: dict) -> bool:
                            if "x0" not in obj or "top" not in obj:
                                return True
                            cx = (float(obj["x0"]) + float(obj.get("x1", obj["x0"]))) / 2.0
                            cy = (float(obj["top"]) + float(obj.get("bottom", obj["top"]))) / 2.0
                            for x0, top, x1, bottom in table_bboxes:
                                if (x0 - 2) <= cx <= (x1 + 2) and (top - 2) <= cy <= (bottom + 2):
                                    return False
                            return True

                        filtered = page.filter(_outside_tables)
                        narrative = filtered.extract_text() or ""
                    else:
                        narrative = page.extract_text() or ""
                except Exception:
                    narrative = page.extract_text() or ""

                cleaned_narrative = _clean_extracted_text(narrative, preserve_columns=False)
                if cleaned_narrative:
                    page_parts.append(cleaned_narrative)
                for t_idx, md in enumerate(md_tables, start=1):
                    page_parts.append(f"[Extracted Table {t_idx}]\n{md}")

                combined_page = "\n\n".join(page_parts).strip()
                if len(combined_page) < 40:
                    tmp_img = render_pdf_page_to_temp_image(path, idx)
                    if tmp_img is not None:
                        try:
                            ocr_res = run_ocr_on_image(tmp_img)
                            if ocr_res["text"]:
                                combined_page = ocr_res["text"]
                                ocr_engine = ocr_res["engine_used"]
                                ocr_confs.append(float(ocr_res["avg_confidence"]))
                                ocr_warnings.extend(ocr_res["warnings"])
                        finally:
                            tmp_img.unlink(missing_ok=True)
                if combined_page:
                    pages.append(f"[Page {idx + 1}]\n{combined_page}")
        pdfplumber_ok = True
    except Exception:
        pdfplumber_ok = False

    if not pdfplumber_ok:
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        for idx, page in enumerate(reader.pages):
            txt = ""
            used_layout = False
            try:
                txt = page.extract_text(extraction_mode="layout", layout_mode_space_vertically=False) or ""
                used_layout = bool(txt.strip())
            except Exception:
                txt = ""
            if not txt.strip():
                txt = page.extract_text() or ""
                used_layout = False

            cleaned = _clean_extracted_text(txt, preserve_columns=used_layout)
            if len(cleaned) < 40:
                tmp_img = render_pdf_page_to_temp_image(path, idx)
                if tmp_img is not None:
                    try:
                        ocr_res = run_ocr_on_image(tmp_img)
                        if ocr_res["text"]:
                            cleaned = ocr_res["text"]
                            ocr_engine = ocr_res["engine_used"]
                            ocr_confs.append(float(ocr_res["avg_confidence"]))
                            ocr_warnings.extend(ocr_res["warnings"])
                    finally:
                        tmp_img.unlink(missing_ok=True)
            if cleaned:
                pages.append(f"[Page {idx + 1}]\n{cleaned}")

    avg_conf = round(sum(ocr_confs) / len(ocr_confs), 1) if ocr_confs else None
    return "\n\n".join(pages), avg_conf, ocr_engine, ocr_warnings


def _extract_docx(path: Path) -> str:
    from docx import Document

    doc = Document(str(path))
    parts: list[str] = []
    for para in doc.paragraphs:
        if para.text.strip():
            parts.append(_clean_extracted_text(para.text))
    for table in doc.tables:
        raw_rows = [[cell.text.replace("\n", " ") for cell in row.cells] for row in table.rows]
        md = _table_to_markdown(raw_rows)
        if md:
            parts.append(md)
        else:
            buf = io.StringIO()
            writer = csv.writer(buf)
            for row in raw_rows:
                writer.writerow([_clean_extracted_text(c) for c in row])
            parts.append(buf.getvalue().strip())
    return "\n\n".join(parts)


def _extract_xlsx(path: Path) -> str:
    from openpyxl import load_workbook

    wb = load_workbook(str(path), read_only=True, data_only=True)
    sheets_text: list[str] = []
    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            buf = io.StringIO()
            writer = csv.writer(buf)
            row_count = 0
            for row in ws.iter_rows(values_only=True):
                if any(v is not None and str(v).strip() != "" for v in row):
                    writer.writerow(["" if v is None else str(v) for v in row])
                    row_count += 1
            if row_count > 0:
                sheets_text.append(f"# Sheet: {sheet_name}\n{buf.getvalue().strip()}")
    finally:
        wb.close()
    return "\n\n".join(sheets_text)


def extract_text_and_meta(path: Path, ext: str) -> tuple[str, float | None, str, list[str]]:
    ext = ext.lower()
    if ext in (".txt", ".md", ".csv"):
        return _clean_extracted_text(path.read_text(encoding="utf-8", errors="replace")), None, "", []
    if ext == ".pdf":
        return _extract_pdf_with_meta(path)
    if ext == ".docx":
        return _extract_docx(path), None, "", []
    if ext == ".xlsx":
        return _extract_xlsx(path), None, "", []
    if ext in IMAGE_EXTENSIONS:
        ocr_res = run_ocr_on_image(path)
        body = ocr_res["text"]
        if ocr_res["markdown_tables"]:
            body = f"{body}\n\n[Extracted Tables]\n" + "\n\n".join(ocr_res["markdown_tables"])
        return body, float(ocr_res["avg_confidence"]), str(ocr_res["engine_used"]), list(ocr_res["warnings"])
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unsupported file type: {ext}")


def extract_text_from_file(path: Path, ext: str) -> str:
    txt, _, _, _ = extract_text_and_meta(path, ext)
    return txt


def format_attached_documents(attachments: list[EphemeralAttachment]) -> str:
    """Wrap extracted document content in explicit XML tags including OCR confidence if applicable."""
    blocks: list[str] = []
    for att in attachments:
        safe_name = att.filename.replace('"', "'")
        attrs = [
            f'filename="{safe_name}"',
            f'chars="{att.extracted_chars}"',
            f'tokens="{att.estimated_tokens}"',
        ]
        if att.ocr_confidence is not None:
            attrs.append(f'ocr_confidence="{att.ocr_confidence}"')
        if att.ocr_engine:
            attrs.append(f'ocr_engine="{att.ocr_engine}"')
        body = att.extracted_text.strip() or "[No extractable text found in document]"
        if att.ocr_confidence is not None and att.ocr_confidence < 75.0:
            body = f"[WARNING: LOW OCR CONFIDENCE ({att.ocr_confidence}%). Flag uncertain digits.]\n{body}"
        blocks.append(f"<ATTACHED_DOCUMENT {' '.join(attrs)}>\n{body}\n</ATTACHED_DOCUMENT>")
    return "\n\n".join(blocks)


async def parse_and_stage_upload(upload: UploadFile, user_id: str) -> EphemeralAttachment:
    _prune_expired()
    filename = Path(upload.filename or "document.txt").name
    ext = Path(filename).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported extension '{ext}'. Allowed: {', '.join(sorted(ALLOWED_EXTENSIONS))}",
        )

    raw = await upload.read()
    if len(raw) > config.MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="File exceeds the 25 MB maximum size.",
        )

    tmp_path = config.UPLOADS_TMP_DIR / f"{uuid.uuid4().hex}{ext}"
    try:
        tmp_path.write_bytes(raw)
        extracted, ocr_conf, ocr_eng, ocr_warns = extract_text_and_meta(tmp_path, ext)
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

    att_id = str(uuid.uuid4())
    att = EphemeralAttachment(
        id=att_id,
        user_id=user_id,
        filename=filename,
        size_bytes=len(raw),
        extracted_text=extracted,
        extracted_chars=len(extracted),
        estimated_tokens=estimate_tokens(extracted),
        created_at=time.time(),
        ocr_confidence=ocr_conf,
        ocr_engine=ocr_eng,
        ocr_warnings=ocr_warns,
    )
    _ATTACHMENT_STORE[att_id] = att
    return att


def get_user_attachments(attachment_ids: list[str], user_id: str, consume: bool = False) -> list[EphemeralAttachment]:
    _prune_expired()
    found: list[EphemeralAttachment] = []
    for aid in attachment_ids:
        att = _ATTACHMENT_STORE.get(aid)
        if att and att.user_id == user_id:
            found.append(att)
            if consume:
                _ATTACHMENT_STORE.pop(aid, None)
    return found
