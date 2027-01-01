from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from gateway.app.db import db_session, load_all_policies
from gateway.app.routers.war_room import _resolve_effective_language
from gateway.app.security import get_current_user
from gateway.app.services import audit_replay, email_agent, fact_ledger, number_verifier, privacy_xray, radar_diff
from gateway.app.services.inference_bridge import extract_json_object, run_focused_llm_pass
from gateway.app.services.pii_engine import RedactionVault

router = APIRouter(prefix="/api/v1/radar", tags=["radar"])


class RadarDraftEmailRequest(BaseModel):
    run_id: str = ""
    to_addresses: list[str] = Field(default_factory=list)
    cc_addresses: list[str] = Field(default_factory=list)
    subject: str = Field(min_length=1, max_length=240)
    body_text: str = Field(min_length=1, max_length=20000)


@router.post("/compare")
async def compare_radar_documents(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    t_total = time.perf_counter()
    content_type = (request.headers.get("content-type") or "").lower()
    doc_a: dict[str, Any] | None = None
    doc_b: dict[str, Any] | None = None
    preset = "po_vs_invoice"
    routing_mode = "local"
    model_slug = ""
    preferred_node_id: str | None = None
    language = "en"
    skip_llm = False

    if "multipart/form-data" in content_type:
        form = await request.form()
        preset = str(form.get("preset") or "po_vs_invoice").strip()
        routing_mode = str(form.get("routing_mode") or "local").lower().strip()
        model_slug = str(form.get("model_slug") or "").strip()
        preferred_node_id = str(form.get("preferred_node_id") or "").strip() or None
        language = str(form.get("language") or "en").lower().strip()
        skip_llm = str(form.get("skip_llm") or "").lower() in ("1", "true", "yes")
        fa = form.get("file_a")
        fb = form.get("file_b")
        if fa is not None and hasattr(fa, "filename") and hasattr(fa, "read"):
            doc_a = await fact_ledger.parse_upload_to_doc_descriptor(fa)
        if fb is not None and hasattr(fb, "filename") and hasattr(fb, "read"):
            doc_b = await fact_ledger.parse_upload_to_doc_descriptor(fb)
        ta = str(form.get("text_a") or "").strip()
        tb = str(form.get("text_b") or "").strip()
        if doc_a is None and ta:
            doc_a = {"filename": str(form.get("filename_a") or "baseline_a.txt"), "size_bytes": len(ta.encode("utf-8")), "text": ta, "xlsx_facts": []}
        if doc_b is None and tb:
            doc_b = {"filename": str(form.get("filename_b") or "target_b.txt"), "size_bytes": len(tb.encode("utf-8")), "text": tb, "xlsx_facts": []}
    else:
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON request body.") from exc
        preset = str(body.get("preset") or "po_vs_invoice").strip()
        routing_mode = str(body.get("routing_mode") or "local").lower().strip()
        model_slug = str(body.get("model_slug") or "").strip()
        preferred_node_id = str(body.get("preferred_node_id") or "").strip() or None
        language = str(body.get("language") or "en").lower().strip()
        skip_llm = bool(body.get("skip_llm", False))
        ta = str(body.get("text_a") or "").strip()
        tb = str(body.get("text_b") or "").strip()
        if ta:
            doc_a = {"filename": str(body.get("filename_a") or "baseline_a.txt"), "size_bytes": len(ta.encode("utf-8")), "text": ta, "xlsx_facts": []}
        if tb:
            doc_b = {"filename": str(body.get("filename_b") or "target_b.txt"), "size_bytes": len(tb.encode("utf-8")), "text": tb, "xlsx_facts": []}

    if routing_mode not in ("local", "cloud", "auto"):
        routing_mode = "local"
    if not doc_a or not doc_b:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Both Baseline Document A and Comparison Document B are required.",
        )

    with db_session() as conn:
        policies = load_all_policies(conn)

    run_id = audit_replay.create_audit_run(
        module="radar",
        user_id=user["id"],
        username=user["username"],
        title=f"Radar: {doc_a['filename']} vs {doc_b['filename']}",
        routing_mode=routing_mode,
        route_path="LOCAL_LAN" if routing_mode == "local" else "MASKED_CLOUD_PROXY",
        model_used=model_slug,
    )

    vault = RedactionVault()
    try:
        # 1. Deterministic Python Diff (Zero Hallucination)
        t1 = time.perf_counter()
        diff_res = await asyncio.to_thread(radar_diff.compare_documents, doc_a, doc_b, preset=preset)
        d1 = int((time.perf_counter() - t1) * 1000)

        audit_replay.append_audit_event(
            run_id=run_id,
            step_order=1,
            stage_key="deterministic_diff",
            stage_title="Deterministic 2-File Diff & Fraud Check",
            status_val="flagged" if diff_res["kpis"]["critical_flags"] > 0 else "ok",
            duration_ms=d1,
            payload_safe={
                "kpis": diff_res["kpis"],
                "flag_count": len(diff_res["flags"]),
                "line_diff_count": len(diff_res["line_diffs"]),
            },
        )

        # 2. Privacy X-Ray Diff
        raw_combined = (
            f"=== BASELINE ({doc_a['filename']}) ===\n{doc_a['text']}\n\n"
            f"=== TARGET ({doc_b['filename']}) ===\n{doc_b['text']}"
        )
        t2 = time.perf_counter()
        masked_combined, vault, xray_data = await asyncio.to_thread(
            privacy_xray.build_privacy_xray, raw_combined, policies, vault=vault
        )
        d2 = int((time.perf_counter() - t2) * 1000)
        audit_replay.append_audit_event(
            run_id=run_id,
            step_order=2,
            stage_key="privacy_xray",
            stage_title="Privacy X-Ray Masking",
            status_val="masked" if xray_data["total_entities_masked"] > 0 else "ok",
            duration_ms=d2,
            payload_safe={
                "entities_by_type": xray_data["entities_by_type"],
                "total_entities_masked": xray_data["total_entities_masked"],
                "outbound_leakage": 0,
            },
            local_sensitive={"original_preview": xray_data.get("original_preview", "")},
        )

        # 3. Single focused LLM risk summary & vendor clarification draft
        effective_language = _resolve_effective_language(language, "", raw_combined)
        baseline_emails = [str(x).strip() for x in (diff_res.get("baseline_emails") or []) if str(x).strip()]
        default_subj = (
            f"إشعار تحفظ وطلب تصحيح — {doc_a['filename']} مقابل {doc_b['filename']}"
            if effective_language == "ar"
            else f"Dispute / Clarification — {doc_a['filename']} vs {doc_b['filename']}"
        )
        llm_summary = ""
        suggested_email: dict[str, Any] = {
            "to": baseline_emails[:3],
            "subject": default_subj,
            "body": "",
        }
        llm_error = ""
        llm_blocked = False
        used_route = "LOCAL_LAN" if routing_mode == "local" else "MASKED_CLOUD_PROXY"
        used_model = model_slug
        llm_ms = 0
        llm_tps = 0.0

        flags_brief = [
            {
                "id": fl["id"],
                "severity": fl["severity"],
                "code": fl["flag_code"],
                "field": fl["field"],
                "baseline": fl["baseline_value"],
                "target": fl["target_value"],
                "delta": fl["delta_amount"],
                "delta_pct": fl["delta_pct"],
            }
            for fl in diff_res["flags"]
        ]

        if not skip_llm and diff_res["flags"]:
            lang_hint = "Arabic" if effective_language == "ar" else "English"
            lang_rule = (
                "LANGUAGE REQUIREMENT: Write ALL human-readable JSON string values (impact_summary, recommended_action, "
                "email.subject, email.body) in clear, professional Arabic. Keep JSON keys, currency codes (SAR), "
                "and exact numbers/deltas verbatim."
                if effective_language == "ar"
                else "Write ALL human-readable JSON string values in clear, executive English."
            )
            sys_prompt = (
                "You are SIYAJ Red-Flag Radar Procurement Auditor. Explain ONLY the business impact of the deterministic "
                "Python flags provided below, and draft a concise vendor clarification/dispute email. "
                "Address the dispute email strictly to the verified Baseline email (NEVER to a flagged/spoofed target email). "
                "NEVER invent extra numbers or alter any delta/percentage. "
                f"{lang_rule} "
                f"Respond in {lang_hint} as VALID JSON:\n"
                '{"impact_summary": "...", "recommended_action": "...", '
                '"email": {"to": [], "subject": "...", "body": "..."}}'
            )
            user_prompt = (
                f"PRESET: {preset}\n"
                f"FILES: {doc_a['filename']} vs {doc_b['filename']}\n"
                f"VERIFIED_BASELINE_EMAILS: {json.dumps(baseline_emails, ensure_ascii=False)}\n"
                f"KPIS: {json.dumps(diff_res['kpis'], ensure_ascii=False)}\n"
                f"DETERMINISTIC_FLAGS:\n{json.dumps(flags_brief, ensure_ascii=False)}"
            )
            llm_res = await run_focused_llm_pass(
                messages=[{"role": "system", "content": sys_prompt}, {"role": "user", "content": user_prompt}],
                routing_mode=routing_mode,
                policies=policies,
                model_slug=model_slug,
                preferred_node_id=preferred_node_id,
                vault=vault if routing_mode == "cloud" else None,
                temperature=0.15,
            )
            used_route = llm_res["route_path"]
            used_model = llm_res["model_used"] or used_model
            llm_ms = llm_res["duration_ms"]
            llm_tps = llm_res["tokens_per_sec"]
            llm_error = llm_res["error"]
            llm_blocked = bool(llm_res["blocked"])
            if llm_res["text"] and not llm_blocked:
                parsed = extract_json_object(llm_res["text"])
                if parsed:
                    llm_summary = str(parsed.get("impact_summary") or llm_res["text"]).strip()
                    if parsed.get("recommended_action"):
                        llm_summary = f"{llm_summary}\n\n{str(parsed['recommended_action']).strip()}".strip()
                    if isinstance(parsed.get("email"), dict):
                        em = parsed["email"]
                        to_v = em.get("to") or []
                        if isinstance(to_v, str):
                            to_v = [to_v]
                        clean_to = [str(x).strip() for x in to_v if str(x).strip()]
                        # Always prefer verified baseline email if identity fraud flagged EMAIL mismatch
                        has_email_fraud = any(
                            fl["flag_code"] == "CRITICAL_FRAUD_FLAG" and fl["field"] == "EMAIL"
                            for fl in diff_res["flags"]
                        )
                        if has_email_fraud and baseline_emails:
                            clean_to = baseline_emails[:3]
                        elif not clean_to:
                            clean_to = baseline_emails[:3]
                        suggested_email = {
                            "to": clean_to,
                            "subject": str(em.get("subject") or suggested_email["subject"]),
                            "body": str(em.get("body") or ""),
                        }
                else:
                    llm_summary = llm_res["text"].strip()[:2500]
        elif not diff_res["flags"]:
            llm_summary = (
                "No anomalies, identity changes, price hikes, or commercial term shifts were detected between the two documents."
                if effective_language != "ar"
                else "لم يتم رصد أي مخالفات أو تغييرات في الآيبان أو الأسعار أو الشروط التجارية بين المستندين."
            )

        # Fallback vendor clarification body purely from deterministic Python flags if LLM skipped/unavailable
        if not suggested_email.get("body") and diff_res["flags"]:
            bullet_lines = [
                f"- [{fl['severity']}] {fl['title']}: {fl['baseline_value']} → {fl['target_value']} {fl['delta_amount']}".strip()
                for fl in diff_res["flags"][:12]
            ]
            if effective_language == "ar":
                suggested_email["body"] = (
                    "تحية طيبة،\n\nأثناء المطابقة الآلية بين أمر الشراء والفاتورة تم رصد الفروقات والملاحظات التالية التي تتطلب التوضيح والتصحيح قبل الاعتماد أو الصرف:\n\n"
                    + "\n".join(bullet_lines)
                    + "\n\nيرجى مراجعة البنود أعلاه وتزويدنا بالمستند المصحح وتأكيد البيانات البنكية عبر القناة الرسمية.\n"
                )
            else:
                suggested_email["body"] = (
                    "Hello,\n\nDuring our automated PO/Invoice audit we identified the following discrepancies requiring clarification before approval:\n\n"
                    + "\n".join(bullet_lines)
                    + "\n\nPlease confirm and reissue the corrected document.\n"
                )
        if not llm_summary and diff_res["flags"]:
            if effective_language == "ar":
                llm_summary = (
                    f"تم رصد {diff_res['kpis']['critical_flags']} مخالفة حرجة، "
                    f"{diff_res['kpis']['high_flags']} مخالفة مرتفعة، "
                    f"{diff_res['kpis'].get('medium_flags', 0)} متوسطة، "
                    f"و{diff_res['kpis']['info_flags']} ملاحظة معلوماتية بين {doc_a['filename']} و{doc_b['filename']}."
                )
            else:
                llm_summary = (
                    f"Detected {diff_res['kpis']['critical_flags']} critical, {diff_res['kpis']['high_flags']} high, "
                    f"and {diff_res['kpis']['info_flags']} informational variances between {doc_a['filename']} and {doc_b['filename']}."
                )

        audit_replay.append_audit_event(
            run_id=run_id,
            step_order=3,
            stage_key="llm_risk_summary",
            stage_title="Focused Risk Summary & Clarification Draft",
            status_val="blocked" if llm_blocked else ("error" if llm_error else "ok"),
            duration_ms=llm_ms,
            payload_safe={
                "skipped": skip_llm,
                "route_path": used_route,
                "model_used": used_model,
                "tokens_per_sec": llm_tps,
                "error": llm_error,
            },
        )

        # 4. Number Verifier Gate
        t4 = time.perf_counter()
        verif_report = await asyncio.to_thread(
            number_verifier.verify_numbers_against_ledger,
            llm_summary,
            diff_res["verified_facts"],
            extra_allowed_numbers=diff_res["extra_allowed_numbers"],
        )
        d4 = int((time.perf_counter() - t4) * 1000)
        audit_replay.append_audit_event(
            run_id=run_id,
            step_order=4,
            stage_key="number_verifier",
            stage_title="Deterministic Number Verifier Gate",
            status_val="verified" if verif_report["status"] == "VERIFIED" else "flagged",
            duration_ms=d4,
            payload_safe=verif_report,
        )

        total_ms = int((time.perf_counter() - t_total) * 1000)
        telemetry = {
            "total_duration_ms": total_ms,
            "diff_ms": d1,
            "privacy_ms": d2,
            "llm_ms": llm_ms,
            "verify_ms": d4,
            "tokens_per_sec": llm_tps,
            "model_used": used_model,
            "route_path": used_route,
        }
        audit_replay.finalize_audit_run(
            run_id=run_id,
            route_path=used_route,
            model_used=used_model,
            privacy_summary=xray_data,
            masked_payload_snapshot=masked_combined,
            original_local_preview=raw_combined,
            verified_facts=diff_res["verified_facts"],
            verification_status=verif_report["status"],
            verification_report=verif_report,
            telemetry=telemetry,
            result_summary={"kpis": diff_res["kpis"], "flags": diff_res["flags"], "llm_summary": llm_summary},
        )

        return {
            "run_id": run_id,
            "preset": preset,
            "filename_a": doc_a["filename"],
            "filename_b": doc_b["filename"],
            "kpis": diff_res["kpis"],
            "flags": diff_res["flags"],
            "line_diffs": diff_res["line_diffs"],
            "identity_checks": diff_res["identity_checks"],
            "verified_facts": diff_res["verified_facts"],
            "privacy_xray": {k: v for k, v in xray_data.items() if k != "original_preview"},
            "llm_summary": llm_summary,
            "llm_blocked": llm_blocked,
            "llm_error": llm_error,
            "suggested_email": suggested_email,
            "verification_report": verif_report,
            "telemetry": telemetry,
        }
    finally:
        vault.wipe()


@router.post("/draft-email")
def create_radar_email_draft(
    payload: RadarDraftEmailRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    draft = email_agent.create_email_draft(
        user["id"],
        to_addresses=payload.to_addresses,
        cc_addresses=payload.cc_addresses,
        subject=payload.subject,
        body_text=payload.body_text,
        conversation_id=f"radar:{payload.run_id}" if payload.run_id else "radar",
        message_id=payload.run_id or "",
    )
    if payload.run_id:
        audit_replay.link_hitl_draft(payload.run_id, draft["id"])
    return draft
