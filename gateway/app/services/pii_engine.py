from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


class LeakDetectedError(RuntimeError):
    """Raised when post-masking scan detects any raw vaulted secret still present."""

    def __init__(self, leaked_categories: list[str]) -> None:
        self.leaked_categories = leaked_categories
        super().__init__(f"Fail-closed leak gate triggered for categories: {', '.join(leaked_categories)}")


@dataclass
class RedactionVault:
    """Ephemeral in-memory vault scoped strictly to a single request."""

    token_to_raw: dict[str, str] = field(default_factory=dict)
    raw_to_token: dict[str, str] = field(default_factory=dict)
    counts: dict[str, int] = field(default_factory=dict)
    category_counters: dict[str, int] = field(default_factory=dict)
    token_categories: dict[str, str] = field(default_factory=dict)
    k_factor: float | None = None
    scaling_applied: bool = False
    scaled_count: int = 0

    def register(self, category: str, raw_value: str) -> str:
        norm_key = f"{category}::{_normalize_dedup(category, raw_value)}"
        existing = self.raw_to_token.get(norm_key)
        if existing:
            self.counts[category] = self.counts.get(category, 0) + 1
            return existing
        idx = self.category_counters.get(category, 0) + 1
        self.category_counters[category] = idx
        token = f"[{category}_{idx}]"
        self.token_to_raw[token] = raw_value
        self.raw_to_token[norm_key] = token
        self.token_categories[token] = category
        self.counts[category] = self.counts.get(category, 0) + 1
        return token

    def total_redactions(self) -> int:
        return sum(self.counts.values()) + self.scaled_count

    def summary_counts(self) -> dict[str, int]:
        out = dict(self.counts)
        if self.scaled_count > 0:
            out["AMT_SCALED"] = self.scaled_count
        return out

    def wipe(self) -> None:
        self.token_to_raw.clear()
        self.raw_to_token.clear()
        self.counts.clear()
        self.category_counters.clear()
        self.token_categories.clear()
        self.k_factor = None
        self.scaling_applied = False
        self.scaled_count = 0


def normalize_arabic(text: str) -> str:
    text = re.sub(r"[\u064B-\u065F\u0670]", "", text)  # Strip diacritics
    text = text.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    text = text.replace("ة", "ه").replace("ى", "ي")
    return text


def _normalize_dedup(category: str, value: str) -> str:
    v = value.strip()
    if category in ("IBAN", "PHONE"):
        return re.sub(r"[\s-]+", "", v).upper()
    if category == "EMAIL":
        return v.lower()
    if category in ("TERM", "ORG"):
        return normalize_arabic(v).lower()
    return v


def _valid_saudi_id_checksum(id_str: str) -> bool:
    if len(id_str) != 10 or not id_str.isdigit() or id_str[0] not in ("1", "2"):
        return False
    total = 0
    for i, ch in enumerate(id_str):
        d = int(ch)
        if i % 2 == 0:
            doubled = d * 2
            total += doubled if doubled < 10 else (doubled // 10 + doubled % 10)
        else:
            total += d
    return total % 10 == 0


# Existing token placeholder detector to avoid nested masking
_EXISTING_TAG_RE = re.compile(r"\[(?:ID|IBAN|VAT|CR|PHONE|EMAIL|ORG|TERM|PERSON)_\d+\]|\[AMT:[^\]]+\]")

# 1. Saudi IBAN (SA + 22 chars, optional spaces/hyphens)
_IBAN_RE = re.compile(r"(?<![A-Za-z0-9])SA\d{2}(?:[\s-]?[A-Za-z0-9]){20}(?![A-Za-z0-9])", re.IGNORECASE)

# 2. Saudi VAT (15 digits starting & ending with 3)
_VAT_RE = re.compile(r"(?<!\d)3\d{13}3(?!\d)")

# 3. Saudi Phone (+966/00966/966/05x... and landlines +966 1x)
_PHONE_RE = re.compile(
    r"(?<!\d)(?:(?:\+|00)966[\s-]?5\d[\s-]?\d{3}[\s-]?\d{4}|966[\s-]?5\d[\s-]?\d{3}[\s-]?\d{4}|05\d[\s-]?\d{3}[\s-]?\d{4}|(?:\+|00)966[\s-]?1[1-7][\s-]?\d{3}[\s-]?\d{4})(?!\d)"
)

# 4. Saudi CR (Commercial Registration — context-labeled 10 digits, optional parenthetical alias & table/KV separators)
_CR_CONTEXT_RE = re.compile(
    r"((?:سجل\s*تجاري|السجل\s*التجاري|ب?رقم\s*(?:ال)?سجل(?:\s*التجاري)?|C\.?R\.?(?:\s*No\.?|\s*Number)?|CR\s*#?)(?:\s*\([^)]{1,16}\))?(?:\s*[:：\-|,\t]\s*|\s+))(\d{10})(?!\d)",
    re.IGNORECASE,
)
_COMMERCIAL_LINE_CTX_RE = re.compile(
    r"(?:مورد|شركة|مؤسسة|تجاري|فاتورة|أمر\s*شراء|supplier|vendor|invoice|company|commercial|\bcr\b)",
    re.IGNORECASE,
)
_PERSONAL_ID_LINE_CTX_RE = re.compile(
    r"(?:هوية|إقامة|اقامة|national\s*id|iqama|المسؤول)",
    re.IGNORECASE,
)
_SA_CR_PREFIX_RE = re.compile(r"(?<!\d)((?:1010|2050|4030)\d{6})(?!\d)")

# Person name label patterns (Arabic & English)
_PERSON_AR_LABEL_RE = re.compile(
    r"((?:المدير\s+المالي|المدير\s+التنفيذي|مدير\s+الفرع|المدير\s+العام|المسؤول(?:\s+المالي)?|المفوض|المحاسب|الموقع|اسم\s+المسؤول|الاسم)\s*[:：\-]\s*)([\u0600-\u06FF]+(?:\s+[\u0600-\u06FF]+){1,3})"
)
_PERSON_AR_HONORIFIC_RE = re.compile(
    r"((?:الأستاذ|الاستاذ|السيد|المهندس|الدكتور|أ\.|م\.|د\.)\s+)([\u0600-\u06FF]+(?:\s+[\u0600-\u06FF]+){1,3})"
)
_PERSON_EN_LABEL_RE = re.compile(
    r"((?:CFO|CEO|Managing\s+Director|Finance\s+Director|Branch\s+Manager|Manager|Contact\s+Person|Authorized\s+Signatory|Prepared\s+by|Responsible)\s*[:\-]\s*)([A-Z][a-z]+(?:\s+[A-Z][a-z]+){1,2})"
)
_PERSON_AR_STOP_WORDS = {
    "رقم", "الهوية", "الهويه", "الإقامة", "الاقامة", "الاقامه", "الجوال", "الهاتف",
    "البريد", "فرع", "شركة", "شركه", "مؤسسة", "مؤسسه", "الرياض", "جدة", "جده",
    "الدمام", "ينبع", "في", "على", "من", "الى", "إلى", "مع", "عن", "للتحقق",
}
_CR_TABLE_HEADER_RE = re.compile(r"(?:^|\b)(?:c\.?r\.?(?:\s*no\.?|\s*number)?)(?:\b|$)|سجل\s*تجاري|السجل\s*التجاري", re.IGNORECASE)
_TEN_DIGITS_RE = re.compile(r"(?<!\d)(\d{10})(?!\d)")


def _trim_ar_person(match_text: str) -> str:
    words = match_text.split()
    kept: list[str] = []
    for w in words:
        cleaned = re.sub(r"[،,.؛:؟!()\"']", "", w)
        if not cleaned or cleaned in _PERSON_AR_STOP_WORDS:
            break
        kept.append(w)
    if len(kept) < 2:
        return ""
    return " ".join(kept)


def _redact_cr_table_columns(text: str, vault: RedactionVault) -> str:
    """Detect 10-digit CRs inside pipe/tab/CSV table columns whose header denotes CR."""
    lines = text.splitlines()
    if len(lines) < 2:
        return text
    out: list[str] = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        sep = "|" if "|" in line else ("\t" if "\t" in line else ("," if line.count(",") >= 2 else ""))
        if sep:
            header_cells = [c.strip() for c in (line.strip().strip("|").split("|") if sep == "|" else line.split(sep))]
            cr_cols = [idx for idx, h in enumerate(header_cells) if h and _CR_TABLE_HEADER_RE.search(h)]
            if cr_cols and len(header_cells) >= 2:
                out.append(line)
                i += 1
                while i < n and lines[i].strip() and sep in lines[i]:
                    row_line = lines[i]
                    if sep == "|" and re.match(r"^[\s|:\-]+$", row_line.strip()):
                        out.append(row_line)
                        i += 1
                        continue
                    has_outer_pipe = sep == "|" and row_line.strip().startswith("|")
                    has_end_pipe = sep == "|" and row_line.strip().endswith("|")
                    cells = row_line.strip().strip("|").split("|") if sep == "|" else row_line.split(sep)
                    changed = False
                    for col_idx in cr_cols:
                        if col_idx < len(cells):
                            cell = cells[col_idx]
                            new_cell = _replace_outside_tags(
                                cell,
                                lambda seg: _TEN_DIGITS_RE.sub(lambda m: vault.register("CR", m.group(1)), seg),
                            )
                            if new_cell != cell:
                                cells[col_idx] = new_cell
                                changed = True
                    if changed:
                        if sep == "|":
                            rebuilt = "|".join(cells)
                            if has_outer_pipe:
                                rebuilt = "|" + rebuilt
                            if has_end_pipe:
                                rebuilt = rebuilt + "|"
                            out.append(rebuilt)
                        else:
                            out.append(sep.join(cells))
                    else:
                        out.append(row_line)
                    i += 1
                continue
        out.append(line)
        i += 1
    return "\n".join(out)

# 5. Saudi National ID / Iqama (10 digits starting with 1 or 2)
_SA_ID_RE = re.compile(r"(?<!\d)([12]\d{9})(?!\d)")

# 6. Email
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b")

# 7. Organizations (Arabic & English)
_AR_ORG_PREFIX = r"(?:شركة|مؤسسة|مجموعة|بنك|مصرف|هيئة|وزارة|جامعة|مستشفى|مكتب|دار)"
_AR_STOP_WORDS = {
    "في", "على", "عن", "من", "إلى", "الى", "مع", "بقيمة", "بمبلغ", "للعام",
    "برقم", "والتي", "التي", "الذي", "حيث", "بأن", "ان", "أن", "لديها",
    "حققت", "وقعت", "أبرمت", "ابرمت", "تأسست", "تاسست", "خلال", "ضد", "بين",
    "السجل", "سجل", "الآيبان", "الايبان", "الايبان:", "الرقم", "رقم", "الضريبي",
    "المدير", "المفوض", "العنوان", "البريد", "الجوال", "الهاتف", "فرع",
}
_AR_ORG_RE = re.compile(
    rf"(?<![\u0600-\u06FF])({_AR_ORG_PREFIX}(?:[ \t]+[\u0600-\u06FF0-9&\-]+){{1,4}})"
)

_EN_ORG_RE = re.compile(
    r"\b([A-Z][A-Za-z0-9&.\-]*(?:\s+[A-Z][A-Za-z0-9&.\-]*){0,4}\s+(?:LLC|L\.L\.C\.|Ltd\.?|Limited|Inc\.?|Corp\.?|Corporation|Holdings?|Group|Bank|Co\.?|Company|Capital|Est\.?|Ventures|Partners|Technologies|Solutions|Systems))\b"
)


def _trim_ar_org(match_text: str) -> str:
    words = match_text.split()
    kept = [words[0]]
    for w in words[1:]:
        cleaned = re.sub(r"[،,.؛:؟!()\"']", "", w)
        if not cleaned or cleaned in _AR_STOP_WORDS:
            break
        kept.append(w)
    if len(kept) < 2:
        return ""
    return " ".join(kept)


def _replace_outside_tags(text: str, replacer) -> str:
    """Apply a text transformer only to segments outside existing [TAG_n] placeholders."""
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


def _build_arabic_normalized_regex(keyword: str) -> re.Pattern[str]:
    norm = normalize_arabic(keyword.strip())
    pieces: list[str] = []
    for ch in norm:
        if ch == "ا":
            pieces.append("[اأإآ][\u064B-\u065F\u0670]*")
        elif ch == "ه":
            pieces.append("[هة][\u064B-\u065F\u0670]*")
        elif ch == "ي":
            pieces.append("[يى][\u064B-\u065F\u0670]*")
        elif "\u0600" <= ch <= "\u06FF":
            pieces.append(re.escape(ch) + "[\u064B-\u065F\u0670]*")
        elif ch.isspace():
            pieces.append(r"\s+")
        else:
            pieces.append(re.escape(ch))
    pattern = "".join(pieces)
    if any("a" <= c.lower() <= "z" for c in norm):
        return re.compile(rf"(?<![A-Za-z0-9_]){pattern}(?![A-Za-z0-9_])", re.IGNORECASE)
    return re.compile(pattern)


def redact_pii(
    text: str,
    policies: dict[str, Any],
    vault: RedactionVault | None = None,
) -> tuple[str, RedactionVault]:
    """Scan and replace Saudi PII, corporate entities, and custom keywords with reversible tokens."""
    if vault is None:
        vault = RedactionVault()

    rules = policies.get("pii_rules", {})
    strict_sa_id = bool(policies.get("strict_sa_id_checksum", False))
    custom_keywords: list[str] = [k for k in policies.get("custom_keywords", []) if isinstance(k, str) and k.strip()]

    out = text

    if rules.get("iban", True):
        def _sub_iban(seg: str) -> str:
            def _r(m: re.Match[str]) -> str:
                raw = m.group(0)
                compact = re.sub(r"[\s-]+", "", raw)
                if len(compact) == 24 and compact[:2].upper() == "SA" and compact[2:4].isdigit():
                    return vault.register("IBAN", raw)
                return raw
            return _IBAN_RE.sub(_r, seg)
        out = _replace_outside_tags(out, _sub_iban)

    if rules.get("vat", True):
        def _sub_vat(seg: str) -> str:
            return _VAT_RE.sub(lambda m: vault.register("VAT", m.group(0)), seg)
        out = _replace_outside_tags(out, _sub_vat)

    if rules.get("phone", True):
        def _sub_phone(seg: str) -> str:
            return _PHONE_RE.sub(lambda m: vault.register("PHONE", m.group(0)), seg)
        out = _replace_outside_tags(out, _sub_phone)

    if rules.get("cr", True):
        def _sub_cr(seg: str) -> str:
            def _r(m: re.Match[str]) -> str:
                return f"{m.group(1)}{vault.register('CR', m.group(2))}"
            return _CR_CONTEXT_RE.sub(_r, seg)
        out = _replace_outside_tags(out, _sub_cr)
        out = _redact_cr_table_columns(out, vault)

        # Commercial-context fallback: classify 1010/2050/4030 10-digit numbers as CR (not NATIONAL_ID)
        cr_lines: list[str] = []
        for ln in out.splitlines():
            if _COMMERCIAL_LINE_CTX_RE.search(ln) and not _PERSONAL_ID_LINE_CTX_RE.search(ln):
                ln = _replace_outside_tags(
                    ln,
                    lambda seg: _SA_CR_PREFIX_RE.sub(lambda m: vault.register("CR", m.group(1)), seg),
                )
            cr_lines.append(ln)
        out = "\n".join(cr_lines)

    if rules.get("sa_id", True):
        def _sub_id(seg: str) -> str:
            def _r(m: re.Match[str]) -> str:
                val = m.group(1)
                if strict_sa_id and not _valid_saudi_id_checksum(val):
                    return val
                return vault.register("ID", val)
            return _SA_ID_RE.sub(_r, seg)
        out = _replace_outside_tags(out, _sub_id)

    if rules.get("email", True):
        def _sub_email(seg: str) -> str:
            return _EMAIL_RE.sub(lambda m: vault.register("EMAIL", m.group(0)), seg)
        out = _replace_outside_tags(out, _sub_email)

    if rules.get("org", True):
        def _sub_ar_org(seg: str) -> str:
            def _r(m: re.Match[str]) -> str:
                full = m.group(1)
                trimmed = _trim_ar_org(full)
                if not trimmed:
                    return full
                suffix = full[len(trimmed):]
                return vault.register("ORG", trimmed) + suffix
            return _AR_ORG_RE.sub(_r, seg)

        def _sub_en_org(seg: str) -> str:
            return _EN_ORG_RE.sub(lambda m: vault.register("ORG", m.group(1)), seg)

        out = _replace_outside_tags(out, _sub_ar_org)
        out = _replace_outside_tags(out, _sub_en_org)

    if rules.get("person", True):
        def _sub_ar_person_label(seg: str) -> str:
            def _r(m: re.Match[str]) -> str:
                prefix, full = m.group(1), m.group(2)
                trimmed = _trim_ar_person(full)
                if not trimmed:
                    return m.group(0)
                suffix = full[len(trimmed):]
                return f"{prefix}{vault.register('PERSON', trimmed)}{suffix}"
            return _PERSON_AR_LABEL_RE.sub(_r, seg)

        def _sub_ar_person_hon(seg: str) -> str:
            def _r(m: re.Match[str]) -> str:
                prefix, full = m.group(1), m.group(2)
                trimmed = _trim_ar_person(full)
                if not trimmed:
                    return m.group(0)
                suffix = full[len(trimmed):]
                return f"{prefix}{vault.register('PERSON', trimmed)}{suffix}"
            return _PERSON_AR_HONORIFIC_RE.sub(_r, seg)

        def _sub_en_person_label(seg: str) -> str:
            def _r(m: re.Match[str]) -> str:
                return f"{m.group(1)}{vault.register('PERSON', m.group(2).strip())}"
            return _PERSON_EN_LABEL_RE.sub(_r, seg)

        out = _replace_outside_tags(out, _sub_ar_person_label)
        out = _replace_outside_tags(out, _sub_ar_person_hon)
        out = _replace_outside_tags(out, _sub_en_person_label)

    if rules.get("custom_terms", True) and custom_keywords:
        # Sort longest first so multi-word phrases mask cleanly before single words
        sorted_kw = sorted(set(k.strip() for k in custom_keywords if k.strip()), key=len, reverse=True)
        for kw in sorted_kw:
            kw_re = _build_arabic_normalized_regex(kw)
            def _sub_kw(seg: str, pat: re.Pattern[str] = kw_re) -> str:
                return pat.sub(lambda m: vault.register("TERM", m.group(0)), seg)
            out = _replace_outside_tags(out, _sub_kw)

    out = sweep_vault_literals(out, vault)
    return out, vault


def sweep_vault_literals(text: str, vault: RedactionVault) -> str:
    """Replace any remaining unmasked occurrences of vaulted literals (longest first) outside [TAG] spans."""
    if not text or not vault.token_to_raw:
        return text
    items = [
        (token, raw, vault.token_categories.get(token, "SECRET"))
        for token, raw in vault.token_to_raw.items()
        if raw and len(raw.strip()) >= 3
    ]
    # Longest raw literals first so full company names replace cleanly before shorter substrings
    items.sort(key=lambda t: len(t[1]), reverse=True)
    out = text
    for token, raw, cat in items:
        if cat in ("TERM", "ORG", "PERSON"):
            pat = _build_arabic_normalized_regex(raw)
            out = _replace_outside_tags(out, lambda seg, p=pat, tk=token: p.sub(tk, seg))
        elif cat == "EMAIL":
            pat = re.compile(re.escape(raw), re.IGNORECASE)
            out = _replace_outside_tags(out, lambda seg, p=pat, tk=token: p.sub(tk, seg))
        else:
            out = _replace_outside_tags(out, lambda seg, r=raw, tk=token: seg.replace(r, tk))
    return out


def assert_no_raw_leaks(masked_text: str, vault: RedactionVault) -> None:
    """Fail-closed post-masking leak scan. Raises LeakDetectedError if any raw secret remains."""
    leaked_cats: list[str] = []
    lower_masked = masked_text.lower()
    norm_masked = normalize_arabic(masked_text).lower()

    for token, raw in vault.token_to_raw.items():
        if not raw or len(raw.strip()) < 2:
            continue
        cat = vault.token_categories.get(token, "SECRET")
        found = False
        if cat in ("IBAN", "PHONE"):
            compact_raw = re.sub(r"[\s-]+", "", raw).lower()
            compact_masked = re.sub(r"[\s-]+", "", masked_text).lower()
            if compact_raw and compact_raw in compact_masked:
                found = True
        elif cat in ("EMAIL",):
            if raw.lower() in lower_masked:
                found = True
        elif cat in ("TERM", "ORG", "PERSON"):
            norm_raw = normalize_arabic(raw).lower()
            if norm_raw and norm_raw in norm_masked:
                found = True
        else:
            if raw in masked_text:
                found = True
        if found and cat not in leaked_cats:
            leaked_cats.append(cat)

    if leaked_cats:
        raise LeakDetectedError(leaked_cats)
