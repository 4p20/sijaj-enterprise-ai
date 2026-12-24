from __future__ import annotations

import shutil
import subprocess
import tempfile
import unicodedata
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

_AR_DIGIT_TRANS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")

_RAPID_OCR_INSTANCE: Any = None
_RAPID_OCR_TRIED: bool = False


def normalize_arabic_digits(text: str) -> str:
    """Convert Arabic-Indic and Persian digits to ASCII digits for reliable invoice/table parsing."""
    if not text:
        return ""
    return unicodedata.normalize("NFKC", text).translate(_AR_DIGIT_TRANS)


def _get_rapid_ocr() -> Any:
    global _RAPID_OCR_INSTANCE, _RAPID_OCR_TRIED
    if not _RAPID_OCR_TRIED:
        _RAPID_OCR_TRIED = True
        try:
            from rapidocr_onnxruntime import RapidOCR

            _RAPID_OCR_INSTANCE = RapidOCR()
        except Exception:
            _RAPID_OCR_INSTANCE = None
    return _RAPID_OCR_INSTANCE


def get_ocr_status() -> dict[str, Any]:
    has_cv2 = False
    has_rapid = False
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
    if has_rapid:
        active = "rapidocr_onnxruntime"
    elif tesseract_path:
        active = "tesseract"
    elif has_easyocr:
        active = "easyocr"

    return {
        "primary_engine": active,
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
        if not rows or abs(item[0] - rows[-1][0][0]) > 18.0:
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
    """Run dual-path OCR (rapidocr_onnxruntime -> tesseract ara+eng -> safe empty fallback)."""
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

    # Primary: RapidOCR (ONNX CPU, pure Python + zero CUDA requirement)
    ocr = _get_rapid_ocr()
    if ocr is not None:
        try:
            result, _ = ocr(processed)
            engine_used = "rapidocr_onnxruntime"
            if result:
                boxes: list[tuple[float, float, str, float]] = []
                confs: list[float] = []
                for entry in result:
                    if len(entry) >= 3:
                        pts, txt, score = entry[0], str(entry[1]), float(entry[2])
                        ys = [float(p[1]) for p in pts]
                        xs = [float(p[0]) for p in pts]
                        yc = sum(ys) / len(ys)
                        xc = sum(xs) / len(xs)
                        boxes.append((yc, xc, txt, score))
                        confs.append(score)
                text, md_tables = _reconstruct_lines_and_tables(boxes)
                avg_conf = round((sum(confs) / len(confs)) * 100.0, 1) if confs else 0.0
        except Exception as exc:
            warnings.append(f"RapidOCR error: {str(exc)[:160]}")

    # Secondary: Local Tesseract CLI (ara+eng) if available and RapidOCR returned empty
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
