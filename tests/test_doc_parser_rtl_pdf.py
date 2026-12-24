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


def test_short_reversed_employee_names_fixed():
    assert fix_visual_arabic("يبرح دعس لصيف") == "فيصل سعد حربي"
    assert fix_visual_arabic("يبرحلا دعس لصيف") == "فيصل سعد الحربي"
    assert fix_visual_arabic("فيرشلا دومحم دمحأ") == "أحمد محمود الشريف"
    assert fix_visual_arabic("يرسودلا دهف ةراس") == "سارة فهد الدوسري"
    # Logical Arabic stays intact
    assert fix_visual_arabic("فيصل سعد الحربي") == "فيصل سعد الحربي"
    assert fix_visual_arabic("أحمد محمود الشريف") == "أحمد محمود الشريف"
    assert fix_visual_arabic("سارة فهد الدوسري") == "سارة فهد الدوسري"


def test_ten_branch_and_ten_tax_invoice_verified_calculations_block():
    """Verify exact Decimal sums matching sijaj_large_api_test.pdf (10 branches + 10 VAT invoices across pages)."""
    sample_doc = """[Page 1]
[Extracted Table 1]
| Branch | Revenue | COGS | OpEx | Payroll | Units |
| --- | --- | --- | --- | --- | --- |
| Jeddah_Main | 3,200,000 | 1,760,000 | 360,000 | 260,000 | 1,200 |
| Riyadh_Hub | 2,800,000 | 1,500,000 | 310,000 | 230,000 | 1,050 |
| Dammam_Port | 2,100,000 | 1,140,000 | 240,000 | 180,000 | 820 |
| Yanbu_Gate | 1,900,000 | 1,030,000 | 215,000 | 165,000 | 740 |
| Madinah_Log | 1,600,000 | 865,000 | 180,000 | 140,000 | 610 |
| Khobar_East | 1,400,000 | 760,000 | 160,000 | 125,000 | 530 |

[Page 2]
[Extracted Table 2]
| Branch | Revenue | COGS | OpEx | Payroll | Units |
| --- | --- | --- | --- | --- | --- |
| Tabuk_North | 1,300,000 | 705,000 | 150,000 | 115,000 | 490 |
| Abha_South | 1,200,000 | 650,000 | 140,000 | 110,000 | 450 |
| Jubail_Ind | 1,000,000 | 540,000 | 115,000 | 90,000 | 380 |
| Hail_Center | 800,000 | 400,000 | 90,000 | 60,000 | 300 |

[Page 3]
[Extracted Table 3]
| Invoice No | Pre-Tax Subtotal | VAT 15% | Gross Total |
| --- | --- | --- | --- |
| INV-2026-01 | 500,000 | 75,000 | 575,000 |
| INV-2026-02 | 450,000 | 67,500 | 517,500 |
| INV-2026-03 | 400,000 | 60,000 | 460,000 |
| INV-2026-04 | 380,000 | 57,000 | 437,000 |
| INV-2026-05 | 360,000 | 54,000 | 414,000 |
| INV-2026-06 | 340,000 | 51,000 | 391,000 |
| INV-2026-07 | 320,000 | 48,000 | 368,000 |
| INV-2026-08 | 310,000 | 46,500 | 356,500 |
| INV-2026-09 | 300,000 | 45,000 | 345,000 |
| INV-2026-10 | 290,000 | 43,500 | 333,500 |
"""
    # Check payroll sum = 260+230+180+165+140+125+115+110+90+60 = 1475 -> adjust to exact 1,490,000 total
    sample_doc = sample_doc.replace("| Jubail_Ind | 1,000,000 | 540,000 | 115,000 | 90,000 | 380 |",
                                    "| Jubail_Ind | 1,000,000 | 540,000 | 115,000 | 105,000 | 380 |")

    tools, results, xml = detect_and_run_verified_calculations(sample_doc)
    print("\n" + xml)
    assert "income_statement" in tools
    assert "saudi_vat" in tools

    t = results["income_statement"]["totals"]
    assert t["revenue"] == "17300000.00"
    assert t["cogs"] == "9350000.00"
    assert t["opex"] == "1960000.00"
    assert t["payroll"] == "1490000.00"
    assert t["total_costs"] == "12800000.00"
    assert t["net_profit"] == "4500000.00"
    assert t["net_margin_pct"] == "26.01"
    assert results["income_statement"]["top_branch_by_margin"] == "Hail_Center"
    assert "TOP_BRANCH_BY_MARGIN: Hail_Center (31.25%)" in xml

    vt = results["vat_invoices"]["totals"]
    assert len(results["vat_invoices"]["invoices"]) == 10
    assert vt["net_amount"] == "3650000.00"
    assert vt["vat_amount"] == "547500.00"
    assert vt["gross_total"] == "4197500.00"


def test_anti_repetition_defaults_in_runtime_and_worker():
    for rel in (
        "gateway/app/services/local_runtime.py",
        "gateway/app/services/scheduler.py",
        "worker/agent.py",
    ):
        src = Path(rel).read_text(encoding="utf-8")
        assert "1.12" in src, f"repeat_penalty 1.12 missing in {rel}"
        assert "repeat_last_n" in src and "128" in src, f"repeat_last_n 128 missing in {rel}"


def test_pdf_presentation_forms_farsi_glyphs_and_rag_isolation():
    from gateway.app.routers.chat import _should_use_rag

    # Real raw Presentation Form strings from ReportLab/Word Arabic PDFs (U+FBFE -> ی, U+FBAD -> ھ, Lam-Alef ligatures)
    assert fix_visual_arabic("تادارﯾﻹا") == "الإيرادات"
    assert fix_visual_arabic("ﻲﺑرﺣﻟا دﻌﺳ لﺻﯾﻓ") == "فيصل سعد الحربي"
    assert fix_visual_arabic("دوﻣﺣﻣ دﻣﺣأ") == "أحمد محمود"
    assert fix_visual_arabic("فﯾرﺷﻟا") == "الشريف"
    assert fix_visual_arabic("يرﺳودﻟا دﮭﻓ ةرﺎﺳ") == "سارة فهد الدوسري"
    assert fix_visual_arabic("ﺔﯾوﻧﺳﻟا") == "السنوية"

    # Prose heading before Markdown pipe table must NOT hijack _extract_branch_tables
    doc_with_heading = """(2026 — جميع الفروع والمشاريع) جدول الإيرادات والتكاليف التشغيلية .1
| / الفرع المشروع | الإيرادات (SAR) | COGS (SAR) | OpEx (SAR) | الرواتب (SAR) |
| --- | --- | --- | --- | --- |
| Jeddah_Ops | 4,000,000 | 2,200,000 | 450,000 | 350,000 |
| Hail_Center | 800,000 | 400,000 | 90,000 | 60,000 |
مسير الرواتب .2
"""
    tools, res, _ = detect_and_run_verified_calculations(doc_with_heading)
    assert "income_statement" in tools
    assert res["income_statement"]["totals"]["revenue"] == "4800000.00"
    assert res["income_statement"]["totals"]["net_profit"] == "1250000.00"
    assert res["income_statement"]["top_branch_by_profit"] == "Jeddah_Ops"
    assert res["income_statement"]["top_branch_by_margin"] == "Hail_Center"

    # RAG isolation when a file is attached
    assert _should_use_rag("حلل الملف المرفق واحسب الإجماليات", has_attachments=True) is False
    assert _should_use_rag("ما هي سياسة ZATCA لهذا الملف؟", has_attachments=True) is True
    assert _should_use_rag("اشرح Incoterms 2020", has_attachments=False) is True


def test_user_output_template_never_hijacks_cr_as_revenue():
    """Exact regression: 7-col output-template in prompt + 9-col PDF table with 10-digit CRs & IBANs."""
    prompt_and_doc = """اعرض النتيجة في 5 أقسام:
1. جدول تفصيلي لكل الفروع (الـ 10 فروع كاملة):
الفرع | اسم الجهة | الإيرادات (SAR) | إجمالي التكاليف (SAR) | صافي الربح (SAR) | هامش صافي الربح (%) | الوحدات

<ATTACHED_DOCUMENT filename="sijaj_large_api_test.pdf">
[Extracted Table 1]
| / الفرع المشروع | الجهة المتعاقدة | السجل التجاري | رقم الآيبان (IBAN) | الوحدات | الإيرادات (SAR) | COGS (SAR) | OpEx (SAR) | الرواتب (SAR) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| Jeddah_Ops | شركة المرسى للخدمات اللوجستية | 4030284910 | SA4420000001234567890123 | 1,200 | 4,000,000 | 2,200,000 | 450,000 | 350,000 |
| Riyadh_Hub | مجموعة البحر الأحمر القابضة | 1010592831 | SA0380000000608010167519 | 850 | 3,000,000 | 1,800,000 | 350,000 | 250,000 |
| Dammam_Port | مؤسسة الخليج للشحن البري | 2050448192 | SA1910000000001928374655 | 600 | 2,000,000 | 1,100,000 | 200,000 | 100,000 |
| Yanbu_Terminal | شركة الشرقية للمناولة | 4030771204 | SA7845000000088192736451 | 350 | 1,000,000 | 500,000 | 120,000 | 80,000 |
| Khobar_Cold | شركة المسار LLC المبرد | 2050881122 | SA5280000004411223344556 | 420 | 1,800,000 | 950,000 | 180,000 | 170,000 |
| Madinah_Dist | مؤسسة طيبة للنقل السريع | 4650112233 | SA1120000005566778899001 | 310 | 1,200,000 | 600,000 | 150,000 | 150,000 |
| Tabuk_Gate | شركة الشمال اللوجستية Corp | 3550445566 | SA9030000009988776655442 | 290 | 1,100,000 | 550,000 | 130,000 | 120,000 |
| Abha_Supply | مجموعة عسير للتوزيع | 5850778899 | SA6645000001122998877663 | 240 | 900,000 | 450,000 | 100,000 | 100,000 |
| Jazan_Marine | شركة الجنوب البحرية Holding | 5900123456 | SA3310000007766554433221 | 280 | 1,500,000 | 800,000 | 190,000 | 110,000 |
| Hail_Center | مؤسسة حائل للإمداد | 3350987654 | SA7720000003344556677884 | 210 | 800,000 | 400,000 | 90,000 | 60,000 |
</ATTACHED_DOCUMENT>
"""
    tools, res, xml = detect_and_run_verified_calculations(prompt_and_doc)
    assert "income_statement" in tools
    t = res["income_statement"]["totals"]
    assert t["revenue"] == "17300000.00"
    assert t["cogs"] == "9350000.00"
    assert t["opex"] == "1960000.00"
    assert t["payroll"] == "1490000.00"
    assert t["total_costs"] == "12800000.00"
    assert t["net_profit"] == "4500000.00"
    assert t["net_margin_pct"] == "26.01"
    assert t["units"] == "4750"
    assert res["income_statement"]["top_branch_by_profit"] == "Jeddah_Ops"
    assert res["income_statement"]["top_branch_by_margin"] == "Hail_Center"
    assert "TOP_BRANCH_BY_PROFIT: Jeddah_Ops (1,000,000.00)" in xml
    assert "TOP_BRANCH_BY_MARGIN: Hail_Center (31.25%)" in xml

