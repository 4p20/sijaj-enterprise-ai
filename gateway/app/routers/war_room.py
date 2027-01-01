from __future__ import annotations

import asyncio
import json
import re
import time
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from gateway.app.db import db_session, load_all_policies
from gateway.app.security import get_current_user
from gateway.app.services import audit_replay, doc_parser, email_agent, fact_ledger, number_verifier, privacy_xray
from gateway.app.services.inference_bridge import extract_json_object, run_focused_llm_pass
from gateway.app.services.pii_engine import RedactionVault

router = APIRouter(prefix="/api/v1/war-room", tags=["war_room"])


class WarRoomDraftEmailRequest(BaseModel):
    run_id: str = ""
    to_addresses: list[str] = Field(default_factory=list)
    cc_addresses: list[str] = Field(default_factory=list)
    subject: str = Field(min_length=1, max_length=240)
    body_text: str = Field(min_length=1, max_length=20000)


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, default=str)}\n\n"


_ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF]")
_LATIN_CHAR_RE = re.compile(r"[A-Za-z]")
_PRIORITY_SHEET_RE = re.compile(
    r"(?:terms|pii|supplier|vendor|summary|budget|contract|clause|شروط|ملخص|ميزانية|موردين)",
    re.IGNORECASE,
)


def _resolve_effective_language(requested_lang: str, objective: str, combined_text: str) -> str:
    req = (requested_lang or "").lower().strip()
    if req.startswith("ar"):
        return "ar"
    if _ARABIC_CHAR_RE.search(objective or ""):
        return "ar"
    sample = (combined_text or "")[:8000]
    ar_cnt = len(_ARABIC_CHAR_RE.findall(sample))
    lat_cnt = len(_LATIN_CHAR_RE.findall(sample))
    total_alpha = ar_cnt + lat_cnt
    if ar_cnt >= 20 and total_alpha > 0 and (ar_cnt / total_alpha) >= 0.15:
        return "ar"
    return "en"


def _prepare_document_context(raw_combined_text: str, max_chars: int = 32000) -> str:
    """Keep full multi-sheet content whenever within context budget; if oversized, keep all priority sheets in full and head+tail of others."""
    text = raw_combined_text or ""
    if len(text) <= max_chars:
        return text

    sections = re.split(r"(?=(?:^|\n)(?:#\s*Sheet:|===\s*DOCUMENT:))", text)
    sections = [s.strip() for s in sections if s.strip()]
    if len(sections) <= 1:
        head_n = int(max_chars * 0.65)
        tail_n = max_chars - head_n - 80
        return text[:head_n] + "\n\n... [truncated middle] ...\n\n" + text[-max(0, tail_n):]

    priority_secs: list[tuple[int, str]] = []
    other_secs: list[tuple[int, str]] = []
    for idx, sec in enumerate(sections):
        first_line = sec.splitlines()[0] if sec else ""
        if _PRIORITY_SHEET_RE.search(first_line):
            priority_secs.append((idx, sec))
        else:
            other_secs.append((idx, sec))

    priority_cap = int(max_chars * 0.55)
    allocated: dict[int, str] = {}
    used = 0
    for idx, sec in priority_secs:
        if used + len(sec) <= priority_cap:
            allocated[idx] = sec
            used += len(sec)
        else:
            budget_each = max(800, (priority_cap - used) // max(1, len(priority_secs) - len(allocated)))
            if len(sec) <= budget_each:
                allocated[idx] = sec
                used += len(sec)
            else:
                h = int(budget_each * 0.6)
                t = max(200, budget_each - h - 40)
                allocated[idx] = sec[:h] + "\n... [sheet excerpt] ...\n" + sec[-t:]
                used += len(allocated[idx])

    remaining = max(1000, max_chars - used)
    if other_secs:
        per_other = max(600, remaining // len(other_secs))
        for idx, sec in other_secs:
            if len(sec) <= per_other:
                allocated[idx] = sec
            else:
                h = int(per_other * 0.6)
                t = max(200, per_other - h - 50)
                allocated[idx] = sec[:h] + "\n... [rows omitted; see VERIFIED_FACT_LEDGER] ...\n" + sec[-t:]

    return "\n\n".join(allocated[i] for i in sorted(allocated))


def _build_fallback_risks(ledger: dict[str, Any], language: str) -> list[dict[str, Any]]:
    risks: list[dict[str, Any]] = []
    facts = ledger.get("facts") or []
    for f in facts:
        lbl = str(f.get("label") or "").lower()
        val = str(f.get("value") or "")
        if "prepay" in lbl or "advance" in lbl or "مقدمة" in lbl or "مقدم" in lbl:
            risks.append(
                {
                    "severity": "HIGH",
                    "category": "commercial",
                    "title": "Prepayment Exposure" if language != "ar" else "مخاطر الدفعة المقدمة",
                    "detail": f"{f['label']}: {val} {f.get('unit', '')}".strip(),
                    "fact_ids": [f["fact_id"]],
                }
            )
        elif "lead time" in lbl or "مدة التوريد" in lbl or "مدة التسليم" in lbl:
            risks.append(
                {
                    "severity": "MEDIUM",
                    "category": "operational",
                    "title": "Lead-Time Concentration" if language != "ar" else "مخاطر مدة التوريد",
                    "detail": f"{f['label']}: {val} {f.get('unit', '')}".strip(),
                    "fact_ids": [f["fact_id"]],
                }
            )
        elif "delta" in lbl:
            risks.append(
                {
                    "severity": "HIGH",
                    "category": "financial",
                    "title": "Arithmetic Discrepancy" if language != "ar" else "فروقات حسابية",
                    "detail": f"{f['label']}: {val} {f.get('unit', '')}".strip(),
                    "fact_ids": [f["fact_id"]],
                }
            )
    if not risks and facts:
        risks.append(
            {
                "severity": "INFO",
                "category": "governance",
                "title": "Manual Commercial Review Required" if language != "ar" else "يلزم مراجعة تجارية تفصيلية",
                "detail": f"{len(facts)} verified facts extracted deterministically for review.",
                "fact_ids": [facts[0]["fact_id"]],
            }
        )
    return risks[:8]


@router.post("/run")
async def run_war_room(
    request: Request,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    content_type = (request.headers.get("content-type") or "").lower()
    documents: list[dict[str, Any]] = []
    objective = "Produce an executive risk analysis and decision brief grounded strictly in verified facts."
    routing_mode = "local"
    model_slug = ""
    preferred_node_id: str | None = None
    language = "en"

    if "multipart/form-data" in content_type:
        form = await request.form()
        objective = str(form.get("objective") or objective).strip() or objective
        routing_mode = str(form.get("routing_mode") or "local").lower().strip()
        model_slug = str(form.get("model_slug") or "").strip()
        pref_raw = str(form.get("preferred_node_id") or "").strip()
        preferred_node_id = pref_raw or None
        language = str(form.get("language") or "en").lower().strip()
        for item in form.getlist("files"):
            if hasattr(item, "filename") and hasattr(item, "read"):
                desc = await fact_ledger.parse_upload_to_doc_descriptor(item)
                documents.append(desc)
        inline_text = str(form.get("document_text") or "").strip()
        if inline_text:
            documents.append(
                {
                    "filename": str(form.get("filename") or "war-room-input.txt"),
                    "size_bytes": len(inline_text.encode("utf-8")),
                    "text": inline_text,
                    "xlsx_facts": [],
                    "ocr_confidence": None,
                }
            )
    else:
        try:
            body = await request.json()
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid JSON request body.") from exc
        objective = str(body.get("objective") or objective).strip() or objective
        routing_mode = str(body.get("routing_mode") or "local").lower().strip()
        model_slug = str(body.get("model_slug") or "").strip()
        preferred_node_id = str(body.get("preferred_node_id") or "").strip() or None
        language = str(body.get("language") or "en").lower().strip()
        att_ids = body.get("attachment_ids") or []
        if isinstance(att_ids, list) and att_ids:
            for att in doc_parser.get_user_attachments([str(x) for x in att_ids], user["id"], consume=False):
                documents.append(
                    {
                        "filename": att.filename,
                        "size_bytes": att.size_bytes,
                        "text": att.extracted_text,
                        "xlsx_facts": [],
                        "ocr_confidence": att.ocr_confidence,
                    }
                )
        inline_text = str(body.get("document_text") or "").strip()
        if inline_text:
            documents.append(
                {
                    "filename": str(body.get("filename") or "war-room-input.txt"),
                    "size_bytes": len(inline_text.encode("utf-8")),
                    "text": inline_text,
                    "xlsx_facts": [],
                    "ocr_confidence": None,
                }
            )

    if routing_mode not in ("local", "cloud", "auto"):
        routing_mode = "local"
    if not documents:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Provide at least one file or document_text to run War Room.",
        )

    with db_session() as conn:
        policies = load_all_policies(conn)

    doc_names = ", ".join(d["filename"] for d in documents[:3])
    run_title = f"War Room: {doc_names}"
    run_id = audit_replay.create_audit_run(
        module="war_room",
        user_id=user["id"],
        username=user["username"],
        title=run_title,
        routing_mode=routing_mode,
        route_path="LOCAL_LAN" if routing_mode == "local" else "MASKED_CLOUD_PROXY",
        model_used=model_slug,
    )

    async def event_gen() -> AsyncIterator[str]:
        pipeline_start = time.perf_counter()
        vault = RedactionVault()
        used_route_path = "LOCAL_LAN" if routing_mode == "local" else "MASKED_CLOUD_PROXY"
        used_model = model_slug
        used_node_name = ""
        used_provider_name = ""
        agg_tps = 0.0
        ctx_used = 0
        ctx_max = 0
        ledger: dict[str, Any] = {"facts": [], "fact_count": 0, "tables": [], "domain_tools_used": []}
        xray_data: dict[str, Any] = {}
        masked_combined_text = ""
        raw_combined_text = "\n\n".join(
            f"=== DOCUMENT: {d['filename']} ===\n{d['text']}" for d in documents
        )
        risk_output_text = ""
        risks_list: list[dict[str, Any]] = []
        strat_output_text = ""
        decision_brief: dict[str, Any] = {}
        verif_report: dict[str, Any] = {
            "status": "VERIFIED",
            "total_numbers_checked": 0,
            "verified_count": 0,
            "flagged_count": 0,
            "flagged_numbers": [],
        }
        stage_timings: dict[str, int] = {}

        try:
            yield _sse(
                "run_start",
                {
                    "run_id": run_id,
                    "documents": [d["filename"] for d in documents],
                    "routing_mode": routing_mode,
                    "objective": objective,
                },
            )

            # --------------------------------------------------------------
            # STAGE 1: extract_and_math (100% Python, 0% LLM)
            # --------------------------------------------------------------
            yield _sse("stage_start", {"stage": "extract_and_math", "step_order": 1, "label": "Extract & Deterministic Math"})
            t1 = time.perf_counter()
            ledger = await asyncio.to_thread(fact_ledger.build_fact_ledger, documents)
            d1 = int((time.perf_counter() - t1) * 1000)
            stage_timings["extract_and_math"] = d1

            stage1_payload = {
                "stage": "extract_and_math",
                "step_order": 1,
                "status": "ok",
                "duration_ms": d1,
                "engine": "python_decimal",
                "fact_count": ledger["fact_count"],
                "verified_facts": ledger["facts"],
                "tables_count": len(ledger["tables"]),
                "domain_tools_used": ledger["domain_tools_used"],
                "documents": [
                    {
                        "filename": d["filename"],
                        "chars": len(d["text"]),
                        "ocr_confidence": d.get("ocr_confidence"),
                    }
                    for d in documents
                ],
            }
            audit_replay.append_audit_event(
                run_id=run_id,
                step_order=1,
                stage_key="extract_and_math",
                stage_title="Document Ingested & Python Math Verified",
                status_val="ok",
                duration_ms=d1,
                payload_safe={
                    "fact_count": ledger["fact_count"],
                    "tables_count": len(ledger["tables"]),
                    "domain_tools_used": ledger["domain_tools_used"],
                    "documents": [d["filename"] for d in documents],
                },
            )
            yield _sse("stage_complete", stage1_payload)

            # --------------------------------------------------------------
            # STAGE 2: privacy_xray (100% Python)
            # --------------------------------------------------------------
            yield _sse("stage_start", {"stage": "privacy_xray", "step_order": 2, "label": "Live Privacy X-Ray Masking"})
            t2 = time.perf_counter()
            masked_combined_text, vault, xray_data = await asyncio.to_thread(
                privacy_xray.build_privacy_xray, raw_combined_text, policies, vault=vault
            )
            d2 = int((time.perf_counter() - t2) * 1000)
            stage_timings["privacy_xray"] = d2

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
                    "scaling_applied": xray_data["scaling_applied"],
                    "original_bytes": xray_data["original_bytes"],
                    "masked_bytes": xray_data["masked_bytes"],
                    "outbound_leakage": 0,
                },
                local_sensitive={"original_preview": xray_data.get("original_preview", "")},
            )
            yield _sse(
                "stage_complete",
                {
                    "stage": "privacy_xray",
                    "step_order": 2,
                    "status": "masked" if xray_data["total_entities_masked"] > 0 else "ok",
                    "duration_ms": d2,
                    "engine": "sijaj_privacy_proxy",
                    **xray_data,
                },
            )

            # Prepare citable verified ledger text (scaled if cloud masking active)
            k_for_llm = vault.k_factor if (routing_mode == "cloud" and vault.scaling_applied) else None
            ledger_xml = fact_ledger.format_fact_ledger_for_llm(ledger, k_factor=k_for_llm)
            effective_language = _resolve_effective_language(language, objective, raw_combined_text)
            lang_hint = "Arabic" if effective_language == "ar" else "English"
            lang_rule = (
                "LANGUAGE REQUIREMENT: Write ALL human-readable JSON string values (summary, title, detail, winner, "
                "executive_summary, recommendation, trade_offs, negotiation_levers, split_award_option, "
                "action_email.subject, action_email.body) in clear, professional Arabic. "
                "Keep JSON keys, severity/category enums, currency codes (SAR), and [F-XX] citations exact."
                if effective_language == "ar"
                else "Write ALL human-readable JSON string values in clear, executive English."
            )
            # Keep ALL sheets/sections (especially Supplier Terms, Penalties, Warranties, Budget Summary)
            doc_context = _prepare_document_context(raw_combined_text, max_chars=32000)

            # --------------------------------------------------------------
            # STAGE 3: risk_analyst (Sequential LLM Pass 1 — Focused Role)
            # --------------------------------------------------------------
            yield _sse("stage_start", {"stage": "risk_analyst", "step_order": 3, "label": "Risk Analyst (Pass 1)"})
            risk_sys = (
                "You are SIYAJ Risk Analyst (Pass 1). Analyze ALL sheets/sections of <DOCUMENT_CLAUSES> "
                "(quotes, supplier commercial terms, payment terms, delay penalties, warranties, and budget summary) "
                "together with <VERIFIED_FACT_LEDGER>. "
                "Start from [SUMMARY] facts at the top of <VERIFIED_FACT_LEDGER>. "
                "NEVER confuse an Item Code (e.g. LOG-201) with a Supplier, and NEVER treat a single line-item row as a supplier's full bundle total. "
                "Only flag unit/arithmetic errors when the verified ledger explicitly shows a numeric delta or mismatch. "
                "Identify commercial, legal, financial, and operational risks — you MUST explicitly check and surface: "
                "(1) payment-term exposure for every supplier (e.g. high upfront % such as 60% or 100% upfront/pre-shipment vs Net 30/45), "
                "(2) lead-time and delivery risk of the cheapest / recommended supplier (compared against the fastest supplier, not only secondary suppliers), "
                "(3) missing delay penalties and short warranties vs competing offers, and "
                "(4) over-budget bids vs approved budget. "
                "EVERY numeric figure MUST be copied verbatim from <VERIFIED_FACT_LEDGER> and cite its [F-XX] ID. "
                f"{lang_rule} "
                f"Respond in {lang_hint} as VALID JSON matching exactly:\n"
                '{"summary": "...", "risks": [{"severity": "CRITICAL|HIGH|MEDIUM|INFO", "category": "commercial|legal|financial|operational", '
                '"title": "...", "detail": "...", "fact_ids": ["F-01"]}]}'
            )
            risk_user = (
                f"OBJECTIVE: {objective}\n\n"
                f"{ledger_xml}\n\n"
                f"<DOCUMENT_CLAUSES>\n{doc_context}\n</DOCUMENT_CLAUSES>"
            )
            pass1 = await run_focused_llm_pass(
                messages=[{"role": "system", "content": risk_sys}, {"role": "user", "content": risk_user}],
                routing_mode=routing_mode,
                policies=policies,
                model_slug=model_slug,
                preferred_node_id=preferred_node_id,
                vault=vault if routing_mode == "cloud" else None,
                temperature=0.1,
            )
            used_route_path = pass1["route_path"]
            used_model = pass1["model_used"] or used_model
            used_node_name = pass1["node_name"] or used_node_name
            used_provider_name = pass1["provider_name"] or used_provider_name
            stage_timings["risk_analyst"] = pass1["duration_ms"]
            ctx_used = max(ctx_used, int(pass1.get("context_used") or 0))
            ctx_max = max(ctx_max, int(pass1.get("context_max") or 0))
            if pass1["tokens_per_sec"] > 0:
                agg_tps = pass1["tokens_per_sec"]

            if pass1["blocked"]:
                audit_replay.append_audit_event(
                    run_id=run_id,
                    step_order=3,
                    stage_key="risk_analyst",
                    stage_title="Risk Analyst (Pass 1) — Blocked",
                    status_val="blocked",
                    duration_ms=pass1["duration_ms"],
                    payload_safe={"route_path": "BLOCKED", "error": pass1["error"]},
                )
                yield _sse("error", {"stage": "risk_analyst", "route_path": "BLOCKED", "message": pass1["error"]})
                audit_replay.finalize_audit_run(
                    run_id=run_id,
                    route_path="BLOCKED",
                    model_used="",
                    privacy_summary=xray_data,
                    masked_payload_snapshot=masked_combined_text,
                    original_local_preview=raw_combined_text,
                    verified_facts=ledger["facts"],
                    verification_status="BLOCKED",
                    verification_report={"status": "BLOCKED", "error": pass1["error"], "verified_count": 0, "flagged_count": 0, "flagged_numbers": []},
                    telemetry={"total_duration_ms": int((time.perf_counter() - pipeline_start) * 1000), "stage_timings": stage_timings, "tokens_per_sec": 0.0, "context_used": ctx_used, "context_max": ctx_max},
                    result_summary={"error": pass1["error"]},
                )
                return

            risk_output_text = pass1["text"]
            parsed_p1 = extract_json_object(risk_output_text) or {}
            if isinstance(parsed_p1.get("risks"), list) and parsed_p1["risks"]:
                risks_list = parsed_p1["risks"][:12]
            else:
                risks_list = _build_fallback_risks(ledger, effective_language)

            audit_replay.append_audit_event(
                run_id=run_id,
                step_order=3,
                stage_key="risk_analyst",
                stage_title="Risk Analyst (Pass 1)",
                status_val="error" if pass1["error"] else "ok",
                duration_ms=pass1["duration_ms"],
                payload_safe={
                    "model_used": used_model,
                    "route_path": used_route_path,
                    "tokens_per_sec": pass1["tokens_per_sec"],
                    "context_used": pass1["context_used"],
                    "context_max": pass1["context_max"],
                    "risk_count": len(risks_list),
                    "risks": risks_list,
                    "error": pass1["error"],
                },
            )
            yield _sse(
                "stage_complete",
                {
                    "stage": "risk_analyst",
                    "step_order": 3,
                    "status": "error" if pass1["error"] else "ok",
                    "duration_ms": pass1["duration_ms"],
                    "model_used": used_model,
                    "node_name": used_node_name,
                    "provider_name": used_provider_name,
                    "route_path": used_route_path,
                    "tokens_per_sec": pass1["tokens_per_sec"],
                    "context_used": pass1["context_used"],
                    "context_max": pass1["context_max"],
                    "summary": str(parsed_p1.get("summary") or ""),
                    "risks": risks_list,
                    "raw_text": risk_output_text[:6000],
                    "error": pass1["error"],
                },
            )

            # --------------------------------------------------------------
            # STAGE 4: decision_strategist (Sequential LLM Pass 2 — SAME model)
            # --------------------------------------------------------------
            yield _sse("stage_start", {"stage": "decision_strategist", "step_order": 4, "label": "Decision Strategist (Pass 2)"})
            strat_sys = (
                "You are SIYAJ Decision Strategist (Pass 2). Using <VERIFIED_FACT_LEDGER>, ALL sheets/sections in <DOCUMENT_CLAUSES> "
                "(including payment terms, delay penalties, warranties, and budget summary), and Pass 1 risks, "
                "produce an executive Decision Brief (winner, executive summary, recommendation, trade-offs, Split Award option, negotiation levers) "
                "plus a concise negotiation/action email draft. "
                "Base comparisons strictly on the [SUMMARY] facts at the top of <VERIFIED_FACT_LEDGER> "
                "(supplier full-bundle totals, approved budget variance, average lead times, and Split Award optimal total). "
                "NEVER confuse an Item Code (e.g. LOG-201) with a Supplier, and NEVER report a single line item as a supplier's total price. "
                "Cite [F-XX] IDs verbatim and NEVER invent or alter numbers. "
                f"{lang_rule} "
                f"Respond in {lang_hint} as VALID JSON matching exactly:\n"
                '{"winner": "...", "executive_summary": "...", "recommendation": "...", '
                '"trade_offs": ["..."], "negotiation_levers": ["..."], "split_award_option": "...", '
                '"cited_facts": ["F-01"], '
                '"action_email": {"to": [], "subject": "...", "body": "..."}}'
            )
            strat_user = (
                f"OBJECTIVE: {objective}\n\n"
                f"{ledger_xml}\n\n"
                f"<DOCUMENT_CLAUSES>\n{doc_context}\n</DOCUMENT_CLAUSES>\n\n"
                f"<PASS_1_RISKS>\n{json.dumps(risks_list, ensure_ascii=False)}\n</PASS_1_RISKS>"
            )
            pass2 = await run_focused_llm_pass(
                messages=[{"role": "system", "content": strat_sys}, {"role": "user", "content": strat_user}],
                routing_mode=routing_mode,
                policies=policies,
                model_slug=model_slug or used_model,
                preferred_node_id=preferred_node_id,
                vault=vault if routing_mode == "cloud" else None,
                temperature=0.15,
            )
            used_model = pass2["model_used"] or used_model
            used_node_name = pass2["node_name"] or used_node_name
            used_provider_name = pass2["provider_name"] or used_provider_name
            stage_timings["decision_strategist"] = pass2["duration_ms"]
            ctx_used = max(ctx_used, int(pass2.get("context_used") or 0))
            ctx_max = max(ctx_max, int(pass2.get("context_max") or 0))
            if pass2["tokens_per_sec"] > 0:
                agg_tps = round((agg_tps + pass2["tokens_per_sec"]) / 2.0, 2) if agg_tps > 0 else pass2["tokens_per_sec"]

            strat_output_text = pass2["text"]
            parsed_p2 = extract_json_object(strat_output_text) or {}
            default_subj = (
                f"مفاوضات وتوضيح الشروط — {doc_names[:60]}"
                if effective_language == "ar"
                else f"Negotiation & Clarification — {doc_names[:60]}"
            )
            if parsed_p2:
                decision_brief = {
                    "winner": str(parsed_p2.get("winner") or ""),
                    "executive_summary": str(parsed_p2.get("executive_summary") or ""),
                    "recommendation": str(parsed_p2.get("recommendation") or ""),
                    "trade_offs": [str(x) for x in (parsed_p2.get("trade_offs") or [])][:8],
                    "negotiation_levers": [str(x) for x in (parsed_p2.get("negotiation_levers") or [])][:8],
                    "split_award_option": str(parsed_p2.get("split_award_option") or ""),
                    "cited_facts": [str(x) for x in (parsed_p2.get("cited_facts") or [])][:20],
                    "action_email": parsed_p2.get("action_email") if isinstance(parsed_p2.get("action_email"), dict) else {
                        "to": [],
                        "subject": default_subj,
                        "body": str(parsed_p2.get("recommendation") or ""),
                    },
                }
            else:
                decision_brief = {
                    "winner": "",
                    "executive_summary": strat_output_text.strip()[:1800] or pass2["error"] or (
                        "لم يتم استلام مخرجات من النموذج." if effective_language == "ar" else "No model output received."
                    ),
                    "recommendation": "",
                    "trade_offs": [],
                    "negotiation_levers": [],
                    "split_award_option": "",
                    "cited_facts": [f["fact_id"] for f in (ledger.get("facts") or [])[:6]],
                    "action_email": {
                        "to": [],
                        "subject": default_subj,
                        "body": strat_output_text.strip()[:2000],
                    },
                }

            audit_replay.append_audit_event(
                run_id=run_id,
                step_order=4,
                stage_key="decision_strategist",
                stage_title="Decision Strategist (Pass 2)",
                status_val="error" if pass2["error"] else "ok",
                duration_ms=pass2["duration_ms"],
                payload_safe={
                    "model_used": used_model,
                    "route_path": used_route_path,
                    "tokens_per_sec": pass2["tokens_per_sec"],
                    "context_used": pass2["context_used"],
                    "context_max": pass2["context_max"],
                    "decision_brief": decision_brief,
                    "error": pass2["error"],
                },
            )
            yield _sse(
                "stage_complete",
                {
                    "stage": "decision_strategist",
                    "step_order": 4,
                    "status": "error" if pass2["error"] else "ok",
                    "duration_ms": pass2["duration_ms"],
                    "model_used": used_model,
                    "node_name": used_node_name,
                    "provider_name": used_provider_name,
                    "route_path": used_route_path,
                    "tokens_per_sec": pass2["tokens_per_sec"],
                    "context_used": pass2["context_used"],
                    "context_max": pass2["context_max"],
                    "decision_brief": decision_brief,
                    "raw_text": strat_output_text[:6000],
                    "error": pass2["error"],
                },
            )

            # --------------------------------------------------------------
            # STAGE 5: number_verifier (100% Python Gate)
            # --------------------------------------------------------------
            yield _sse("stage_start", {"stage": "number_verifier", "step_order": 5, "label": "Deterministic Number Verifier"})
            t5 = time.perf_counter()
            combined_llm_audit_text = "\n\n".join(
                filter(
                    None,
                    [
                        json.dumps(risks_list, ensure_ascii=False),
                        decision_brief.get("executive_summary", ""),
                        decision_brief.get("recommendation", ""),
                        decision_brief.get("split_award_option", ""),
                        " ".join(decision_brief.get("trade_offs") or []),
                        " ".join(decision_brief.get("negotiation_levers") or []),
                    ],
                )
            )
            verif_report = await asyncio.to_thread(
                number_verifier.verify_numbers_against_ledger,
                combined_llm_audit_text,
                ledger["facts"],
            )
            d5 = int((time.perf_counter() - t5) * 1000)
            stage_timings["number_verifier"] = d5

            audit_replay.append_audit_event(
                run_id=run_id,
                step_order=5,
                stage_key="number_verifier",
                stage_title="Deterministic Number Verifier Gate",
                status_val="verified" if verif_report["status"] == "VERIFIED" else "flagged",
                duration_ms=d5,
                payload_safe=verif_report,
            )
            yield _sse(
                "stage_complete",
                {
                    "stage": "number_verifier",
                    "step_order": 5,
                    "status": "verified" if verif_report["status"] == "VERIFIED" else "flagged",
                    "duration_ms": d5,
                    "engine": "python_number_verifier",
                    "verification_report": verif_report,
                },
            )

            total_ms = int((time.perf_counter() - pipeline_start) * 1000)
            telemetry_summary = {
                "total_duration_ms": total_ms,
                "stage_timings": stage_timings,
                "tokens_per_sec": agg_tps,
                "context_used": ctx_used,
                "context_max": ctx_max,
                "model_used": used_model,
                "node_name": used_node_name,
                "provider_name": used_provider_name,
                "route_path": used_route_path,
            }
            audit_replay.finalize_audit_run(
                run_id=run_id,
                route_path=used_route_path,
                model_used=used_model,
                privacy_summary=xray_data,
                masked_payload_snapshot=masked_combined_text,
                original_local_preview=raw_combined_text,
                verified_facts=ledger["facts"],
                verification_status=verif_report["status"],
                verification_report=verif_report,
                telemetry=telemetry_summary,
                result_summary={"risks": risks_list, "decision_brief": decision_brief},
            )

            yield _sse(
                "run_complete",
                {
                    "run_id": run_id,
                    "verification_status": verif_report["status"],
                    "verification_report": verif_report,
                    "decision_brief": decision_brief,
                    "risks": risks_list,
                    "telemetry": telemetry_summary,
                    "entities_masked": xray_data.get("total_entities_masked", 0),
                    "outbound_leakage": 0,
                },
            )
        except Exception as exc:
            yield _sse("error", {"stage": "pipeline", "message": str(exc)[:300]})
        finally:
            vault.wipe()

    return StreamingResponse(
        event_gen(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.post("/draft-email")
def create_war_room_email_draft(
    payload: WarRoomDraftEmailRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    draft = email_agent.create_email_draft(
        user["id"],
        to_addresses=payload.to_addresses,
        cc_addresses=payload.cc_addresses,
        subject=payload.subject,
        body_text=payload.body_text,
        conversation_id=f"war_room:{payload.run_id}" if payload.run_id else "war_room",
        message_id=payload.run_id or "",
    )
    if payload.run_id:
        audit_replay.link_hitl_draft(payload.run_id, draft["id"])
    return draft
