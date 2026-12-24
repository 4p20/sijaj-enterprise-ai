from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unicodedata
import urllib.request
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

from gateway.app import config

_AR_DIGIT_TRANS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_HAS_AR_RE = re.compile(r"[\u0621-\u064A\u0671-\u06D3]")
_ASCII_TOKEN_RE = re.compile(
    r"(?:SA\d{2}[A-Z0-9]{20}\b"
    r"|[A-Za-z][A-Za-z0-9]*(?:[-_/][A-Za-z0-9]+)+"
    r"|(?:SAR|USD|EUR|AED|QAR|KWD|BHD|OMR|INV|PO|VAT|CR|IBAN)\b"
    r"|\d[\d,]*(?:\.\d+)?%?"
    r"|%\d[\d,]*(?:\.\d+)?)",
    re.IGNORECASE,
)

_AR_MODEL_DIR = config.DATA_DIR / "ocr_models" / "arabic_ppocrv5"
_AR_MODEL_URL_BASE = "https://huggingface.co/PaddlePaddle/arabic_PP-OCRv5_mobile_rec_onnx/resolve/main"

_RAPID_EN_INSTANCE: Any = None
_RAPID_EN_TRIED: bool = False
_RAPID_AR_INSTANCE: Any = None
_RAPID_AR_TRIED: bool = False


def normalize_arabic_digits(text: str) -> str:
    """Convert Arabic-Indic and Persian digits to ASCII digits for reliable invoice/table parsing."""
    if not text:
        return ""
    return unicodedata.normalize("NFKC", text).translate(_AR_DIGIT_TRANS)


def _extract_dict_from_yml(yml_path: Path, dict_path: Path) -> bool:
    try:
        yml_text = yml_path.read_text(encoding="utf-8")
        in_dict = False
        chars: list[str] = []
        for line in yml_text.splitlines():
            if "character_dict:" in line:
                in_dict = True
                continue
            if in_dict:
                if line.startswith("  - ") or line.startswith("- "):
                    val = line.split("- ", 1)[1]
                    if (val.startswith("'") and val.endswith("'")) or (val.startswith('"') and val.endswith('"')):
                        q = val[0]
                        val = val[1:-1]
                        if q == "'":
                            val = val.replace("''", "'")
                        else:
                            val = val.replace('\\"', '"').replace("\\\\", "\\")
                    chars.append(val)
                elif line.strip() and not line.startswith(" "):
                    break
        if len(chars) > 100:
            dict_path.write_text("\n".join(chars) + "\n", encoding="utf-8")
            return True
    except Exception:
        pass
    return False


def ensure_arabic_ppocr_model(auto_download: bool = False) -> tuple[Path | None, Path | None]:
    model_path = _AR_MODEL_DIR / "inference.onnx"
    dict_path = _AR_MODEL_DIR / "arabic_dict.txt"
    yml_path = _AR_MODEL_DIR / "inference.yml"

    if model_path.exists() and model_path.stat().st_size > 100_000:
        if not dict_path.exists() and yml_path.exists():
            _extract_dict_from_yml(yml_path, dict_path)
        if dict_path.exists() and dict_path.stat().st_size > 100:
            return model_path, dict_path

    if not auto_download:
        return None, None

    try:
        _AR_MODEL_DIR.mkdir(parents=True, exist_ok=True)
        for fname in ("inference.onnx", "inference.yml"):
            out = _AR_MODEL_DIR / fname
            if not out.exists() or out.stat().st_size == 0:
                req = urllib.request.Request(f"{_AR_MODEL_URL_BASE}/{fname}", headers={"User-Agent": "SIYAJ-OCR"})
                with urllib.request.urlopen(req, timeout=60) as resp:
                    out.write_bytes(resp.read())
        if _extract_dict_from_yml(yml_path, dict_path) and model_path.exists():
            return model_path, dict_path
    except Exception:
        pass
    return None, None


def _get_rapid_en() -> Any:
    global _RAPID_EN_INSTANCE, _RAPID_EN_TRIED
    if not _RAPID_EN_TRIED:
        _RAPID_EN_TRIED = True
        try:
            from rapidocr_onnxruntime import RapidOCR

            _RAPID_EN_INSTANCE = RapidOCR(text_score=0.25)
        except Exception:
            _RAPID_EN_INSTANCE = None
    return _RAPID_EN_INSTANCE


def _get_rapid_ar() -> Any:
    global _RAPID_AR_INSTANCE, _RAPID_AR_TRIED
    if not _RAPID_AR_TRIED:
        _RAPID_AR_TRIED = True
        try:
            model_path, dict_path = ensure_arabic_ppocr_model(auto_download=True)
            if model_path and dict_path:
                from rapidocr_onnxruntime import RapidOCR

                _RAPID_AR_INSTANCE = RapidOCR(
                    rec_model_path=str(model_path),
                    rec_keys_path=str(dict_path),
                    text_score=0.25,
                )
        except Exception:
            _RAPID_AR_INSTANCE = None
    return _RAPID_AR_INSTANCE


def get_ocr_status() -> dict[str, Any]:
    has_cv2 = False
    has_rapid = False
    has_ar_onnx = False
    has_easyocr = False
    has_pdfium = False
    tesseract_path = shutil.which("tesseract")

    try:
        import cv2  # noqa: F401
        has_cv2 = True
    except ImportError:
        pass
    try:
        import rapidocr_onnxruntime  # noqa: F401
        has_rapid = True
    except ImportError:
        pass
    mp, dp = ensure_arabic_ppocr_model(auto_download=False)
    has_ar_onnx = bool(mp and dp)
    try:
        import easyocr  # noqa: F401
        has_easyocr = True
    except ImportError:
        pass
    try:
        import pypdfium2  # noqa: F401
        has_pdfium = True
    except ImportError:
        pass

    active = "none"
    if has_rapid and has_ar_onnx:
        active = "rapidocr_ppocrv5_arabic+en"
    elif tesseract_path:
        active = "tesseract"
    elif has_easyocr:
        active = "easyocr"
    elif has_rapid:
        active = "rapidocr_onnxruntime"

    return {
        "primary_engine": active,
        "arabic_supported": bool(has_ar_onnx or tesseract_path or has_easyocr),
        "arabic_onnx_ready": has_ar_onnx,
        "rapidocr_ready": has_rapid,
        "tesseract_ready": bool(tesseract_path),
        "tesseract_path": tesseract_path or "",
        "easyocr_ready": has_easyocr,
        "opencv_ready": has_cv2,
        "pdf_render_ready": has_pdfium,
        "status": "ready" if active != "none" else "preprocessing_only",
    }


def preprocess_image_for_ocr(image_path: Path) -> tuple[np.ndarray, list[str]]:
    """
    Auto-orient via EXIF, grayscale, upscale low-DPI (<1600px), gentle denoise
    (preserving Arabic dots/diacritics), deskew, and CLAHE contrast enhancement.
    """
    applied: list[str] = []
    with Image.open(image_path) as im:
        oriented = ImageOps.exif_transpose(im)
        applied.append("exif_orient")
        rgb = np.array(oriented.convert("RGB"))

    try:
        import cv2
    except ImportError:
        gray = np.dot(rgb[..., :3], [0.299, 0.587, 0.114]).astype(np.uint8)
        applied.append("grayscale_numpy")
        return gray, applied

    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    applied.append("grayscale")

    h, w = gray.shape[:2]
    if w > 0 and w < 1600:
        scale = min(2.5, 1600.0 / float(w))
        gray = cv2.resize(gray, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        applied.append(f"upscale_{scale:.2f}x")

    # Gentle denoising preserving fine Arabic dots
    gray = cv2.fastNlMeansDenoising(gray, h=6, templateWindowSize=7, searchWindowSize=21)
    applied.append("denoise_gentle")

    # Deskew using minAreaRect of inverted thresholded text pixels
    try:
        thresh = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
        coords = np.column_stack(np.where(thresh > 0))
        if len(coords) >= 50:
            angle = cv2.minAreaRect(coords)[-1]
            if angle < -45:
                angle = -(90 + angle)
            else:
                angle = -angle
            if 0.5 <= abs(angle) <= 15.0:
                (ch, cw) = gray.shape[:2]
                mat = cv2.getRotationMatrix2D((cw // 2, ch // 2), angle, 1.0)
                gray = cv2.warpAffine(gray, mat, (cw, ch), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
                applied.append(f"deskew_{angle:.1f}deg")
    except Exception:
        pass

    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    gray = clahe.apply(gray)
    applied.append("clahe")

    return gray, applied


def _visual_arabic_to_logical(raw_ar: str) -> str:
    """Convert PP-OCRv5 visual-LTR Arabic line output into clean logical RTL order."""
    if not raw_ar or not _HAS_AR_RE.search(raw_ar):
        return raw_ar
    # PaddleOCR Arabic rec outputs characters visually LTR; reverse to logical Arabic order.
    # Preserve any embedded pure ASCII number/code spans in their original LTR order.
    rev = raw_ar[::-1]
    rev = re.sub(r"[A-Za-z0-9][A-Za-z0-9,./:%\-_]*", lambda m: m.group(0)[::-1] if len(m.group(0)) > 1 and not re.search(r"[\u0621-\u064A]", m.group(0)) else m.group(0), rev)
    return normalize_arabic_digits(rev.strip())


def _extract_reliable_ascii_tokens(raw_en: str, score_en: float) -> str:
    """Extract clean numbers, codes, currencies, and English keywords while dropping Arabic-glyph garbage."""
    if not raw_en or score_en < 0.60:
        return ""
    # Strip trailing/leading garbage around ':' caused by Arabic glyphs decoded by EN rec
    if ":" in raw_en:
        # Take side(s) with real numbers/uppercase identifiers
        segments = [s.strip() for s in raw_en.split(":") if s.strip()]
        good_segs = [s for s in segments if re.search(r"\d|(?:SAR|USD|EUR|INV|PO|VAT|CR|IBAN|Total|Subtotal|Qty|Amount)", s, re.IGNORECASE)]
        candidate = " ".join(good_segs)
    else:
        candidate = raw_en

    matches = _ASCII_TOKEN_RE.findall(candidate)
    cleaned: list[str] = []
    for tok in matches:
        # Normalize visual-order '%15' back to '15%'
        if re.match(r"^%\d", tok):
            tok = tok[1:] + "%"
        # Ignore tiny random 1-char OCR noise unless numeric
        if len(tok) == 1 and not tok.isdigit():
            continue
        cleaned.append(tok)

    if not cleaned:
        return ""
    # Reorder common visual-RTL currency prefix 'SAR 4,000,000' -> '4,000,000 SAR'
    joined = " ".join(cleaned)
    joined = re.sub(
        r"\b(SAR|USD|EUR|AED)\s+(\d[\d,]*(?:\.\d+)?)\b",
        r"\2 \1",
        joined,
        flags=re.IGNORECASE,
    )
    return joined.strip()


def _box_center(pts: Any) -> tuple[float, float]:
    ys = [float(p[1]) for p in pts]
    xs = [float(p[0]) for p in pts]
    return (sum(ys) / len(ys), sum(xs) / len(xs))


def _reconstruct_lines_and_tables(items: list[tuple[float, float, str, float]]) -> tuple[str, list[str]]:
    """
    Cluster OCR boxes `(y_center, x_center, text, conf)` into lines by Y proximity
    and emit readable text plus pipe-delimited Markdown tables for multi-column rows.
    """
    if not items:
        return "", []
    items_sorted = sorted(items, key=lambda t: (t[0], t[1]))
    rows: list[list[tuple[float, float, str, float]]] = []
    for item in items_sorted:
        if not rows or abs(item[0] - rows[-1][0][0]) > 22.0:
            rows.append([item])
        else:
            rows[-1].append(item)

    plain_lines: list[str] = []
    table_rows: list[list[str]] = []
    for row in rows:
        row.sort(key=lambda t: t[1])
        texts = [normalize_arabic_digits(t[2].strip()) for t in row if t[2].strip()]
        if not texts:
            continue
        if len(texts) >= 2:
            table_rows.append(texts)
            plain_lines.append(" | ".join(texts))
        else:
            plain_lines.append(texts[0])

    md_tables: list[str] = []
    if len(table_rows) >= 2:
        max_cols = max(len(r) for r in table_rows)
        norm_rows = [r + [""] * (max_cols - len(r)) for r in table_rows]
        header = "| " + " | ".join(norm_rows[0]) + " |"
        sep = "| " + " | ".join(["---"] * max_cols) + " |"
        body = ["| " + " | ".join(r) + " |" for r in norm_rows[1:]]
        md_tables.append("\n".join([header, sep, *body]))

    return "\n".join(plain_lines), md_tables


def run_ocr_on_image(image_path: Path) -> dict[str, Any]:
    """
    Run high-accuracy dual-model ONNX OCR:
      - Primary Arabic+English fusion: RapidOCR det + official PaddleOCR PP-OCRv5 Arabic rec + PP-OCRv4 EN/digit rec
      - Secondary fallback: Tesseract CLI (ara+eng) if installed
      - Zero CUDA / PyTorch requirement (runs cleanly on Windows AMD/Intel/NVIDIA/CPU laptops)
    """
    warnings: list[str] = []
    try:
        processed, prep_steps = preprocess_image_for_ocr(image_path)
    except Exception as exc:
        return {
            "text": "",
            "markdown_tables": [],
            "avg_confidence": 0.0,
            "engine_used": "none",
            "preprocessing_applied": [],
            "warnings": [f"Image preprocessing failed: {exc}"],
            "char_count": 0,
        }

    text = ""
    md_tables: list[str] = []
    avg_conf = 0.0
    engine_used = "none"

    ocr_ar = _get_rapid_ar()
    ocr_en = _get_rapid_en()

    if ocr_ar is not None or ocr_en is not None:
        try:
            ar_res = ocr_ar(processed)[0] if ocr_ar is not None else None
            en_res = ocr_en(processed)[0] if ocr_en is not None else None

            ar_list = list(ar_res) if ar_res else []
            en_list = list(en_res) if en_res else []

            engine_used = "rapidocr_ppocrv5_arabic+en" if (ocr_ar is not None and ocr_en is not None) else (
                "rapidocr_ppocrv5_arabic" if ocr_ar is not None else "rapidocr_onnxruntime"
            )

            boxes: list[tuple[float, float, str, float]] = []
            confs: list[float] = []

            count = max(len(ar_list), len(en_list))
            for i in range(count):
                a = ar_list[i] if i < len(ar_list) else None
                e = en_list[i] if i < len(en_list) else None
                ref_pts = (a[0] if a is not None else e[0])
                yc, xc = _box_center(ref_pts)

                ar_raw = str(a[1]).strip() if (a is not None and len(a) >= 3) else ""
                ar_score = float(a[2]) if (a is not None and len(a) >= 3) else 0.0
                en_raw = str(e[1]).strip() if (e is not None and len(e) >= 3) else ""
                en_score = float(e[2]) if (e is not None and len(e) >= 3) else 0.0

                ar_has_letters = bool(_HAS_AR_RE.search(ar_raw)) and ar_score >= 0.45
                en_clean_ascii = _extract_reliable_ascii_tokens(en_raw, en_score)
                en_is_pure_ascii = bool(en_raw) and en_score >= 0.78 and all(ord(ch) < 128 for ch in en_raw)

                if ar_has_letters:
                    ar_logical = _visual_arabic_to_logical(ar_raw)
                    # Fuse extracted numbers / codes / currency tokens from PP-OCRv4 EN rec when present
                    if en_clean_ascii and not any(tok in ar_logical for tok in en_clean_ascii.split() if len(tok) >= 3):
                        fused = f"{ar_logical}: {en_clean_ascii}"
                        conf = max(ar_score, en_score)
                    else:
                        fused = ar_logical
                        conf = ar_score
                    boxes.append((yc, xc, fused, conf))
                    confs.append(conf)
                elif en_is_pure_ascii:
                    boxes.append((yc, xc, normalize_arabic_digits(en_raw), en_score))
                    confs.append(en_score)
                elif en_clean_ascii and en_score >= 0.65:
                    boxes.append((yc, xc, en_clean_ascii, en_score))
                    confs.append(en_score)
                elif ar_raw and ar_score >= 0.40:
                    boxes.append((yc, xc, _visual_arabic_to_logical(ar_raw), ar_score))
                    confs.append(ar_score)

            text, md_tables = _reconstruct_lines_and_tables(boxes)
            avg_conf = round((sum(confs) / len(confs)) * 100.0, 1) if confs else 0.0
        except Exception as exc:
            warnings.append(f"RapidOCR error: {str(exc)[:160]}")

    # Secondary fallback: Local Tesseract CLI (ara+eng) if available and RapidOCR returned empty
    if not text and shutil.which("tesseract"):
        tmp_png = Path(tempfile.gettempdir()) / f"sijaj_ocr_{image_path.stem}.png"
        try:
            Image.fromarray(processed).save(tmp_png)
            proc = subprocess.run(
                ["tesseract", str(tmp_png), "stdout", "-l", "ara+eng", "--psm", "6"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                text = normalize_arabic_digits(proc.stdout.strip())
                engine_used = "tesseract"
                avg_conf = 82.0
        except Exception as exc:
            warnings.append(f"Tesseract error: {str(exc)[:160]}")
        finally:
            tmp_png.unlink(missing_ok=True)

    if engine_used == "none":
        warnings.append("No local OCR engine available; install rapidocr-onnxruntime or Tesseract (ara+eng).")
    elif not text:
        warnings.append("OCR completed but no readable text was detected.")
    elif avg_conf < 75.0:
        warnings.append(f"LOW_OCR_CONFIDENCE ({avg_conf}%): Verify critical digits and invoice totals manually.")

    return {
        "text": text,
        "markdown_tables": md_tables,
        "avg_confidence": avg_conf,
        "engine_used": engine_used,
        "preprocessing_applied": prep_steps,
        "warnings": warnings,
        "char_count": len(text),
    }


def render_pdf_page_to_temp_image(pdf_path: Path, page_index: int) -> Path | None:
    """Render a scanned PDF page to a temporary PNG using pypdfium2."""
    try:
        import pypdfium2 as pdfium

        pdf = pdfium.PdfDocument(str(pdf_path))
        try:
            page = pdf[page_index]
            bitmap = page.render(scale=2.0)
            pil_image = bitmap.to_pil()
            tmp_path = Path(tempfile.gettempdir()) / f"sijaj_pdfpage_{pdf_path.stem}_{page_index}.png"
            pil_image.save(tmp_path)
            return tmp_path
        finally:
            pdf.close()
    except Exception:
        return None
