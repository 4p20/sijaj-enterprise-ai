from __future__ import annotations

from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from reportlab.platypus import Table, TableStyle
from reportlab.lib import colors

from gateway.app.services.doc_parser import extract_text_and_meta, fix_visual_arabic
from gateway.app.services.domain_tools import detect_and_run_verified_calculations


def _make_rtl_financial_pdf(out_path: Path) -> None:
    font_file = Path(r"C:\Windows\Fonts\arial.ttf")
    has_arial = font_file.exists()
    font_name = "Helvetica"
    if has_arial:
        try:
            pdfmetrics.registerFont(TTFont("ArialTTF", str(font_file)))
        except Exception:
            pass
        font_name = "ArialTTF"

    c = canvas.Canvas(str(out_path), pagesize=A4)
    c.setFont(font_name, 11)
    # Visual-order reversed Arabic lines (identical to standard ReportLab/Word RTL PDF export bug)
    c.drawString(40, 800, "ىسرملا ةكرش - Financial Report 2026")
    c.drawString(40, 780, "روصنم دلاخ - IBAN: SA4420000001234567890123")

    # RTL visual LTR column order: Units on far left, Branch on far right
    data = [
        ["Units", "Payroll", "OpEx", "COGS", "Revenue", "Branch"],
        ["1,200", "250,000", "450,000", "2,200,000", "4,000,000", "ىسرملا ةكرش"],
        ["850", "180,000", "350,000", "1,800,000", "3,000,000", "رحبلا ةعومجم"],
        ["600", "120,000", "200,000", "900,000", "2,000,000", "جيلخلا ةسسؤم"],
        ["350", "80,000", "120,000", "400,000", "1,000,000", "ةيقرشلا ةكرش"],
    ]
    tbl = Table(data, colWidths=[65, 80, 80, 85, 85, 115])
    tbl.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, -1), font_name),
                ("FONTSIZE", (0, 0), (-1, -1), 9),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
            ]
        )
    )
    tbl.wrapOn(c, 500, 400)
    tbl.drawOn(c, 40, 620)
    c.save()


def test_fix_visual_arabic_helper():
    assert fix_visual_arabic("ىسرملا ةكرش") == "شركة المرسى"
    assert fix_visual_arabic("روصنم دلاخ") == "خالد منصور"
    assert fix_visual_arabic("رحبلا ةعومجم") == "مجموعة البحر"
    assert fix_visual_arabic("جيلخلا ةسسؤم") == "مؤسسة الخليج"
    # Logical Arabic MUST stay untouched
    assert fix_visual_arabic("شركة المرسى للخدمات اللوجستية") == "شركة المرسى للخدمات اللوجستية"
    # Full 24-char IBAN untouched
    assert "SA4420000001234567890123" in fix_visual_arabic("IBAN: SA4420000001234567890123")


def test_rtl_pdf_extraction_column_alignment_and_verified_math(tmp_path: Path):
    pdf_path = tmp_path / "rtl_financial_test.pdf"
    _make_rtl_financial_pdf(pdf_path)

    extracted, _, _, _ = extract_text_and_meta(pdf_path, ".pdf")
    print("\n--- EXTRACTED RTL PDF ---\n" + extracted)

    # Visual-order Arabic restored cleanly
    assert "شركة المرسى" in extracted
    assert "ىسرملا ةكرش" not in extracted
    assert "خالد منصور" in extracted
    assert "روصنم دلاخ" not in extracted
    assert "SA4420000001234567890123" in extracted

    # Columns aligned logically: Branch | Revenue | COGS | OpEx | Payroll | Units
    assert "| Branch | Revenue | COGS | OpEx | Payroll | Units |" in extracted
    assert "| شركة المرسى | 4,000,000 | 2,200,000 | 450,000 | 250,000 | 1,200 |" in extracted

    # Verified Decimal calculations wired from Markdown pipe table
    tools, results, xml = detect_and_run_verified_calculations(extracted)
    assert "income_statement" in tools
    stmt = results["income_statement"]
    assert stmt["branches"][0]["revenue"] == "4000000.00"
    assert stmt["totals"]["revenue"] == "10000000.00"
    assert stmt["totals"]["cogs"] == "5300000.00"
    assert stmt["totals"]["opex"] == "1120000.00"
    assert stmt["totals"]["payroll"] == "630000.00"
    assert stmt["totals"]["total_costs"] == "7050000.00"
    assert stmt["totals"]["net_profit"] == "2950000.00"
    assert stmt["totals"]["units"] == "3000"
    assert "<VERIFIED_CALCULATIONS" in xml
