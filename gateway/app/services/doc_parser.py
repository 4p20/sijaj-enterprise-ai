from __future__ import annotations

import csv
import io
import re
import time
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, UploadFile, status

from gateway.app import config
from gateway.app.services.privacy_router import estimate_tokens

ALLOWED_EXTENSIONS = {".txt", ".md", ".csv", ".pdf", ".docx", ".xlsx"}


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
    # NFKC converts Arabic Presentation Forms (FB50-FDFF / FE70-FEFF) to clean standard Arabic
    text = unicodedata.normalize("NFKC", raw_text)
    # Remove null bytes and non-printable control chars except \n and \t
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    cleaned_lines: list[str] = []
    for line in text.split("\n"):
        stripped = line.strip()
        if not stripped:
            cleaned_lines.append("")
            continue
        if preserve_columns:
            # Preserve horizontal multi-column alignment from PDF layout mode cleanly
            stripped = re.sub(r"[ \t]{3,}", " | ", stripped)
            stripped = re.sub(r"[ \t]{2}", " ", stripped)
        else:
            stripped = re.sub(r"[ \t]{2,}", " ", stripped)
        cleaned_lines.append(stripped)

    joined = "\n".join(cleaned_lines)
    joined = re.sub(r"\n{3,}", "\n\n", joined)
    return joined.strip()


def _extract_pdf(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    pages: list[str] = []
    for idx, page in enumerate(reader.pages, start=1):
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
        if cleaned:
            pages.append(f"[Page {idx}]\n{cleaned}")
    return "\n\n".join(pages)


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


def extract_text_from_file(path: Path, ext: str) -> str:
    ext = ext.lower()
    if ext in (".txt", ".md", ".csv"):
        return _clean_extracted_text(path.read_text(encoding="utf-8", errors="replace"))
    if ext == ".pdf":
        return _extract_pdf(path)
    if ext == ".docx":
        return _extract_docx(path)
    if ext == ".xlsx":
        return _extract_xlsx(path)
    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Unsupported file type: {ext}")


def format_attached_documents(attachments: list[EphemeralAttachment]) -> str:
    """Wrap extracted document content in explicit XML tags so LLMs always read the attached text."""
    blocks: list[str] = []
    for att in attachments:
        safe_name = att.filename.replace('"', "'")
        body = att.extracted_text.strip() or "[No extractable text found in document]"
        blocks.append(
            f'<ATTACHED_DOCUMENT filename="{safe_name}" chars="{att.extracted_chars}" tokens="{att.estimated_tokens}">\n'
            f"{body}\n"
            f"</ATTACHED_DOCUMENT>"
        )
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
        extracted = extract_text_from_file(tmp_path, ext)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Could not parse file '{filename}': {exc}",
        ) from exc
    finally:
        # Immediate deletion of raw uploaded file from disk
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
