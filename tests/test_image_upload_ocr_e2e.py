from __future__ import annotations

from pathlib import Path

import arabic_reshaper
from bidi.algorithm import get_display
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont

from gateway.app.main import app
from gateway.app.services.ocr_engine import get_ocr_status, run_ocr_on_image


def _shape_ar(text: str) -> str:
    return get_display(arabic_reshaper.reshape(text))


def _render_arabic_en_invoice(path: Path, fmt: str = "PNG") -> None:
    font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 42)
    img = Image.new("RGB", (1400, 620), "white")
    draw = ImageDraw.Draw(img)
    lines = [
        _shape_ar("شركة المرسى للخدمات اللوجستية"),
        _shape_ar("رقم الفاتورة: INV-2026-01"),
        _shape_ar("المبلغ قبل الضريبة: 4,000,000 SAR"),
        _shape_ar("ضريبة القيمة المضافة 15%: 600,000 SAR"),
        _shape_ar("الإجمالي: 4,600,000 SAR"),
    ]
    for i, ln in enumerate(lines):
        draw.text((80, 50 + i * 105), ln, fill="black", font=font)
    img.save(path, format=fmt)


def test_ocr_status_reports_arabic_support():
    st = get_ocr_status()
    assert st["status"] == "ready"
    assert st["arabic_supported"] is True
    assert "arabic" in st["primary_engine"]


def test_image_upload_png_and_jpg_ocr_e2e(tmp_path: Path):
    png_path = tmp_path / "invoice_ar_en.png"
    jpg_path = tmp_path / "invoice_ar_en.jpg"
    _render_arabic_en_invoice(png_path, "PNG")
    _render_arabic_en_invoice(jpg_path, "JPEG")

    # Direct OCR check
    res = run_ocr_on_image(png_path)
    print("\n--- OCR EXTRACTED ---\n" + res["text"])
    assert res["avg_confidence"] >= 75.0
    assert "شركة المرسى" in res["text"]
    assert "الإجمالي" in res["text"]
    assert "INV-2026-01" in res["text"]
    assert "4,000,000" in res["text"]
    assert "600,000" in res["text"]
    assert "4,600,000" in res["text"]

    # End-to-end FastAPI upload endpoint check for BOTH .png and .jpg
    from gateway.app.security import create_access_token
    from gateway.app.db import db_session, init_db, utc_now_iso
    import bcrypt, uuid

    init_db()
    uid = str(uuid.uuid4())
    uname = f"ocr_tester_{uid[:6]}"
    with db_session() as conn:
        conn.execute(
            "INSERT INTO users (id, username, display_name, password_hash, role, is_active, created_at) "
            "VALUES (?, ?, ?, ?, 'admin', 1, ?)",
            (uid, uname, "OCR Tester", bcrypt.hashpw(b"SecretPass123!", bcrypt.gensalt()).decode(), utc_now_iso()),
        )
    token = create_access_token(uid, uname, "admin")
    client = TestClient(app)

    for img_path, mime in ((png_path, "image/png"), (jpg_path, "image/jpeg")):
        with img_path.open("rb") as f:
            resp = client.post(
                "/api/v1/chat/upload",
                headers={"Authorization": f"Bearer {token}"},
                files={"file": (img_path.name, f, mime)},
            )
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["extracted_chars"] > 40
        assert data["ocr_confidence"] is not None and data["ocr_confidence"] >= 75.0
        assert "arabic" in data["ocr_engine"]
