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

_AR_CHAR = r"\u0621-\u064A\u0671-\u06D3"
_AR_WORD_RE = re.compile(rf"^[{_AR_CHAR}\u064B-\u065F\u0670]+$")
_HAS_PRES_FORM_RE = re.compile(r"[\uFB50-\uFDFF\uFE70-\uFEFF]")
_IBAN_PROTECT_RE = re.compile(r"\bSA\d{2}(?:\s?[A-Z0-9]{4}){4}\s?[A-Z0-9]{4}\b|\bSA\d{2}[A-Z0-9]{20}\b", re.IGNORECASE)
_HAS_ARABIC_RE = re.compile(rf"[{_AR_CHAR}]")

# Reversed Lam-Alef ligatures (for visual-order LTR PDF Arabic strings BEFORE NFKC)
_REVERSED_LIGATURE_MAP = str.maketrans({
    "\uFEFB": "ال",  # ﻻ isolated
    "\uFEFC": "ال",  # ﻼ final
    "\uFEF7": "أل",  # ﻷ isolated
    "\uFEF8": "أل",  # ﻸ final
    "\uFEF9": "إل",  # ﻹ isolated
    "\uFEFA": "إل",  # ﻺ final
    "\uFEF5": "آل",  # ﻵ isolated
    "\uFEF6": "آل",  # ﻶ final
})

# Extended Arabic/Persian/Urdu glyph normalization AFTER NFKC (fixes U+FBFE -> ی, U+FBAD -> ھ!)
_EXT_AR_GLYPH_MAP = str.maketrans({
    "\u06CC": "ي",  # Farsi Yeh ی -> ي
    "\u06D0": "ي",  # E
    "\u06D2": "ي",  # Yeh Barree
    "\u0649": "ى",  # Keep alef maqsura
    "\u06BE": "ه",  # Heh Doachashmee ھ -> ه
    "\u06C1": "ه",  # Heh Goal ہ -> ه
    "\u06D5": "ه",  # Ae ە -> ه
    "\u06A9": "ك",  # Keheh ک -> ك
    "\u06C3": "ة",  # Teh Marbuta Goal ۃ -> ة
    "\u0671": "ا",  # Alef Wasla ٱ -> ا
})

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
    "ملاسلا", "قراط", "ىسرملا", "سرملا", "رحبلا", "جيلخلا", "لامشلا", "بونجلا", "ةيقرشلا", "ةيبرغلا",
    "ةضيب", "ةبيط", "راسملا", "تامدخلل", "تامدخلا", "ةيتسجوللا", "ةيلاملا",
    "ةبيارضلا", "تايلمعلا", "ةعانصلل", "ةراجتلل", "ةراجتلا", "ىطسولا", "ةميقلا",
    "رفسلا", "قرشلا", "برغلا", "بونج", "لامش", "ةكرشل", "يلاملا", "يدوعسلا",
    "ةيبرعلا", "ةكلمملا", "ضايرلا", "مامدلا", "ةدج", "عوبني", "عبني", "ىربكلا",
    "بئاضرلا", "بتاورلا", "تاداريإلا", "تاداريا", "تادحولا", "نابيلآا", "ةلاه", "ةلاحلا",
}

_RTL_LABEL_HEADERS = (
    "branch", "اسم الفرع", "الفرع", "فرع", "المشروع", "الجهة", "اسم الجهة", "الشركة",
    "entity", "company", "name", "الاسم", "الاسم الكامل", "اسم الموظف", "الموظف", "employee",
    "project", "item", "البند", "الوصف", "description", "القسم", "department",
    "فاتورة", "رقم الفاتورة", "invoice", "المدينة", "region", "city",
)

_RTL_NUMERIC_TAIL_HEADERS = (
    "units", "qty", "quantity", "عدد الوحدات", "الوحدات", "الكمية", "كمية",
    "الضريبة", "vat", "tax", "الإجمالي", "الاجمالي", "total", "المجموع",
    "صافي", "net", "margin", "هامش", "المبلغ", "amount", "الراتب", "الرواتب",
    "salary", "المكافأة", "المكافأه", "الحالة", "status",
)

_TOKEN_POSTFIX_MAP = {
    "المرس": "المرسى",
    "شركه": "شركة",
    "مؤسسه": "مؤسسة",
    "مجموعه": "مجموعة",
    "عوبني": "ينبوع",
    "ينبوع": "ينبع",
    "دما": "الدمام",
    "الإيرادات": "الإيرادات",
    "نابيلآا": "الآيبان",
    "بالآيبان": "الآيبان",
    "نمحرلادبع": "عبدالرحمن",
}


def _normalize_arabic_glyphs(text: str, *, for_visual_reverse: bool = False) -> str:
    """Normalize Presentation Forms & extended Farsi/Urdu glyphs cleanly."""
    if not text:
        return ""
    s = text
    if for_visual_reverse:
        s = s.translate(_REVERSED_LIGATURE_MAP)
    s = unicodedata.normalize("NFKC", s)
    s = s.translate(_EXT_AR_GLYPH_MAP)
    return s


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
    # Detached reversed 'ال' -> 'لا' at end of word
    if clean.endswith("لا") and len(clean) > 3 and clean not in _LOGICAL_LA_ALLOWLIST:
        return True
    # Detached reversed 'لل' at end of word (e.g. تامدخلل -> للخدمات, نيربلل -> للبريد)
    if clean.endswith(("لل", "لإل", "لأل", "لآل")) and len(clean) >= 4:
        return True
    # Reversed hamza-alef initial letters (أحمد -> دمحأ, إبراهيم -> ميهاربإ, الأحمر -> رمحأل)
    if clean.endswith(("أ", "إ", "آ")) and len(clean) >= 4 and clean not in ("يقرأ", "يبدأ", "ينشأ", "مرفأ", "ملجأ", "خطأ", "نبأ"):
        return True
    # Reversed feminine plural ending 'ات' -> 'تا' at start
    if clean.startswith(("تامد", "تاسس", "تايلم", "تاعوم", "تاراس", "تاعيب", "تايراد", "تافير", "تاير", "تادار", "تادح")):
        return True
    return False


def _has_visual_arabic_markers(text: str) -> bool:
    if not text:
        return False
    has_pf = bool(_HAS_PRES_FORM_RE.search(text))
    if has_pf:
        return True
    norm = _normalize_arabic_glyphs(text, for_visual_reverse=False)
    if not _HAS_ARABIC_RE.search(norm):
        return False
    for tok in re.findall(rf"[{_AR_CHAR}\u064B-\u065F\u0670]+", norm):
        if _is_reversed_arabic_token(tok):
            return True
    return False


def _reverse_arabic_token(tok: str) -> str:
    rev = tok[::-1]
    # Handle glued reversed 'عبدالرحمن' -> 'نمحرلادبع' (already works cleanly via [::-1]!)
    return _TOKEN_POSTFIX_MAP.get(rev, rev)


def _should_reverse_arabic_span(ar_tokens: list[str]) -> bool:
    if not ar_tokens:
        return False
    hits = sum(1 for t in ar_tokens if _is_reversed_arabic_token(t))
    if hits >= 1:
        for t in ar_tokens:
            clean = _strip_diacritics(t)
            if (
                clean in _KNOWN_REVERSED_TOKENS
                or (clean.startswith(("ة", "ى")) and len(clean) >= 2)
                or (clean.endswith(("لل", "لإل", "لأل", "لآل")) and len(clean) >= 4)
            ):
                return True
        if hits >= 1 and len(ar_tokens) >= 2 and hits / len(ar_tokens) >= 0.34:
            return True
        if hits >= 1 and len(ar_tokens) == 1:
            return True
    return False


def fix_visual_arabic(text: str, *, force_visual_rtl: bool = False) -> str:
    """Restore Presentation Forms (incl. Lam-Alef ligatures & Farsi ی/ھ) and logical RTL Arabic order.

    Safe on already-logical Arabic: only flips spans exhibiting Presentation Forms,
    deterministic visual-order markers, or when `force_visual_rtl=True` is propagated.
    Never reverses Latin words, numbers, emails, CRs, or 24-character Saudi IBANs.
    """
    if not text:
        return ""
    has_pf = bool(_HAS_PRES_FORM_RE.search(text))
    norm = _normalize_arabic_glyphs(text, for_visual_reverse=(has_pf or force_visual_rtl))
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
        line_force = force_visual_rtl or has_pf
        if "|" in line:
            parts = line.split("|")
            fixed_parts = [_fix_visual_arabic_segment(p, force_visual_rtl=line_force) for p in parts]
            out_lines.append("|".join(fixed_parts))
        else:
            out_lines.append(_fix_visual_arabic_segment(line, force_visual_rtl=line_force))

    result = "\n".join(out_lines)
    for key, val in iban_placeholders.items():
        result = result.replace(key, val)
    return result


def _fix_visual_arabic_segment(segment: str, *, force_visual_rtl: bool = False) -> str:
    if not _HAS_ARABIC_RE.search(segment):
        return segment

    tokens = re.findall(rf"\s+|[{_AR_CHAR}\u064B-\u065F\u0670]+|[^\s{_AR_CHAR}\u064B-\u065F\u0670]+", segment)
    ar_word_indices: list[int] = [idx for idx, tok in enumerate(tokens) if _AR_WORD_RE.match(tok)]
    if not ar_word_indices:
        return segment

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

    new_tokens = list(tokens)
    for span in spans:
        words = [tokens[i] for i in span]
        already_logical = (
            not force_visual_rtl
            and len(words) >= 1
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

    if _is_rtl_label_header(last_h) and not _is_rtl_label_header(first_h):
        return True
    if _is_rtl_numeric_tail_header(first_h) and _is_rtl_label_header(last_h):
        return True

    data_rows = rows[1:]
    if not data_rows:
        return False
    first_num_count = sum(1 for r in data_rows if len(r) == len(headers) and _cell_looks_numeric(r[0]))
    last_text_count = sum(
        1
        for r in data_rows
        if len(r) == len(headers) and (_HAS_ARABIC_RE.search(r[-1]) or re.match(r"^INV-\d+", r[-1], re.IGNORECASE)) and not _cell_looks_numeric(r[-1])
    )
    if first_num_count >= max(1, len(data_rows) // 2) and last_text_count >= max(1, len(data_rows) // 2):
        return True
    return False


def _is_wrapped_identifier_lines(lines: list[str]) -> bool:
    """Return True when a multi-line PDF cell wraps a single identifier (IBAN, CR, Branch_Code, email)."""
    if len(lines) < 2:
        return False
    if any(_HAS_ARABIC_RE.search(ln) or _HAS_PRES_FORM_RE.search(ln) for ln in lines):
        return False
    # If any line has whitespace inside, it's prose (not a wrapped token)
    if any(" " in ln for ln in lines):
        return False
    joined = "".join(lines)
    # Full IBAN, 10-15 digit CR/VAT, email, or snake_case branch identifier
    if re.match(r"^SA\d{2}[A-Z0-9]{18,22}$", joined, re.IGNORECASE):
        return True
    if re.match(r"^\d{8,16}$", joined):
        return True
    if "@" in joined and "." in joined:
        return True
    if "_" in joined and re.match(r"^[A-Za-z0-9_\-]+$", joined):
        return True
    return False


def _clean_pdf_cell(raw_cell: str | None, *, force_visual_rtl: bool = False) -> str:
    if raw_cell is None:
        return ""
    raw_lines = [ln.strip() for ln in str(raw_cell).replace("\r\n", "\n").replace("\r", "\n").split("\n") if ln.strip()]
    if not raw_lines:
        return ""

    # 1. Rejoin wrapped single identifiers WITHOUT inserting spaces
    if _is_wrapped_identifier_lines(raw_lines):
        joined_id = normalize_arabic_digits("".join(raw_lines))
        return joined_id.replace("|", "/")

    # 2. For multi-line Arabic/mixed cells, fix EACH visual line independently so line 1 precedes line 2
    fixed_lines: list[str] = []
    for ln in raw_lines:
        ln_has_pf = bool(_HAS_PRES_FORM_RE.search(ln))
        # Apply raw Presentation Form ligature conversion BEFORE NFKC!
        fixed_ln = fix_visual_arabic(ln, force_visual_rtl=(force_visual_rtl or ln_has_pf))
        fixed_ln = normalize_arabic_digits(fixed_ln)
        fixed_ln = re.sub(r"[ \t]{2,}", " ", fixed_ln).strip()
        if fixed_ln:
            fixed_lines.append(fixed_ln)

    combined = " ".join(fixed_lines)
    # Reverse wrapped short ASCII currency/number pairs cleanly? No, preserve logical line order.
    combined = _IBAN_PROTECT_RE.sub(lambda m: re.sub(r"\s+", "", m.group(0)).upper(), combined)
    # Collapse accidental space inside "101059283 1" or "SA4420000 001234567 890123"
    combined = re.sub(r"\b(SA\d{2}[A-Z0-9\s]{18,28})\b", lambda m: re.sub(r"\s+", "", m.group(1)).upper() if len(re.sub(r"\s+", "", m.group(1))) == 24 else m.group(1), combined)
    return combined.replace("|", "/").strip()


def _table_to_markdown(raw_table: list[list[str | None]]) -> str:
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

    width = max(len(r) for r in cleaned_rows)
    if width < 2:
        return ""
    padded = [r + [""] * (width - len(r)) for r in cleaned_rows]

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
    """Normalize PDF Unicode/Arabic Presentation Forms (preserving ligatures), fix visual reversal, and protect IBANs."""
    if not raw_text:
        return ""
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", raw_text)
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
        stripped = fix_visual_arabic(stripped, force_visual_rtl=bool(_HAS_PRES_FORM_RE.search(stripped)))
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


_XLSX_HEADER_TOKEN_RE = re.compile(
    r"(?:رمز\s*الصنف|كود\s*الصنف|رقم\s*الصنف|وصف\s*الصنف|اسم\s*الصنف|الوصف|الصنف|البند|البيان|"
    r"الكمية|كمية|عدد|الوحدات|سعر\s*الوحدة|السعر|الخصم|الشحن|"
    r"الإجمالي|الاجمالي|المجموع|ضريبة|الضريبة|مدة\s*التوريد|متوسط\s*التوريد|مدة\s*التسليم|"
    r"المورد|اسم\s*المورد|شروط\s*الدفع|غرامة|الضمان|السجل\s*التجاري|الرقم\s*الضريبي|الآيبان|الايبان|البريد|"
    r"\bsku\b|item\s*code|\bitem\b|description|\bdesc\b|\bqty\b|quantity|unit\s*price|\bprice\b|"
    r"discount|shipping|subtotal|sub[\s\-]?total|\btotal\b|\bvat\b|\btax\b|amount|"
    r"lead\s*time|supplier|vendor|payment\s*terms|penalty|warranty|\biban\b|email)",
    re.IGNORECASE,
)
_XLSX_META_VALUE_RE = re.compile(
    r"(?:^\d{4}-\d{2}-\d{2}(?:\s+\d{2}:\d{2}(?::\d{2})?)?$|^SA\d{2}[A-Z0-9]{20}$|@|"
    r"^(?:PO|INV|RFQ|QT|SO|GRN|CN|DN)[\-/]\d|^\d{10}$|^\d{15}$|^(?:SAR|USD|EUR|AED|GBP|QAR|KWD)$)",
    re.IGNORECASE,
)


def _find_xlsx_table_header_idx(rows: list[list[str]]) -> int:
    """Return 0-based index of the true tabular header row, skipping title/metadata rows."""
    best_idx = -1
    best_score: tuple[int, float, int] = (-1000, -1.0, 0)
    for idx, row in enumerate(rows[:25]):
        non_empty = [(c, v.strip()) for c, v in enumerate(row) if v and v.strip()]
        if len(non_empty) < 2:
            continue
        header_hits = 0
        data_hits = 0
        for _c, sv in non_empty:
            if _XLSX_META_VALUE_RE.search(sv) or _cell_looks_numeric(sv):
                data_hits += 1
            elif _XLSX_HEADER_TOKEN_RE.search(sv):
                header_hits += 1
        if header_hits >= 2:
            cols = [c for c, _ in non_empty]
            has_gap = any(cols[i + 1] - cols[i] > 1 for i in range(len(cols) - 1))
            gap_pen = 2 if (has_gap and data_hits >= 1) else 0
            cand = (header_hits - 2 * data_hits - gap_pen, header_hits / len(non_empty), header_hits)
            if cand > best_score:
                best_score = cand
                best_idx = idx
    return best_idx if (best_idx >= 0 and best_score[0] >= 1) else -1


def _extract_xlsx(path: Path) -> str:
    from openpyxl import load_workbook

    wb = load_workbook(str(path), read_only=True, data_only=True)
    sheets_text: list[str] = []
    try:
        for sheet_name in wb.sheetnames:
            ws = wb[sheet_name]
            rows: list[list[str]] = []
            for row in ws.iter_rows(values_only=True):
                if any(v is not None and str(v).strip() != "" for v in row):
                    rows.append(["" if v is None else str(v).strip() for v in row])
            if not rows:
                continue
            hdr_idx = _find_xlsx_table_header_idx(rows)
            if hdr_idx > 0:
                meta_lines: list[str] = []
                for mr in rows[:hdr_idx]:
                    ne = [(c, v) for c, v in enumerate(mr) if v]
                    if len(ne) == 1:
                        meta_lines.append(ne[0][1])
                    else:
                        j = 0
                        while j < len(ne):
                            c_k, v_k = ne[j]
                            if j + 1 < len(ne) and ne[j + 1][0] == c_k + 1:
                                meta_lines.append(f"{v_k.rstrip(':：').strip()}: {ne[j + 1][1]}")
                                j += 2
                            else:
                                meta_lines.append(v_k)
                                j += 1
                table_rows = rows[hdr_idx:]
                width = max(len(r) for r in table_rows)
                padded = [r + [""] * (width - len(r)) for r in table_rows]
                md_lines = [
                    "| " + " | ".join(padded[0]) + " |",
                    "| " + " | ".join(["---"] * width) + " |",
                ]
                for r in padded[1:]:
                    md_lines.append("| " + " | ".join(r) + " |")
                parts = [f"# Sheet: {sheet_name}"]
                if meta_lines:
                    parts.append("\n".join(meta_lines))
                parts.append("\n".join(md_lines))
                sheets_text.append("\n\n".join(parts))
            else:
                buf = io.StringIO()
                writer = csv.writer(buf)
                for r in rows:
                    writer.writerow(r)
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
