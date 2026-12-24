from __future__ import annotations

import tempfile
from pathlib import Path

from PIL import Image, ImageDraw

from gateway.app.services.ocr_engine import (
    get_ocr_status,
    normalize_arabic_digits,
    preprocess_image_for_ocr,
    run_ocr_on_image,
)


def test_arabic_indic_digit_normalization():
    raw = "فاتورة رقم: ٤٠٣٠٢٨٤٩١٠ | الإجمالي: ١٢٥٠٫٥٠ ريال (٠١٢٣٤٥٦٧٨٩)"
    norm = normalize_arabic_digits(raw)
    assert "4030284910" in norm
    assert "0123456789" in norm


def test_ocr_preprocessing_deskew_and_result_contract():
    tmp_dir = Path(tempfile.mkdtemp(prefix="sijaj_ocr_test_"))
    img_path = tmp_dir / "invoice_sample.png"

    # Create a synthetic low-DPI invoice image rotated by 4 degrees
    img = Image.new("RGB", (720, 260), color=(255, 255, 255))
    draw = ImageDraw.Draw(img)
    draw.text((40, 40), "TAX INVOICE  #INV-2025-88", fill=(10, 10, 10))
    draw.text((40, 90), "Subtotal: 10000 SAR", fill=(10, 10, 10))
    draw.text((40, 130), "VAT 15%:  1500 SAR", fill=(10, 10, 10))
    draw.text((40, 170), "Total:    11500 SAR", fill=(10, 10, 10))
    rotated = img.rotate(4, expand=True, fillcolor=(255, 255, 255))
    rotated.save(img_path)

    status = get_ocr_status()
    assert status["opencv_ready"] is True
    assert status["pdf_render_ready"] is True

    processed, steps = preprocess_image_for_ocr(img_path)
    assert processed.ndim == 2  # Grayscale output
    assert "exif_orient" in steps
    assert "grayscale" in steps
    assert any(s.startswith("upscale_") for s in steps)
    assert "clahe" in steps

    ocr_res = run_ocr_on_image(img_path)
    assert "text" in ocr_res
    assert "avg_confidence" in ocr_res
    assert "engine_used" in ocr_res
    assert "preprocessing_applied" in ocr_res
    assert "warnings" in ocr_res
    if ocr_res["engine_used"] != "none":
        assert ocr_res["char_count"] > 0
        assert "11500" in ocr_res["text"] or "INVOICE" in ocr_res["text"].upper()
