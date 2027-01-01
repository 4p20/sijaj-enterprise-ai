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
