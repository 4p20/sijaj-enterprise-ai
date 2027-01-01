from __future__ import annotations

import json
import uuid
from decimal import Decimal
from pathlib import Path
from unittest.mock import AsyncMock, patch

import bcrypt
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from gateway.app.db import DEFAULT_POLICIES, db_session, init_db, utc_now_iso
from gateway.app.main import app
from gateway.app.security import create_access_token, decrypt_secret
from gateway.app.services import audit_replay, email_agent, fact_ledger, number_verifier, privacy_xray, radar_diff


def _create_test_user(role: str = "admin") -> tuple[str, str, str]:
    init_db()
    uid = str(uuid.uuid4())
    uname = f"v2_{role}_{uid[:8]}"
    with db_session() as conn:
        conn.execute(
            "INSERT INTO users (id, username, display_name, password_hash, role, is_active, created_at) "
            "VALUES (?, ?, ?, ?, ?, 1, ?)",
            (
                uid,
                uname,
                f"Test {role}",
                bcrypt.hashpw(b"SecurePass123!", bcrypt.gensalt()).decode(),
                role,
                utc_now_iso(),
            ),
        )
    token = create_access_token(uid, uname, role)
    return uid, uname, token


def test_fact_ledger_xlsx_formula_evaluation_and_csv(tmp_path: Path):
    wb = Workbook()
    ws = wb.active
    ws.title = "RFQ_Comparison"
    ws.append(["Item", "Qty", "Unit Price", "Line Total"])
    ws.append(["Industrial Pump", 10, 1200, "=B2*C2"])
    ws.append(["Valve Assembly", 5, 400, "=B3*C3"])
    ws.append(["Total", "", "", "=SUM(D2:D3)"])
    xlsx_path = tmp_path / "rfq_synthetic.xlsx"
    wb.save(str(xlsx_path))
    wb.close()

    # Openpyxl never wrote cached formula values; pure-Python evaluator MUST compute them
    raw_facts, eval_md = fact_ledger.extract_xlsx_facts(xlsx_path)
    assert "12000" in eval_md
    assert "2000" in eval_md
    assert "14000" in eval_md

    ledger = fact_ledger.build_fact_ledger(
        [{"filename": "rfq_synthetic.xlsx", "text": eval_md, "xlsx_facts": raw_facts}]
    )
    assert ledger["fact_count"] >= 6
    vals = {f["value"] for f in ledger["facts"]}
    assert "12000" in vals
    assert "2000" in vals
    assert "14000" in vals
    assert any("RFQ_Comparison!D2:D3" in f["source_ref"] for f in ledger["facts"])

    # Verify CSV + Markdown provenance as well
    csv_doc = "Item,Qty,Unit Price,Total\nSensor Node,4,250,1000\nCable Kit,2,150,300\n"
    csv_ledger = fact_ledger.build_fact_ledger([{"filename": "quote.csv", "text": csv_doc}])
    assert any("CSV Row" in f["source_ref"] for f in csv_ledger["facts"])
    assert any(f["value"] == "1300" and f["category"] == "derived_total" for f in csv_ledger["facts"])


def test_number_verifier_catches_hallucination_and_passes_grounded():
    facts = [
        {
            "fact_id": "F-01",
            "label": "Supplier A Subtotal",
            "value": "100000.00",
            "numeric_value": "100000.00",
            "unit": "SAR",
            "source_ref": "quote_a.pdf, Page 1",
            "category": "metric",
        },
        {
            "fact_id": "F-02",
            "label": "Supplier B Subtotal",
            "value": "115000.00",
            "numeric_value": "115000.00",
            "unit": "SAR",
            "source_ref": "quote_b.pdf, Page 1",
            "category": "metric",
        },
        {
            "fact_id": "F-03",
            "label": "VAT 15%",
            "value": "15000.00",
            "numeric_value": "15000.00",
            "unit": "SAR",
            "source_ref": "quote_a.pdf, Page 1",
            "category": "metric",
        },
    ]

    good_text = (
        "Supplier A quoted 100,000 SAR [F-01] plus 15,000 SAR VAT [F-03] (15% rate), totaling 115,000 SAR. "
        "Supplier B is 15,000 SAR higher."
    )
    good_report = number_verifier.verify_numbers_against_ledger(good_text, facts)
    assert good_report["status"] == "VERIFIED"
    assert good_report["flagged_count"] == 0
    assert good_report["verified_count"] >= 3

    bad_text = "Supplier A quoted 100,000 SAR [F-01], but total landed cost jumped to 287,450 SAR."
    bad_report = number_verifier.verify_numbers_against_ledger(bad_text, facts)
    assert bad_report["status"] == "FLAGGED"
    assert bad_report["flagged_count"] == 1
    flagged = bad_report["flagged_numbers"][0]
    assert flagged["raw_number"] == "287,450"
    assert flagged["nearest_fact_id"] == "F-02"


def test_privacy_xray_counts_and_zero_leakage():
    raw = (
        "Supplier: شركة النخبة للتجارة\n"
        "CR: 1010556677\n"
        "VAT: 310123456700003\n"
        "IBAN: SA03 8000 0000 6080 1016 7519\n"
        "Phone: +966 55 123 4567\n"
        "Email: billing@elite-vendor.sa\n"
        "National ID: 1098765432\n"
        "Authorized Signatory: Khalid Mansour\n"
        "Grand Total: 450,000 SAR\n"
    )
    masked, vault, xray = privacy_xray.build_privacy_xray(raw, dict(DEFAULT_POLICIES))
    try:
        assert xray["outbound_leakage"] == 0
        assert xray["total_entities_masked"] >= 7
        ebt = xray["entities_by_type"]
        assert ebt["IBAN"] >= 1
        assert ebt["CR"] >= 1
        assert ebt["VAT"] >= 1
        assert ebt["PHONE"] >= 1
        assert ebt["EMAIL"] >= 1
        assert ebt["NATIONAL_ID"] >= 1
        assert ebt["SCALED_AMOUNT"] >= 1
        assert "SA03" not in masked
        assert "billing@elite-vendor.sa" not in masked
        assert "1010556677" not in masked
        assert "450,000" not in masked
        assert len(xray["diff_segments"]) >= 5
    finally:
        vault.wipe()


def test_radar_diff_detects_iban_fraud_price_hike_and_term_shift():
    doc_a = {
        "filename": "PO-2026-100.txt",
        "text": (
            "Vendor: Gulf Industrial LLC\n"
            "Bank Name: Al Rajhi Bank\n"
            "IBAN: SA0380000000608010167519\n"
            "CR: 1010445566\n"
            "VAT: 310123456700003\n"
            "Email: finance@gulf-ind.sa\n"
            "Payment Terms: Net 45\n"
            "Lead Time: 14 days\n"
            "| SKU | Item | Qty | Unit Price | Line Total |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| P-01 | Hydraulic Pump | 10 | 1000 | 10000 |\n"
            "Subtotal: 10,000 SAR\n"
            "VAT 15%: 1,500 SAR\n"
            "Grand Total: 11,500 SAR\n"
        ),
    }
    doc_b = {
        "filename": "INV-2026-100.txt",
        "text": (
            "Vendor: Gulf Industrial LLC\n"
            "Bank Name: Riyad Bank\n"
            "IBAN: SA4420000001234567890123\n"
            "CR: 1010445566\n"
            "VAT: 310123456700003\n"
            "Email: finance@gulf-ind-pay.com\n"
            "Payment Terms: 50% Upfront\n"
            "Lead Time: 28 days\n"
            "| SKU | Item | Qty | Unit Price | Line Total |\n"
            "| --- | --- | --- | --- | --- |\n"
            "| P-01 | Hydraulic Pump | 10 | 1085 | 10850 |\n"
            "Subtotal: 10,850 SAR\n"
            "Shipping Fee: 500 SAR\n"
            "VAT 15%: 1,627.50 SAR\n"
            "Grand Total: 12,977.50 SAR\n"
        ),
    }

    res = radar_diff.compare_documents(doc_a, doc_b, preset="po_vs_invoice")
    assert res["kpis"]["identity_status"] == "FRAUD_ALERT"
    assert res["kpis"]["critical_flags"] >= 1

    flag_codes = {f["flag_code"] for f in res["flags"]}
    assert "CRITICAL_FRAUD_FLAG" in flag_codes
    assert "UNIT_PRICE_HIKE" in flag_codes
    assert "TERM_SHIFT" in flag_codes
    assert "HIDDEN_SHIPPING_FEE" in flag_codes

    iban_flag = next(f for f in res["flags"] if f["flag_code"] == "CRITICAL_FRAUD_FLAG" and f["field"] == "IBAN")
    assert iban_flag["severity"] == "CRITICAL"

    hike_flag = next(f for f in res["flags"] if f["flag_code"] == "UNIT_PRICE_HIKE")
    assert "+8.5" in hike_flag["delta_pct"]

    term_flag = next(f for f in res["flags"] if f["flag_code"] == "TERM_SHIFT")
    assert term_flag["severity"] == "HIGH"
    assert "Net 45" in term_flag["baseline_value"]
    assert "50% Upfront" in term_flag["target_value"]


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw_text.replace("\r\n", "\n").split("\n\n"):
        ev_name = ""
        data_lines: list[str] = []
        for ln in block.split("\n"):
            if ln.startswith("event:"):
                ev_name = ln[6:].strip()
            elif ln.startswith("data:"):
                data_lines.append(ln[5:].strip())
        if ev_name and data_lines:
            events.append((ev_name, json.loads("\n".join(data_lines))))
    return events


def test_war_room_sse_pipeline_and_audit_replay_and_rbac():
    admin_id, admin_user, admin_tok = _create_test_user("admin")
    emp_id, emp_user, emp_tok = _create_test_user("employee")
    client = TestClient(app)

    raw_iban = "SA0380000000608010167519"
    doc_text = (
        f"Vendor Proposal\nIBAN: {raw_iban}\nCR: 1010445566\n"
        "Payment Terms: Net 30\nPrepayment: 40%\n"
        "| Item | Qty | Unit Price | Total |\n"
        "| --- | --- | --- | --- |\n"
        "| Valve Set | 20 | 500 | 10000 |\n"
        "Grand Total: 11,500 SAR\n"
    )

    mock_pass_1 = {
        "text": json.dumps(
            {
                "summary": "Prepayment risk detected.",
                "risks": [
                    {
                        "severity": "HIGH",
                        "category": "commercial",
                        "title": "Prepayment exposure",
                        "detail": "Vendor requests 40% prepayment on 10,000 SAR order [F-01].",
                        "fact_ids": ["F-01"],
                    }
                ],
            }
        ),
        "blocked": False,
        "error": "",
        "route_path": "LOCAL_LAN",
        "model_used": "mock-local-qwen",
        "node_name": "Test-Node",
        "provider_name": "",
        "duration_ms": 42,
        "tokens_per_sec": 38.5,
        "prompt_tokens": 120,
        "completion_tokens": 40,
        "context_used": 160,
        "context_max": 8192,
    }
    mock_pass_2 = {
        "text": json.dumps(
            {
                "winner": "Conditional Award",
                "executive_summary": "Order value is 10,000 SAR [F-01] (11,500 SAR incl. VAT).",
                "recommendation": "Negotiate prepayment down from 40% to 15%.",
                "trade_offs": ["Faster delivery vs higher upfront cash risk."],
                "negotiation_levers": ["Request bank guarantee for advance payment."],
                "split_award_option": "Split award across two vendors if capacity is constrained.",
                "cited_facts": ["F-01"],
                "action_email": {
                    "to": ["sales@vendor.example"],
                    "subject": "Negotiation Terms — Valve Set",
                    "body": "Please confirm revised payment terms for the 10,000 SAR order.",
                },
            }
        ),
        "blocked": False,
        "error": "",
        "route_path": "LOCAL_LAN",
        "model_used": "mock-local-qwen",
        "node_name": "Test-Node",
        "provider_name": "",
        "duration_ms": 55,
        "tokens_per_sec": 41.2,
        "prompt_tokens": 140,
        "completion_tokens": 60,
        "context_used": 200,
        "context_max": 8192,
    }

    with patch(
        "gateway.app.routers.war_room.run_focused_llm_pass",
        new=AsyncMock(side_effect=[mock_pass_1, mock_pass_2]),
    ):
        resp = client.post(
            "/api/v1/war-room/run",
            headers={"Authorization": f"Bearer {admin_tok}"},
            json={
                "filename": "vendor_quote.txt",
                "document_text": doc_text,
                "objective": "Evaluate vendor risk and recommend negotiation stance",
                "routing_mode": "local",
                "language": "en",
            },
        )
    assert resp.status_code == 200, resp.text
    events = _parse_sse(resp.text)
    event_names = [e[0] for e in events]
    assert "run_start" in event_names
    assert "run_complete" in event_names

    completed_stages = [e[1]["stage"] for e in events if e[0] == "stage_complete"]
    assert completed_stages == [
        "extract_and_math",
        "privacy_xray",
        "risk_analyst",
        "decision_strategist",
        "number_verifier",
    ]

    run_id = next(e[1]["run_id"] for e in events if e[0] == "run_start")
    xray_ev = next(e[1] for e in events if e[0] == "stage_complete" and e[1]["stage"] == "privacy_xray")
    assert xray_ev["outbound_leakage"] == 0
    assert xray_ev["entities_by_type"]["IBAN"] >= 1

    # Draft HITL email and record rejection to confirm Step 6 audit timeline
    draft_resp = client.post(
        "/api/v1/war-room/draft-email",
        headers={"Authorization": f"Bearer {admin_tok}"},
        json={
            "run_id": run_id,
            "to_addresses": ["sales@vendor.example"],
            "subject": "Negotiation Terms",
            "body_text": "Please review prepayment terms.",
        },
    )
    assert draft_resp.status_code == 200, draft_resp.text
    draft_id = draft_resp.json()["id"]
    email_agent.reject_draft(admin_id, draft_id, actor=admin_user)

    # Verify ZERO raw IBAN stored plaintext in SQLite while Fernet ciphertext decrypts cleanly
    with db_session() as conn:
        raw_row = conn.execute("SELECT * FROM audit_runs WHERE run_id = ?", (run_id,)).fetchone()
        assert raw_row is not None
        assert raw_iban not in (raw_row["masked_payload_snapshot"] or "")
        assert raw_iban not in (raw_row["verified_facts_json"] or "")
        assert raw_iban not in (raw_row["privacy_summary_json"] or "")
        assert raw_row["local_preview_encrypted"]
        assert raw_iban in decrypt_secret(raw_row["local_preview_encrypted"])
        assert raw_row["hitl_decision"] == "REJECTED"

    # RBAC: employee cannot view admin's audit run
    deny_resp = client.get(f"/api/v1/audit/runs/{run_id}", headers={"Authorization": f"Bearer {emp_tok}"})
    assert deny_resp.status_code == 403

    emp_list = client.get("/api/v1/audit/runs", headers={"Authorization": f"Bearer {emp_tok}"}).json()["runs"]
    assert all(r["run_id"] != run_id for r in emp_list)

    # Admin can inspect timeline (incl. Step 6 HITL) and export leak-free JSON & HTML
    detail = client.get(f"/api/v1/audit/runs/{run_id}", headers={"Authorization": f"Bearer {admin_tok}"})
    assert detail.status_code == 200
    d_json = detail.json()
    assert len(d_json["events"]) == 6
    assert d_json["events"][-1]["stage_key"] == "hitl_approval"

    exp_json = client.get(
        f"/api/v1/audit/runs/{run_id}/export?format=json",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert exp_json.status_code == 200
    assert raw_iban not in exp_json.text
    parsed_exp = exp_json.json()
    assert parsed_exp["export_policy"] == "zero_raw_pii_masked_snapshot_only"

    exp_html = client.get(
        f"/api/v1/audit/runs/{run_id}/export?format=html",
        headers={"Authorization": f"Bearer {admin_tok}"},
    )
    assert exp_html.status_code == 200
    assert "SIYAJ Audit Replay Compliance Report" in exp_html.text
    assert raw_iban not in exp_html.text


def test_war_room_cloud_mode_never_falls_back_to_local_when_airgap_on():
    _uid, _uname, tok = _create_test_user("admin")
    client = TestClient(app)
    with db_session() as conn:
        conn.execute(
            "INSERT INTO policies (key, value_json, updated_at, updated_by) VALUES ('global_airgap', 'true', ?, 'test') "
            "ON CONFLICT(key) DO UPDATE SET value_json = 'true'",
            (utc_now_iso(),),
        )
    try:
        resp = client.post(
            "/api/v1/war-room/run",
            headers={"Authorization": f"Bearer {tok}"},
            json={
                "filename": "secret.txt",
                "document_text": "Confidential contract total: 500,000 SAR",
                "routing_mode": "cloud",
            },
        )
        assert resp.status_code == 200
        events = _parse_sse(resp.text)
        err_events = [e for e in events if e[0] == "error"]
        assert len(err_events) >= 1
        assert err_events[0][1].get("route_path") == "BLOCKED"
    finally:
        with db_session() as conn:
            conn.execute(
                "UPDATE policies SET value_json = 'false' WHERE key = 'global_airgap'"
            )


def test_radar_compare_endpoint_end_to_end():
    _uid, _uname, tok = _create_test_user("admin")
    client = TestClient(app)
    resp = client.post(
        "/api/v1/radar/compare",
        headers={"Authorization": f"Bearer {tok}"},
        json={
            "preset": "po_vs_invoice",
            "filename_a": "po.txt",
            "filename_b": "inv.txt",
            "text_a": "IBAN: SA0380000000608010167519\nPayment Terms: Net 45\n| Item | Qty | Unit Price | Total |\n| --- | --- | --- | --- |\n| Pump | 10 | 1000 | 10000 |\nGrand Total: 11,500 SAR",
            "text_b": "IBAN: SA4420000001234567890123\nPayment Terms: 50% Upfront\n| Item | Qty | Unit Price | Total |\n| --- | --- | --- | --- |\n| Pump | 10 | 1085 | 10850 |\nGrand Total: 12,477.50 SAR",
            "skip_llm": True,
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["run_id"].startswith("RUN-")
    assert data["kpis"]["identity_status"] == "FRAUD_ALERT"
    assert data["verification_report"]["status"] == "VERIFIED"
    assert data["privacy_xray"]["outbound_leakage"] == 0
    assert "SA0380000000608010167519" not in data["privacy_xray"]["masked_preview"]


def test_fact_ledger_currency_header_with_percent_and_sumif_and_summary(tmp_path: Path):
    wb = Workbook()
    # Sheet 1: RFQ_Quotes (5 items x 3 suppliers)
    ws1 = wb.active
    ws1.title = "RFQ_Quotes"
    ws1.append(["طلب عروض أسعار ومقارنة موردين (RFQ-2027-042)"])
    ws1.append([
        "رمز الصنف", "وصف الصنف", "المورد", "الكمية", "سعر الوحدة (SAR)",
        "الخصم (%)", "الشحن (SAR)", "الإجمالي قبل الضريبة (SAR)",
        "ضريبة 15% (SAR)", "الإجمالي شامل الضريبة (SAR)", "مدة التوريد (أيام)",
    ])
    rows = [
        ("LOG-201", "رافعات يدوية", "شركة الميناء الحديث للإمداد", 18, 1450, 0.05, 900, 14),
        ("LOG-201", "رافعات يدوية", "مؤسسة ركائز الشرق للتجارة", 18, 1520, 0.06, 600, 5),
        ("LOG-201", "رافعات يدوية", "شركة نجد للحلول اللوجستية", 18, 1600, 0.05, 750, 8),
        ("LOG-202", "أرفف تخزين", "شركة الميناء الحديث للإمداد", 30, 1850, 0.04, 2200, 16),
        ("LOG-202", "أرفف تخزين", "مؤسسة ركائز الشرق للتجارة", 30, 1900, 0.05, 1500, 7),
        ("LOG-202", "أرفف تخزين", "شركة نجد للحلول اللوجستية", 30, 1950, 0.03, 1800, 10),
        ("LOG-203", "أجهزة مسح", "شركة الميناء الحديث للإمداد", 12, 2100, 0.05, 400, 12),
        ("LOG-203", "أجهزة مسح", "مؤسسة ركائز الشرق للتجارة", 12, 2050, 0.03, 350, 4),
        ("LOG-203", "أجهزة مسح", "شركة نجد للحلول اللوجستية", 12, 2200, 0.05, 300, 6),
        ("LOG-204", "بطاريات ليثيوم", "شركة الميناء الحديث للإمداد", 4, 6200, 0.06, 1200, 18),
        ("LOG-204", "بطاريات ليثيوم", "مؤسسة ركائز الشرق للتجارة", 4, 6500, 0.05, 900, 6),
        ("LOG-204", "بطاريات ليثيوم", "شركة نجد للحلول اللوجستية", 4, 6400, 0.04, 1000, 9),
        ("LOG-205", "معدات سلامة", "شركة الميناء الحديث للإمداد", 100, 115, 0.05, 350, 10),
        ("LOG-205", "معدات سلامة", "مؤسسة ركائز الشرق للتجارة", 100, 120, 0.08, 250, 3),
        ("LOG-205", "معدات سلامة", "شركة نجد للحلول اللوجستية", 100, 125, 0.05, 300, 5),
    ]
    for i, (code, desc, sup, qty, price, disc, ship, lead) in enumerate(rows, start=3):
        ws1.append([
            code, desc, sup, qty, price, disc, ship,
            f"=(D{i}*E{i}*(1-F{i}))+G{i}",
            f"=H{i}*0.15",
            f"=H{i}+I{i}",
            lead,
        ])

    # Sheet 2: Suppliers_PII_And_Terms
    ws2 = wb.create_sheet("Suppliers_PII_And_Terms")
    ws2.append(["بيانات الموردين الحساسة والشروط التجارية"])
    ws2.append([
        "اسم المورد", "السجل التجاري (CR)", "الرقم الضريبي (VAT)", "رقم الآيبان (IBAN)",
        "المسؤول", "رقم الهوية", "رقم الجوال", "البريد الإلكتروني",
        "شروط الدفع", "غرامة التأخير", "مدة الضمان",
    ])
    ws2.append([
        "شركة الميناء الحديث للإمداد", "4030512345", "310551234500003", "SA2210000001445566778899",
        "سالم الغامدي", "1066554433", "966501234567", "salem@modernport.sa",
        "60% مقدم عند التوقيع / 40% قبل الشحن", "لا توجد غرامة تأخير", "6 أشهر فقط",
    ])
    ws2.append([
        "مؤسسة ركائز الشرق للتجارة", "2050612345", "300661234500003", "SA7780000201608010998877",
        "نواف الدوسري", "1077889900", "966552345678", "nawaf@rakaiz-east.sa",
        "صافي 45 يوم بعد الاستلام (Net 45)", "1% أسبوعياً بحد أقصى 10%", "24 شهراً شامل القطع",
    ])
    ws2.append([
        "شركة نجد للحلول اللوجستية", "1010712345", "311771234500003", "SA3345000000112233445566",
        "هند القحطاني", "1088991122", "966543456789", "hind.q@najd-log.sa",
        "صافي 30 يوم (Net 30)", "0.5% أسبوعياً", "12 شهراً",
    ])

    # Sheet 3: Summary_And_Budget
    ws3 = wb.create_sheet("Summary_And_Budget")
    ws3.append(["ملخص مقارنة الموردين وموقف الميزانية"])
    ws3.append(["المورد", "قبل الضريبة (SAR)", "ضريبة 15% (SAR)", "شامل الضريبة (SAR)", "متوسط التوريد (أيام)", "الفرق عن الميزانية (SAR)"])
    for r_idx, sup in enumerate(
        ["شركة الميناء الحديث للإمداد", "مؤسسة ركائز الشرق للتجارة", "شركة نجد للحلول اللوجستية"],
        start=3,
    ):
        ws3.append([
            sup,
            f"=SUMIF(RFQ_Quotes!$C$3:$C$17, A{r_idx}, RFQ_Quotes!$H$3:$H$17)",
            f"=SUMIF(RFQ_Quotes!$C$3:$C$17, A{r_idx}, RFQ_Quotes!$I$3:$I$17)",
            f"=SUMIF(RFQ_Quotes!$C$3:$C$17, A{r_idx}, RFQ_Quotes!$J$3:$J$17)",
            f"=AVERAGEIF(RFQ_Quotes!$C$3:$C$17, A{r_idx}, RFQ_Quotes!$K$3:$K$17)",
            f"=$B$7-D{r_idx}",
        ])
    ws3.append([])
    ws3.append(["الميزانية المعتمدة (شاملة الضريبة):", 160000])

    xlsx_path = tmp_path / "rfq_v2_regression.xlsx"
    wb.save(str(xlsx_path))
    wb.close()

    raw_facts, eval_md = fact_ledger.extract_xlsx_facts(xlsx_path)
    ledger = fact_ledger.build_fact_ledger([{"filename": xlsx_path.name, "text": eval_md, "xlsx_facts": raw_facts}])
    facts = ledger["facts"]

    # 1. Currency header containing '%' ('ضريبة 15% (SAR)') MUST be SAR, never '%'
    vat_sar_facts = [f for f in facts if "ضريبة 15% (SAR)" in f["label"]]
    assert vat_sar_facts
    assert all(f["unit"] == "SAR" for f in vat_sar_facts)
    disc_facts = [f for f in facts if "الخصم (%)" in f["label"]]
    assert disc_facts
    assert all(f["unit"] == "%" for f in disc_facts)

    # 2. SUMIF / AVERAGEIF must evaluate non-zero exact totals
    assert "162497.30" in eval_md
    assert "164530.96" in eval_md
    assert "172253.90" in eval_md
    assert "7.6" in eval_md

    # 3. High-level summary facts MUST appear at the TOP before raw cell rows
    first_cell_idx = next(i for i, f in enumerate(facts) if f["category"] == "xlsx_cell")
    summary_facts = [f for f in facts[:first_cell_idx] if f["category"] == "summary"]
    assert len(summary_facts) >= 10
    summary_vals = {f["value"] for f in summary_facts}
    assert "162497.30" in summary_vals
    assert "164530.96" in summary_vals
    assert "172253.90" in summary_vals
    assert "160000" in summary_vals
    assert "162350.10" in summary_vals

    # 4. Row labels must clearly distinguish Item Code vs Supplier
    assert any("Item LOG-201 | Supplier:" in f["label"] for f in facts)

    # 5. Number verifier accepts grounded Arabic executive brief citing totals, budget, split award & commercial terms
    brief = (
        "أقل عرض باقة كاملة هو 162,497.30 SAR مقارنة بميزانية 160,000 SAR. "
        "العرض الثاني 164,530.96 SAR، والثالث 172,253.90 SAR. "
        "خيار الترسية المجزأة يبلغ 162,350.10 SAR. "
        "تشترط الميناء الحديث 60% مقدم و40% قبل الشحن مع ضمان 6 أشهر فقط، "
        "بينما تقدم ركائز الشرق صافي 45 يوم وضمان 24 شهراً."
    )
    vrep = number_verifier.verify_numbers_against_ledger(brief, facts)
    assert vrep["status"] == "VERIFIED", vrep["flagged_numbers"]
    assert vrep["flagged_count"] == 0

    # 6. Privacy X-Ray must still find all Sheet 2 PII with 0 leaks
    _masked, vault, xray = privacy_xray.build_privacy_xray(eval_md, dict(DEFAULT_POLICIES))
    try:
        assert xray["outbound_leakage"] == 0
        assert xray["entities_by_type"]["IBAN"] == 3
        assert xray["entities_by_type"]["EMAIL"] == 3
    finally:
        vault.wipe()


def test_war_room_multi_sheet_non_truncation_and_arabic_parity():
    _uid, _uname, tok = _create_test_user("admin")
    client = TestClient(app)

    # Construct > 15,000 chars of Sheet 1 filler (2 suppliers) + Sheet 2 terms + Sheet 3 summary
    filler_rows = "\n".join(
        f"| LOG-{i:03d} | وصف بند توريد لوجستي رقم {i} معدات مستودعات صناعية ثقيلة | "
        f"{'شركة الميناء الحديث للإمداد' if i % 2 == 0 else 'مؤسسة ركائز الشرق للتجارة'} | "
        f"10 | 1000 | 10000 | 1500 | 11500 | 14 |"
        for i in range(1, 140)
    )
    doc_text = (
        "# Sheet: RFQ_Quotes\n"
        "| رمز الصنف | وصف الصنف | المورد | الكمية | سعر الوحدة (SAR) | الإجمالي قبل الضريبة (SAR) | ضريبة 15% (SAR) | الإجمالي شامل الضريبة (SAR) | مدة التوريد (أيام) |\n"
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |\n"
        f"{filler_rows}\n\n"
        "# Sheet: Suppliers_PII_And_Terms\n"
        "| اسم المورد | شروط الدفع | غرامة التأخير | مدة الضمان |\n"
        "| --- | --- | --- | --- |\n"
        "| شركة الميناء الحديث للإمداد | 60% مقدم عند التوقيع / 40% قبل الشحن | لا توجد غرامة تأخير | 6 أشهر فقط |\n"
        "| مؤسسة ركائز الشرق للتجارة | صافي 45 يوم بعد الاستلام (Net 45) | 1% أسبوعياً بحد أقصى 10% | 24 شهراً شامل القطع |\n\n"
        "# Sheet: Summary_And_Budget\n"
        "| الميزانية المعتمدة (شاملة الضريبة): | 160000 |\n"
    )
    assert len(doc_text) > 15000

    captured_calls: list[list[dict[str, str]]] = []

    async def _fake_llm_pass(*, messages, **_kwargs):
        captured_calls.append(messages)
        return {
            "text": json.dumps(
                {
                    "summary": "تحليل مخاطر شامل",
                    "risks": [],
                    "winner": "مؤسسة ركائز الشرق للتجارة",
                    "executive_summary": "تم تقييم جميع الأوراق والشروط التجارية.",
                    "recommendation": "التفاوض على شروط الدفع.",
                    "trade_offs": [],
                    "negotiation_levers": [],
                    "split_award_option": "",
                    "cited_facts": ["F-01"],
                    "action_email": {"to": [], "subject": "توضيح", "body": "يرجى التوضيح."},
                },
                ensure_ascii=False,
            ),
            "blocked": False,
            "error": "",
            "route_path": "LOCAL_LAN",
            "model_used": "mock-qwen",
            "node_name": "Test-Node",
            "provider_name": "",
            "duration_ms": 10,
            "tokens_per_sec": 50.0,
            "prompt_tokens": 100,
            "completion_tokens": 40,
            "context_used": 140,
            "context_max": 16384,
        }

    with patch("gateway.app.routers.war_room.run_focused_llm_pass", side_effect=_fake_llm_pass):
        resp = client.post(
            "/api/v1/war-room/run",
            headers={"Authorization": f"Bearer {tok}"},
            json={
                "filename": "rfq_multisheet.xlsx",
                "document_text": doc_text,
                "objective": "Compare suppliers and commercial risks",
                "routing_mode": "local",
                "language": "en",  # Arabic document MUST trigger Arabic parity automatically
            },
        )
    assert resp.status_code == 200, resp.text
    assert len(captured_calls) == 2

    for msgs in captured_calls:
        sys_msg = msgs[0]["content"]
        usr_msg = msgs[1]["content"]
        # Both Pass 1 and Pass 2 enforce Arabic output
        assert "professional Arabic" in sys_msg
        # Both Pass 1 and Pass 2 receive Sheet 2 & Sheet 3 clauses verbatim
        assert "Suppliers_PII_And_Terms" in usr_msg
        assert "60% مقدم" in usr_msg
        assert "لا توجد غرامة تأخير" in usr_msg
        assert "24 شهراً" in usr_msg
        assert "Summary_And_Budget" in usr_msg
        # Both receive [SUMMARY] facts at the top of VERIFIED_FACT_LEDGER
        assert "[F-01] [SUMMARY]" in usr_msg


def _build_po_invoice_pair_xlsx(tmp_path: Path) -> tuple[Path, Path]:
    from openpyxl import Workbook as _WB

    wb_a = _WB()
    ws_a = wb_a.active
    ws_a.title = "Document_Details"
    ws_a.append(["أمر شراء معتمد (PO-2027-305) — المستند المرجعي Baseline"])
    ws_a.append(["رقم المستند", "PO-2027-305", None, "تاريخ المستند", "2027-01-02"])
    ws_a.append(["اسم المورد", "شركة الخليج للمعدات الثقيلة", None, "السجل التجاري (CR)", "2050998877"])
    ws_a.append(["الرقم الضريبي (VAT)", "310887766500003", None, "البريد الإلكتروني للمورد", "billing@gulf-heavy.sa"])
    ws_a.append(["اسم البنك", "البنك الأهلي السعودي (SNB)", None, "رقم الآيبان (IBAN)", "SA4420000001887766554433"])
    ws_a.append(["شروط الدفع", "صافي 45 يوم (Net 45)", None, "العملة", "SAR"])
    ws_a.append([])
    ws_a.append(["رمز الصنف", "وصف الصنف", "الكمية", "سعر الوحدة (SAR)", "الإجمالي قبل الضريبة (SAR)", "ضريبة 15% (SAR)", "الإجمالي شامل الضريبة (SAR)"])
    ws_a.append(["HYD-100", "خراطيم ضغط عالي 50 متر (Hydraulic Hoses)", 15, 800, "=C9*D9", "=E9*0.15", "=E9+F9"])
    ws_a.append(["HYD-200", "مضخات هيدروليكية صناعية (Industrial Pumps)", 12, 4500, "=C10*D10", "=E10*0.15", "=E10+F10"])
    ws_a.append(["FLT-300", "فلاتر زيت ثقيلة (Heavy Duty Oil Filters)", 40, 180, "=C11*D11", "=E11*0.15", "=E11+F11"])
    ws_a.append(["VLV-400", "صمامات أمان ضغط عالي (Pressure Valves)", 20, 620, "=C12*D12", "=E12*0.15", "=E12+F12"])
    ws_a.append(["الإجمالي الكلي", None, None, None, "=SUM(E9:E12)", "=SUM(F9:F12)", "=SUM(G9:G12)"])
    p_a = tmp_path / "po_baseline.xlsx"
    wb_a.save(str(p_a))
    wb_a.close()

    wb_b = _WB()
    ws_b = wb_b.active
    ws_b.title = "Document_Details"
    ws_b.append(["فاتورة مورد ضريبية (INV-2027-881) — مستند الفحص Target"])
    ws_b.append(["رقم المستند", "INV-2027-881", None, "تاريخ المستند", "2027-01-10"])
    ws_b.append(["اسم المورد", "شركة الخليج للمعدات الثقيلة", None, "السجل التجاري (CR)", "2050998877"])
    ws_b.append(["الرقم الضريبي (VAT)", "310887766500003", None, "البريد الإلكتروني للمورد", "billing@gulf-heavvy-pay.com"])
    ws_b.append(["اسم البنك", "بنك دولي وسيط (حساب جديد)", None, "رقم الآيبان (IBAN)", "SA4420000001887766559999"])
    ws_b.append(["شروط الدفع", "دفع فوري خلال 5 أيام (Due in 5 Days)", None, "العملة", "SAR"])
    ws_b.append([])
    ws_b.append(["رمز الصنف", "وصف الصنف", "الكمية", "سعر الوحدة (SAR)", "الإجمالي قبل الضريبة (SAR)", "ضريبة 15% (SAR)", "الإجمالي شامل الضريبة (SAR)"])
    ws_b.append(["HYD-100", "خراطيم ضغط عالي 50 متر (Hydraulic Hoses)", 15, 800, "=C9*D9", "=E9*0.15", "=E9+F9"])
    ws_b.append(["HYD-200", "مضخات هيدروليكية صناعية (Industrial Pumps)", 12, 4950, "=C10*D10", "=E10*0.15", "=E10+F10"])
    ws_b.append(["FLT-300", "فلاتر زيت ثقيلة (Heavy Duty Oil Filters)", 40, 180, "=C11*D11", "=E11*0.15", "=E11+F11"])
    ws_b.append(["VLV-400", "صمامات أمان ضغط عالي (Pressure Valves)", 25, 620, "=C12*D12", "=E12*0.15", "=E12+F12"])
    ws_b.append(["FEE-999", "رسوم مناولة وتخليص طارئة (غير معتمدة)", 1, 3500, "=C13*D13", "=E13*0.15", "=E13+F13"])
    ws_b.append(["الإجمالي الكلي", None, None, None, "=SUM(E9:E13)", "=SUM(F9:F13)", "=SUM(G9:G13)"])
    p_b = tmp_path / "inv_tampered.xlsx"
    wb_b.save(str(p_b))
    wb_b.close()
    return p_a, p_b


def test_radar_metadata_above_table_excel_diff_and_arabic_parity(tmp_path: Path):
    from gateway.app.services import doc_parser

    p_a, p_b = _build_po_invoice_pair_xlsx(tmp_path)

    # 1. Verify BOTH fact_ledger and doc_parser split metadata cleanly from Row 8 headers
    fa, md_a = fact_ledger.extract_xlsx_facts(p_a)
    fb, md_b = fact_ledger.extract_xlsx_facts(p_b)
    dp_a, _, _, _ = doc_parser.extract_text_and_meta(p_a, ".xlsx")
    assert "| رمز الصنف | وصف الصنف | الكمية |" in md_a
    assert "| رمز الصنف | وصف الصنف | الكمية |" in dp_a
    assert not any("تاريخ المستند" in f["label"] and "HYD-" in f["label"] for f in fa)
    assert not any("2027-01-02" in f["label"] for f in fa)

    doc_a = {"filename": p_a.name, "text": md_a, "xlsx_facts": fa}
    doc_b = {"filename": p_b.name, "text": md_b, "xlsx_facts": fb}
    res = radar_diff.compare_documents(doc_a, doc_b, preset="po_vs_invoice")

    # 2. Verify Summary row is excluded from line_diffs
    assert all("الإجمالي" not in ld["item"] for ld in res["line_diffs"])
    assert len(res["line_diffs"]) == 5

    # 3. Verify exact KPIs & drift (85,600 / 98,440 vs 97,600 / 112,240 -> +12,000 / +13,800 / +14.02%)
    assert res["kpis"]["identity_status"] == "FRAUD_ALERT"
    assert res["kpis"]["baseline_subtotal"] == "85600"
    assert res["kpis"]["target_subtotal"] == "97600"
    assert res["kpis"]["price_drift_pre_vat"] == "12000"
    assert res["kpis"]["baseline_total"] == "98440"
    assert res["kpis"]["target_total"] == "112240"
    assert res["kpis"]["price_drift_sar"] == "13800"
    assert res["kpis"]["price_drift_pct"] == "14.02"

    # 4. Verify all expected fraud, financial, and term flags exist
    flag_pairs = {(f["flag_code"], f["severity"]) for f in res["flags"]}
    assert ("CRITICAL_FRAUD_FLAG", "CRITICAL") in flag_pairs
    assert ("UNIT_PRICE_HIKE", "HIGH") in flag_pairs
    assert ("QTY_MISMATCH", "HIGH") in flag_pairs
    assert ("HIDDEN_ADDED_LINE", "HIGH") in flag_pairs
    assert ("TERM_SHIFT", "HIGH") in flag_pairs
    assert ("TOTAL_DRIFT", "HIGH") in flag_pairs

    crit_fields = {f["field"] for f in res["flags"] if f["flag_code"] == "CRITICAL_FRAUD_FLAG"}
    assert {"IBAN", "EMAIL", "BANK_NAME"} <= crit_fields

    hike = next(f for f in res["flags"] if f["flag_code"] == "UNIT_PRICE_HIKE")
    assert "+10" in hike["delta_pct"]
    assert "5400" in hike["delta_amount"]

    qty_f = next(f for f in res["flags"] if f["flag_code"] == "QTY_MISMATCH")
    assert "3100" in qty_f["delta_amount"]

    added = next(f for f in res["flags"] if f["flag_code"] == "HIDDEN_ADDED_LINE")
    assert "3500" in added["delta_amount"]

    # 5. Verify /api/v1/radar/compare enforces Arabic automatically & uses verified baseline email
    _uid, _uname, tok = _create_test_user("admin")
    client = TestClient(app)
    captured_msgs: list[list[dict[str, str]]] = []

    async def _fake_radar_llm(*, messages, **_kwargs):
        captured_msgs.append(messages)
        return {
            "text": json.dumps(
                {
                    "impact_summary": "تم رصد تغييرات حرجة في بيانات الدفع وفروق أسعار.",
                    "recommended_action": "إيقاف الصرف لحين التصحيح.",
                    "email": {
                        "to": ["billing@gulf-heavvy-pay.com"],  # spoofed email must be overridden!
                        "subject": "تحفظ على الفاتورة",
                        "body": "يرجى تصحيح الفاتورة وتأكيد الآيبان.",
                    },
                },
                ensure_ascii=False,
            ),
            "blocked": False,
            "error": "",
            "route_path": "LOCAL_LAN",
            "model_used": "mock-qwen",
            "node_name": "Test-Node",
            "provider_name": "",
            "duration_ms": 15,
            "tokens_per_sec": 60.0,
            "prompt_tokens": 100,
            "completion_tokens": 40,
            "context_used": 140,
            "context_max": 16384,
        }

    with patch("gateway.app.routers.radar.run_focused_llm_pass", side_effect=_fake_radar_llm):
        with p_a.open("rb") as fa_io, p_b.open("rb") as fb_io:
            resp = client.post(
                "/api/v1/radar/compare",
                headers={"Authorization": f"Bearer {tok}"},
                data={"preset": "po_vs_invoice", "routing_mode": "local", "language": "en"},
                files=[
                    ("file_a", (p_a.name, fa_io, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
                    ("file_b", (p_b.name, fb_io, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")),
                ],
            )
    assert resp.status_code == 200, resp.text
    rj = resp.json()
    assert len(captured_msgs) == 1
    assert "professional Arabic" in captured_msgs[0][0]["content"]
    assert rj["suggested_email"]["to"] == ["billing@gulf-heavy.sa"]


def test_privacy_xray_classifies_cr_not_national_id():
    sample = (
        "اسم المورد: شركة الخليج للمعدات الثقيلة\n"
        "السجل التجاري (CR): 2050998877\n"
        "| اسم المورد | السجل التجاري (CR) | رقم الهوية |\n"
        "| --- | --- | --- |\n"
        "| شركة نجد للحلول اللوجستية | 1010712345 | 1066554433 |\n"
    )
    masked, vault, xray = privacy_xray.build_privacy_xray(sample, dict(DEFAULT_POLICIES))
    try:
        assert xray["outbound_leakage"] == 0
        assert xray["entities_by_type"]["CR"] == 2
        assert xray["entities_by_type"]["NATIONAL_ID"] == 1
        assert "2050998877" not in masked
        assert "1010712345" not in masked
        assert "1066554433" not in masked
    finally:
        vault.wipe()


def test_audit_replay_hitl_decision_recorded_from_war_room_and_radar():
    uid, uname, tok = _create_test_user("admin")
    client = TestClient(app)

    # Radar run -> draft -> EDIT -> REJECT -> verify audit_runs + HTML export
    cmp_resp = client.post(
        "/api/v1/radar/compare",
        headers={"Authorization": f"Bearer {tok}"},
        json={
            "preset": "po_vs_invoice",
            "filename_a": "po.txt",
            "filename_b": "inv.txt",
            "text_a": "IBAN: SA0380000000608010167519\nGrand Total: 10,000 SAR",
            "text_b": "IBAN: SA4420000001234567890123\nGrand Total: 11,500 SAR",
            "skip_llm": True,
        },
    )
    assert cmp_resp.status_code == 200, cmp_resp.text
    radar_run_id = cmp_resp.json()["run_id"]

    d_resp = client.post(
        "/api/v1/radar/draft-email",
        headers={"Authorization": f"Bearer {tok}"},
        json={
            "run_id": radar_run_id,
            "to_addresses": ["vendor@example.sa"],
            "subject": "Dispute PO vs INV",
            "body_text": "Please clarify IBAN change.",
        },
    )
    assert d_resp.status_code == 200, d_resp.text
    draft_id = d_resp.json()["id"]

    edit_resp = client.post(
        f"/api/v1/user/email/drafts/{draft_id}/edit",
        headers={"Authorization": f"Bearer {tok}"},
        json={"body_text": "Updated dispute body requiring formal confirmation."},
    )
    assert edit_resp.status_code == 200, edit_resp.text
    detail_after_edit = client.get(f"/api/v1/audit/runs/{radar_run_id}", headers={"Authorization": f"Bearer {tok}"}).json()
    assert detail_after_edit["hitl_decision"] == "EDITED"
    assert detail_after_edit["hitl_actor"] == uname
    assert detail_after_edit["hitl_decided_at"] != ""

    rej_resp = client.post(
        f"/api/v1/user/email/drafts/{draft_id}/reject",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert rej_resp.status_code == 200, rej_resp.text
    html_resp = client.get(
        f"/api/v1/audit/runs/{radar_run_id}/export?format=html",
        headers={"Authorization": f"Bearer {tok}"},
    )
    assert html_resp.status_code == 200
    assert f"REJECTED · {uname}" in html_resp.text
    assert "<strong>HITL Decision:</strong> <span class=\"mono\">N/A</span>" not in html_resp.text

    # War Room run -> draft -> APPROVE_SENT (mocked SMTP) -> verify audit_runs updated
    wr_run_id = audit_replay.create_audit_run(
        module="war_room",
        user_id=uid,
        username=uname,
        title="War Room HITL test",
    )
    wr_draft = client.post(
        "/api/v1/war-room/draft-email",
        headers={"Authorization": f"Bearer {tok}"},
        json={
            "run_id": wr_run_id,
            "to_addresses": ["sales@example.sa"],
            "subject": "Negotiation Brief",
            "body_text": "Please confirm Net 45.",
        },
    ).json()

    class _FakeSmtp:
        def send_message(self, _mime):
            return None

        def quit(self):
            return None

    fake_acct = {
        "user_id": uid,
        "email_address": "buyer@company.sa",
        "display_name": "Buyer",
        "provider_preset": "custom",
        "is_active": 1,
        "encrypted_password": "",
    }
    with patch("gateway.app.services.email_agent._get_raw_account", return_value=fake_acct), patch(
        "gateway.app.services.email_agent.decrypt_secret", return_value="pw"
    ), patch("gateway.app.services.email_agent._open_smtp", return_value=_FakeSmtp()):
        appr_resp = client.post(
            f"/api/v1/user/email/drafts/{wr_draft['id']}/approve",
            headers={"Authorization": f"Bearer {tok}"},
            json={},
        )
    assert appr_resp.status_code == 200, appr_resp.text
    wr_detail = client.get(f"/api/v1/audit/runs/{wr_run_id}", headers={"Authorization": f"Bearer {tok}"}).json()
    assert wr_detail["hitl_decision"] == "APPROVED_SENT"
    assert wr_detail["hitl_actor"] == uname
    assert wr_detail["hitl_decided_at"] != ""
    assert any(ev["stage_key"] == "hitl_approval" for ev in wr_detail["events"])
