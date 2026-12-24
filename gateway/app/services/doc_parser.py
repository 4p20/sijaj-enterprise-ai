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
    """Normalize PDF Unicode/Arabic Presentation Forms and clean multi-column spacing."""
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
            stripped = re.sub(r"[ \t]{3,}", " | ", stripped)
            stripped = re.sub(r"[ \t]{2}", " ", stripped)
        else:
            stripped = re.sub(r"[ \t]{2,}", " ", stripped)
        cleaned_lines.append(stripped)

    joined = "\n".join(cleaned_lines)
    joined = re.sub(r"\n{3,}", "\n\n", joined)
    return normalize_arabic_digits(joined.strip())


def _extract_pdf_with_meta(path: Path) -> tuple[str, float | None, str, list[str]]:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    pages: list[str] = []
    ocr_confs: list[float] = []
    ocr_engine = ""
    ocr_warnings: list[str] = []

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
        # Scanned PDF detection: fewer than 40 chars triggers local OCR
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
        buf = io.StringIO()
        writer = csv.writer(buf)
        for row in table.rows:
            writer.writerow([_clean_extracted_text(cell.text.replace("\n", " ")) for cell in row.cells])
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
