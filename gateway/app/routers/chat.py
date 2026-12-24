from __future__ import annotations

import asyncio
import json
import re
import time
import uuid
from typing import Any, AsyncIterator

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from fastapi.responses import StreamingResponse

from gateway.app.db import db_session, load_all_policies, utc_now_iso
from gateway.app.models_schema import (
    ChatSendRequest,
    ConversationCreateRequest,
    PreviewRouteRequest,
    RouteDecision,
    ToolCalculateRequest,
)
from gateway.app.security import decrypt_secret, get_current_user
from gateway.app.services.audit import log_audit_event
from gateway.app.services.cloud_client import stream_cloud_completion
from gateway.app.services.doc_parser import (
    format_attached_documents,
    get_user_attachments,
    parse_and_stage_upload,
)
from gateway.app.services.domain_tools import (
    detect_and_run_verified_calculations,
    dispatch_tool,
    format_verified_calculations_xml,
)
from gateway.app.services.linear_scaler import generate_scaling_factor
from gateway.app.services.local_runtime import SELF_NODE_ID, local_runtime
from gateway.app.services.pii_engine import (
    LeakDetectedError,
    RedactionVault,
    assert_no_raw_leaks,
    redact_pii,
    sweep_vault_literals,
)
from gateway.app.services.privacy_router import (
    decide_route,
    estimate_tokens,
    inspect_sensitivity,
    prepare_masked_payload,
)
from gateway.app.services import email_agent
from gateway.app.services.prompts import build_enterprise_system_prompt
from gateway.app.services.rag_engine import format_knowledge_context, hybrid_search
from gateway.app.services.scheduler import scheduler, stream_worker_completion
from gateway.app.services.stream_rehydrator import StreamRehydrator

router = APIRouter(prefix="/api/v1", tags=["chat"])


_KB_POLICY_QUERY_RE = re.compile(
    r"(سياسة|سياسات|اللائحة|النظام|قانون|زاتكا|zatca|incoterms|fob|cif|ddp|exw|تعريف|مصطلح|معجم|playbook|policy|regulation|compliance|قاعدة\s+المعرفة|knowledge\s*base)",
    re.IGNORECASE,
)


def _should_use_rag(prompt: str, has_attachments: bool) -> bool:
    """Isolate RAG when a file is attached so generic playbook chunks don't pollute local analysis."""
    if not has_attachments:
        return True
    return bool(_KB_POLICY_QUERY_RE.search(prompt or ""))


def _summarize_verified_calcs(results: dict[str, Any]) -> dict[str, Any] | None:
    if not results:
        return None
    summary: dict[str, Any] = {}
    if results.get("income_statement"):
        st = results["income_statement"]
        summary["income_statement"] = {
            "totals": st["totals"],
            "top_branch_by_profit": st["top_branch_by_profit"],
            "top_branch_by_margin": st["top_branch_by_margin"],
            "branches": st["branches"],
        }
    if results.get("vat_invoices"):
        summary["vat_invoices"] = {
            "count": len(results["vat_invoices"]["invoices"]),
            "totals": results["vat_invoices"]["totals"],
        }
    if results.get("executive_payroll"):
        ep = results["executive_payroll"]
        summary["executive_payroll"] = {
            "count": ep["count"],
            "monthly_total": ep["monthly_total"],
            "annual_bonus_total": ep["annual_bonus_total"],
            "annual_grand_total": ep["annual_grand_total"],
        }
    return summary or None


def build_local_system_prompt(domain_mode: str = "general") -> str:
    return build_enterprise_system_prompt(domain_mode=domain_mode, route_path="LOCAL_LAN")


def build_direct_cloud_system_prompt(domain_mode: str = "general") -> str:
    return build_enterprise_system_prompt(domain_mode=domain_mode, route_path="DIRECT_CLOUD")


def _sse_event(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _get_default_cloud_provider(provider_id: str | None = None) -> dict[str, Any] | None:
    with db_session() as conn:
        if provider_id:
            row = conn.execute(
                "SELECT * FROM providers WHERE id = ? AND is_enabled = 1", (provider_id,)
            ).fetchone()
            if row:
                return dict(row)
        row = conn.execute(
            "SELECT * FROM providers WHERE is_enabled = 1 ORDER BY is_default DESC, created_at ASC LIMIT 1"
        ).fetchone()
    return dict(row) if row else None


def _get_default_local_model(model_slug: str | None = None) -> str:
    if model_slug and model_slug.startswith("ollama:"):
        return model_slug
    with db_session() as conn:
        if model_slug:
            row = conn.execute(
                "SELECT filename FROM models WHERE slug = ? OR filename = ? LIMIT 1",
                (model_slug, model_slug),
            ).fetchone()
            if row:
                return row["filename"]
            return model_slug
        row = conn.execute(
            "SELECT filename FROM models ORDER BY is_cached DESC, is_default_local DESC LIMIT 1"
        ).fetchone()
    return row["filename"] if row else ""


@router.post("/tools/calculate")
def run_deterministic_tool(
    payload: ToolCalculateRequest,
    _user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    try:
        return dispatch_tool(payload.tool, payload.params)
    except (KeyError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/chat/conversations")
def list_conversations(user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute(
            "SELECT id, title, created_at, updated_at FROM conversations WHERE user_id = ? ORDER BY updated_at DESC",
            (user["id"],),
        ).fetchall()
    return [dict(r) for r in rows]


@router.post("/chat/conversations", status_code=status.HTTP_201_CREATED)
def create_conversation(
    payload: ConversationCreateRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    cid = str(uuid.uuid4())
    now = utc_now_iso()
    title = payload.title.strip() or "New Conversation"
    with db_session() as conn:
        conn.execute(
            "INSERT INTO conversations (id, user_id, title, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
            (cid, user["id"], title, now, now),
        )
    return {"id": cid, "title": title, "created_at": now, "updated_at": now}


@router.delete("/chat/conversations/{conv_id}")
def delete_conversation(conv_id: str, user: dict[str, Any] = Depends(get_current_user)) -> dict[str, str]:
    with db_session() as conn:
        cur = conn.execute("DELETE FROM conversations WHERE id = ? AND user_id = ?", (conv_id, user["id"]))
        if cur.rowcount == 0:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
    return {"status": "deleted"}


@router.get("/chat/conversations/{conv_id}/messages")
def list_messages(conv_id: str, user: dict[str, Any] = Depends(get_current_user)) -> list[dict[str, Any]]:
    with db_session() as conn:
        conv = conn.execute(
            "SELECT id FROM conversations WHERE id = ? AND user_id = ?", (conv_id, user["id"])
        ).fetchone()
        if not conv:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
        rows = conn.execute(
            "SELECT * FROM messages WHERE conversation_id = ? ORDER BY created_at ASC", (conv_id,)
        ).fetchall()

    drafts_by_msg = email_agent.get_drafts_for_conversation(user["id"], conv_id)
    out = []
    for row in rows:
        item = dict(row)
        try:
            parsed_att = json.loads(item.get("attachments_json") or "[]")
        except json.JSONDecodeError:
            parsed_att = []
        if item["role"] == "assistant" and isinstance(parsed_att, dict):
            item["attachments"] = []
            item["extracted_chars"] = int(parsed_att.get("extracted_chars") or 0)
            item["extracted_tokens"] = int(parsed_att.get("extracted_tokens") or 0)
            item["attached_files"] = int(parsed_att.get("attached_files") or 0)
            item["node_name"] = str(parsed_att.get("node_name") or "")
            item["provider_name"] = str(parsed_att.get("provider_name") or "")
            item["scaling_applied"] = bool(parsed_att.get("scaling_applied", False))
            item["verified_tools"] = list(parsed_att.get("verified_tools") or [])
            item["verified_calculations"] = parsed_att.get("verified_calculations")
            item["rag_sources"] = list(parsed_att.get("rag_sources") or [])
            item["ocr_confidence"] = parsed_att.get("ocr_confidence")
            item["email_drafts"] = drafts_by_msg.get(item["id"], [])
        else:
            item["attachments"] = parsed_att if isinstance(parsed_att, list) else []
        try:
            item["redaction_summary"] = json.loads(item.get("redaction_summary_json") or "{}")
        except json.JSONDecodeError:
            item["redaction_summary"] = {}
        out.append(item)
    return out


@router.post("/chat/upload")
async def upload_document(
    file: UploadFile = File(...),
    user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    att = await parse_and_stage_upload(file, user["id"])
    with db_session() as conn:
        policies = load_all_policies(conn)
    is_sensitive, pii_counts, scaling_needed = inspect_sensitivity(att.extracted_text, policies)
    return {
        "attachment_id": att.id,
        "filename": att.filename,
        "size_bytes": att.size_bytes,
        "extracted_chars": att.extracted_chars,
        "estimated_tokens": att.estimated_tokens,
        "is_sensitive": is_sensitive,
        "pii_counts": pii_counts,
        "scaling_needed": scaling_needed,
        "ocr_confidence": att.ocr_confidence,
        "ocr_engine": att.ocr_engine,
        "ocr_warnings": att.ocr_warnings,
    }


@router.post("/chat/preview-route", response_model=RouteDecision)
def preview_route(
    payload: PreviewRouteRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> RouteDecision:
    attachments = get_user_attachments(payload.attachment_ids, user["id"], consume=False)
    combined = payload.content
    if attachments:
        combined = f"{payload.content}\n\n{format_attached_documents(attachments)}"

    with db_session() as conn:
        policies = load_all_policies(conn)
    provider = _get_default_cloud_provider()
    online_nodes = scheduler.count_online_nodes()

    return decide_route(
        combined,
        policies,
        routing_mode=payload.routing_mode,
        force_local=payload.force_local,
        force_cloud=payload.force_cloud,
        local_nodes_online=online_nodes,
        cloud_provider_ready=(provider is not None),
    )


def _blocked_message(reason: str) -> str:
    if reason == "global_airgap_blocks_cloud":
        return (
            "Cloud routing is blocked because Global Air-Gap Killswitch is enabled. "
            "Switch to Local or Auto, or disable Air-Gap in Admin → Privacy & Proxy."
        )
    if reason == "cloud_provider_not_configured":
        return (
            "No enabled Cloud AI provider is configured. Add an encrypted API provider in "
            "Admin → Cloud Providers, or switch routing mode to Local."
        )
    if reason == "masked_cloud_proxy_disabled":
        return "Masked Cloud Proxy is disabled by Admin privacy policy for sensitive payloads."
    if reason == "direct_cloud_disabled":
        return "Direct Cloud routing is disabled by Admin privacy policy."
    return (
        "Request blocked by SIYAJ fail-closed privacy policy: no local LAN workers are online "
        "and Cloud Proxy is unavailable or disabled."
    )


@router.post("/chat/send")
async def send_chat_message(
    payload: ChatSendRequest,
    user: dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    with db_session() as conn:
        conv = conn.execute(
            "SELECT * FROM conversations WHERE id = ? AND user_id = ?",
            (payload.conversation_id, user["id"]),
        ).fetchone()
        if not conv:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found.")
        policies = load_all_policies(conn)
        prior_rows = conn.execute(
            "SELECT role, content FROM messages WHERE conversation_id = ? ORDER BY created_at ASC LIMIT 24",
            (payload.conversation_id,),
        ).fetchall()

    attachments = get_user_attachments(payload.attachment_ids, user["id"], consume=True)
    att_meta = [
        {
            "id": a.id,
            "filename": a.filename,
            "size_bytes": a.size_bytes,
            "chars": a.extracted_chars,
            "tokens": a.estimated_tokens,
            "ocr_confidence": a.ocr_confidence,
            "ocr_engine": a.ocr_engine,
        }
        for a in attachments
    ]
    extracted_chars_total = sum(a.extracted_chars for a in attachments)
    extracted_tokens_total = sum(a.estimated_tokens for a in attachments)
    attached_files_count = len(attachments)
    ocr_confs = [a.ocr_confidence for a in attachments if a.ocr_confidence is not None]
    min_ocr_conf = min(ocr_confs) if ocr_confs else None
    low_ocr_warning = bool(min_ocr_conf is not None and min_ocr_conf < 75.0)

    full_user_input = payload.content
    doc_xml = ""
    if attachments:
        doc_xml = format_attached_documents(attachments)
        full_user_input = (
            f"{payload.content}\n\n"
            f"The uploaded document content has already been extracted below. Read and compute directly from it:\n\n"
            f"{doc_xml}"
        )

    # Offload synchronous CPU/SQLite analysis so event loop remains responsive.
    # Always parse extracted <ATTACHED_DOCUMENT> tables FIRST so user prompt output-templates
    # (e.g. a 7-column instruction line) never hijack real PDF/CSV/XLSX table headers.
    if doc_xml:
        verified_tools, verified_results, verified_xml_local = await asyncio.to_thread(
            detect_and_run_verified_calculations, doc_xml
        )
        if not verified_tools:
            verified_tools, verified_results, verified_xml_local = await asyncio.to_thread(
                detect_and_run_verified_calculations, payload.content
            )
    else:
        verified_tools, verified_results, verified_xml_local = await asyncio.to_thread(
            detect_and_run_verified_calculations, full_user_input
        )
    verified_summary = _summarize_verified_calcs(verified_results)

    # Isolate RAG when a document is attached so playbook/policy noise never floods local context
    if _should_use_rag(payload.content, has_attachments=bool(attachments)):
        rag_chunks = await asyncio.to_thread(hybrid_search, payload.content, 2)
    else:
        rag_chunks = []
    rag_sources = list(dict.fromkeys([c["title"] for c in rag_chunks]))
    rag_xml = format_knowledge_context(rag_chunks)

    # Per-user private email agent context (strictly scoped to current user['id'])
    user_email_cfg = await asyncio.to_thread(email_agent.get_user_email_config, user["id"])
    connected_email_addr = (
        user_email_cfg["email_address"] if (user_email_cfg and user_email_cfg.get("is_active")) else None
    )
    inbox_xml = ""
    if connected_email_addr and email_agent.detect_inbox_intent(payload.content):
        inbox_xml = await asyncio.to_thread(email_agent.search_user_inbox, user["id"], payload.content, 8)

    routing_input = f"{full_user_input}\n\n{inbox_xml}" if inbox_xml else full_user_input

    provider = _get_default_cloud_provider(payload.provider_id)
    online_nodes = scheduler.count_online_nodes()
    decision = await asyncio.to_thread(
        lambda: decide_route(
            routing_input,
            policies,
            routing_mode=payload.routing_mode,
            force_local=payload.force_local,
            force_cloud=payload.force_cloud,
            local_nodes_online=online_nodes,
            cloud_provider_ready=(provider is not None),
        )
    )

    now = utc_now_iso()
    user_msg_id = str(uuid.uuid4())
    with db_session() as conn:
        conn.execute(
            """
            INSERT INTO messages (
                id, conversation_id, role, content, attachments_json, route_path,
                prompt_tokens, created_at
            ) VALUES (?, ?, 'user', ?, ?, ?, ?, ?)
            """,
            (
                user_msg_id,
                payload.conversation_id,
                payload.content,
                json.dumps(att_meta, ensure_ascii=False),
                decision.route_path,
                decision.estimated_tokens,
                now,
            ),
        )
        if len(prior_rows) == 0:
            short_title = payload.content.strip().replace("\n", " ")[:64]
            conn.execute(
                "UPDATE conversations SET title = ?, updated_at = ? WHERE id = ?",
                (short_title or "Conversation", now, payload.conversation_id),
            )
        else:
            conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, payload.conversation_id),
            )

    routing_mode_norm = (payload.routing_mode or "auto").lower().strip()
    explicit_cloud = routing_mode_norm == "cloud" or bool(payload.force_cloud)

    history = [{"role": r["role"], "content": r["content"]} for r in prior_rows]
    requested_model = _get_default_local_model(payload.model_slug)

    async def event_stream() -> AsyncIterator[str]:
        event_queue: asyncio.Queue[str | None] = asyncio.Queue()

        async def emit(event: str, data: dict[str, Any]) -> None:
            await event_queue.put(_sse_event(event, data))

        async def on_status(stage: str, message: str) -> None:
            await emit("status", {"stage": stage, "message": message})

        async def _producer() -> None:
            route_path = decision.route_path
            start_time = time.perf_counter()
            first_token_time: float | None = None
            output_chunks: list[str] = []
            used_node_id = ""
            used_node_name = ""
            used_model = ""
            provider_name = ""
            redaction_counts: dict[str, int] = dict(decision.pii_counts)
            scaling_applied = False
            vault = RedactionVault()
            status_str = "ok"
            detail_safe = decision.reason
            hw_tps_override = 0.0
            hw_comp_override = 0

            try:
                await emit(
                    "meta",
                    {
                        "user_message_id": user_msg_id,
                        "route_path": route_path,
                        "reason": decision.reason,
                        "is_sensitive": decision.is_sensitive,
                        "pii_counts": decision.pii_counts,
                        "scaling_needed": decision.scaling_needed,
                        "estimated_tokens": decision.estimated_tokens,
                        "extracted_chars": extracted_chars_total,
                        "extracted_tokens": extracted_tokens_total,
                        "attached_files": attached_files_count,
                        "ocr_confidence": min_ocr_conf,
                        "verified_tools": verified_tools,
                        "verified_calculations": verified_summary,
                        "rag_sources": rag_sources,
                    },
                )

                if route_path == "BLOCKED":
                    status_str = "blocked"
                    msg = _blocked_message(decision.reason)
                    output_chunks.append(msg)
                    await emit("delta", {"text": msg})

                elif route_path == "MASKED_CLOUD_PROXY" and provider is not None:
                    await on_status("masking", "Applying Saudi PII redaction & linear financial scaling...")
                    try:
                        masked_messages: list[dict[str, str]] = []
                        for hm in history[-10:]:
                            masked_hist, vault = prepare_masked_payload(hm["content"], policies, vault=vault)
                            masked_messages.append({"role": hm["role"], "content": masked_hist})
                        masked_current, vault = prepare_masked_payload(full_user_input, policies, vault=vault)
                        if verified_tools:
                            if (
                                policies.get("pii_rules", {}).get("financial_scaling", True)
                                and not vault.scaling_applied
                            ):
                                vault.k_factor = vault.k_factor or generate_scaling_factor()
                                vault.scaling_applied = True
                            scaled_calc_xml = format_verified_calculations_xml(
                                verified_results,
                                tools_used=verified_tools,
                                k_factor=vault.k_factor if vault.scaling_applied else None,
                            )
                            scaled_calc_xml, vault = redact_pii(scaled_calc_xml, policies, vault=vault)
                            assert_no_raw_leaks(scaled_calc_xml, vault)
                            masked_current = f"{masked_current}\n\n{scaled_calc_xml}"
                        if rag_xml:
                            masked_rag, vault = prepare_masked_payload(rag_xml, policies, vault=vault)
                            masked_current = f"{masked_current}\n\n{masked_rag}"
                        if inbox_xml:
                            masked_inbox, vault = prepare_masked_payload(inbox_xml, policies, vault=vault)
                            masked_current = f"{masked_current}\n\n{masked_inbox}"

                        # Cross-segment sweep so any ORG/PERSON/TERM registered in a later segment
                        # is also masked everywhere inside earlier segments and history.
                        masked_current = sweep_vault_literals(masked_current, vault)
                        masked_messages = [
                            {"role": hm["role"], "content": sweep_vault_literals(hm["content"], vault)}
                            for hm in masked_messages
                        ]

                        # Final fail-closed check across the entire outbound payload
                        assert_no_raw_leaks(masked_current, vault)

                        scaling_applied = vault.scaling_applied
                        redaction_counts = vault.summary_counts()
                        sys_prompt = build_enterprise_system_prompt(
                            domain_mode=payload.domain_mode,
                            route_path="MASKED_CLOUD_PROXY",
                            scaling_applied=scaling_applied,
                            has_verified_math=bool(verified_tools),
                            has_rag=bool(rag_chunks),
                            low_ocr_warning=low_ocr_warning,
                            connected_email=connected_email_addr,
                            has_inbox_context=bool(inbox_xml),
                        )
                        cloud_payload = [
                            {"role": "system", "content": sys_prompt},
                            *masked_messages,
                            {"role": "user", "content": masked_current},
                        ]
                    except LeakDetectedError as leak_exc:
                        if explicit_cloud:
                            log_audit_event(
                                action="LEAK_ABORT_BLOCKED",
                                user_id=user["id"],
                                username=user["username"],
                                route_path="BLOCKED",
                                pii_counts=vault.summary_counts(),
                                scaling_applied=vault.scaling_applied,
                                payload_tokens=decision.estimated_tokens,
                                status="blocked",
                                detail_safe=str(leak_exc),
                            )
                            route_path = "BLOCKED"
                            status_str = "blocked"
                            detail_safe = f"leak_abort_cloud_blocked: {leak_exc}"
                            err_text = (
                                f"Cloud API aborted by Fail-Closed Privacy Gate ({leak_exc}). "
                                "Switch to Local or review Admin → Privacy & Proxy."
                            )
                            output_chunks.append(err_text)
                            await emit("meta", {"route_path": "BLOCKED", "reason": "leak_abort_cloud_blocked", "leak_abort": True})
                            await emit("delta", {"text": err_text})
                            await emit("error", {"message": err_text})
                        else:
                            log_audit_event(
                                action="LEAK_ABORT_FALLBACK",
                                user_id=user["id"],
                                username=user["username"],
                                route_path="LOCAL_LAN",
                                pii_counts=vault.summary_counts(),
                                scaling_applied=vault.scaling_applied,
                                payload_tokens=decision.estimated_tokens,
                                status="blocked",
                                detail_safe=str(leak_exc),
                            )
                            route_path = "LOCAL_LAN"
                            detail_safe = "leak_abort_fallback_local"
                            await emit(
                                "meta",
                                {
                                    "route_path": "LOCAL_LAN",
                                    "reason": "leak_abort_fallback_local",
                                    "leak_abort": True,
                                },
                            )
                    else:
                        provider_name = provider["name"]
                        used_model = provider["model_name"]
                        await emit(
                            "meta",
                            {
                                "route_path": "MASKED_CLOUD_PROXY",
                                "provider_name": provider_name,
                                "model_used": used_model,
                                "pii_counts": redaction_counts,
                                "scaling_applied": scaling_applied,
                            },
                        )
                        is_admin = user.get("role") == "admin"
                        include_outbound_preview = is_admin and bool(
                            payload.debug_outbound_payload or policies.get("debug_outbound_payload", False)
                        )
                        receipt_event_data: dict[str, Any] = {
                            "route_path": "MASKED_CLOUD_PROXY",
                            "provider_name": provider_name,
                            "model_used": used_model,
                            "pii_counts": redaction_counts,
                            "scaling_applied": scaling_applied,
                        }
                        if include_outbound_preview:
                            parts: list[str] = []
                            for hm in masked_messages:
                                role_lbl = hm["role"].upper()
                                parts.append(f"[{role_lbl}]\n{hm['content']}")
                            parts.append(f"[USER]\n{masked_current}")
                            # Ephemeral in-memory only — NEVER written to SQLite audit_logs or messages, never contains k
                            receipt_event_data["outbound_masked_preview"] = "\n\n---\n\n".join(parts)[:50000]
                        await emit("redaction_receipt", receipt_event_data)
                        await on_status(
                            "cloud_connecting",
                            f"Sending masked payload to {provider_name} ({used_model})...",
                        )
                        api_key = decrypt_secret(provider["api_key_encrypted"])
                        rehydrator = StreamRehydrator(vault)
                        model_override: dict[str, str] = {}
                        async for raw_chunk in stream_cloud_completion(
                            provider,
                            api_key,
                            cloud_payload,
                            on_status=on_status,
                            model_override_out=model_override,
                        ):
                            if model_override.get("model") and model_override["model"] != used_model:
                                used_model = model_override["model"]
                                await emit(
                                    "meta",
                                    {"route_path": "MASKED_CLOUD_PROXY", "model_used": used_model},
                                )
                            clean_chunk = rehydrator.feed(raw_chunk)
                            if clean_chunk:
                                if first_token_time is None:
                                    first_token_time = time.perf_counter()
                                output_chunks.append(clean_chunk)
                                await emit("delta", {"text": clean_chunk})
                        tail = rehydrator.flush()
                        if tail:
                            output_chunks.append(tail)
                            await emit("delta", {"text": tail})

                if route_path == "DIRECT_CLOUD" and provider is not None:
                    provider_name = provider["name"]
                    used_model = provider["model_name"]
                    await on_status(
                        "cloud_connecting",
                        f"Connecting to {provider_name} ({used_model})...",
                    )
                    api_key = decrypt_secret(provider["api_key_encrypted"])
                    direct_input = full_user_input
                    if verified_xml_local:
                        direct_input = f"{direct_input}\n\n{verified_xml_local}"
                    if rag_xml:
                        direct_input = f"{direct_input}\n\n{rag_xml}"
                    if inbox_xml:
                        direct_input = f"{direct_input}\n\n{inbox_xml}"
                    sys_prompt = build_enterprise_system_prompt(
                        domain_mode=payload.domain_mode,
                        route_path="DIRECT_CLOUD",
                        has_verified_math=bool(verified_tools),
                        has_rag=bool(rag_chunks),
                        low_ocr_warning=low_ocr_warning,
                        connected_email=connected_email_addr,
                        has_inbox_context=bool(inbox_xml),
                    )
                    cloud_payload = [
                        {"role": "system", "content": sys_prompt},
                        *history[-12:],
                        {"role": "user", "content": direct_input},
                    ]
                    model_override = {}
                    async for chunk in stream_cloud_completion(
                        provider,
                        api_key,
                        cloud_payload,
                        on_status=on_status,
                        model_override_out=model_override,
                    ):
                        if model_override.get("model") and model_override["model"] != used_model:
                            used_model = model_override["model"]
                            await emit("meta", {"route_path": "DIRECT_CLOUD", "model_used": used_model})
                        if first_token_time is None:
                            first_token_time = time.perf_counter()
                        output_chunks.append(chunk)
                        await emit("delta", {"text": chunk})

                if route_path == "LOCAL_LAN":
                    local_input = full_user_input
                    if verified_xml_local:
                        # Inject verified Python Decimal math at BOTH top AND bottom so local models never lose totals
                        local_input = (
                            f"{verified_xml_local}\n\n"
                            f"{local_input}\n\n"
                            f"COPY EXACT VERIFIED FIGURES BELOW VERBATIM (DO NOT RECOMPUTE):\n"
                            f"{verified_xml_local}"
                        )
                    if rag_xml:
                        local_input = f"{local_input}\n\n{rag_xml}"
                    if inbox_xml:
                        local_input = f"{local_input}\n\n{inbox_xml}"
                    sys_prompt = build_enterprise_system_prompt(
                        domain_mode=payload.domain_mode,
                        route_path="LOCAL_LAN",
                        has_verified_math=bool(verified_tools),
                        has_rag=bool(rag_chunks),
                        low_ocr_warning=low_ocr_warning,
                        connected_email=connected_email_addr,
                        has_inbox_context=bool(inbox_xml),
                    )
                    local_messages = [
                        {"role": "system", "content": sys_prompt},
                        *history[-10:],
                        {"role": "user", "content": local_input},
                    ]
                    excluded_nodes: set[str] = set()
                    succeeded = False
                    last_err = ""

                    for _attempt in range(3):
                        async def _on_q(pos: int) -> None:
                            await emit("queue", {"queue_position": pos})
                            await on_status("queued", f"Queued for local GPU (position #{pos})...")

                        node = await scheduler.acquire_node_with_queue(
                            requested_model=requested_model,
                            exclude_node_ids=excluded_nodes,
                            preferred_node_id=payload.preferred_node_id,
                            timeout_seconds=60.0,
                            on_queue_position=_on_q,
                        )

                        if node is None:
                            status_str = "error"
                            err_msg = (
                                "No local model runner or LAN Worker laptop is currently online. "
                                "Open Local Models (النماذج المحلية) to download/import a .gguf model on this PC, "
                                "or Connect Devices (ربط الأجهزة) to pair a friend's laptop."
                            )
                            output_chunks.append(err_msg)
                            await emit("delta", {"text": err_msg})
                            await emit("error", {"message": err_msg})
                            break

                        used_node_id = node["id"]
                        used_node_name = node["display_name"]
                        used_model = requested_model or node.get("loaded_model") or "local-gguf"
                        await emit(
                            "node",
                            {
                                "node_id": used_node_id,
                                "node_name": used_node_name,
                                "backend": node["backend"],
                                "model": used_model,
                            },
                        )
                        await on_status("local_generating", f"Running {used_model} on {used_node_name}...")
                        got_first = False
                        released = False
                        node_start = time.perf_counter()
                        try:
                            async for chunk in stream_worker_completion(
                                node,
                                local_messages,
                                model_filename=requested_model,
                                on_status=on_status,
                            ):
                                if not got_first:
                                    got_first = True
                                    if first_token_time is None:
                                        first_token_time = time.perf_counter()
                                output_chunks.append(chunk)
                                await emit("delta", {"text": chunk})
                            elapsed_node = max(0.05, time.perf_counter() - node_start)
                            comp_toks = estimate_tokens("".join(output_chunks))
                            node_tps = comp_toks / elapsed_node if comp_toks > 0 else None
                            if used_node_id == SELF_NODE_ID:
                                hw_m = local_runtime.last_request_metrics or {}
                                hw_tps = float(hw_m.get("tps") or 0.0)
                                hw_comp = int(hw_m.get("completion_tokens") or 0)
                                if hw_tps > 0:
                                    hw_tps_override = hw_tps
                                    node_tps = hw_tps
                                if hw_comp > 0:
                                    hw_comp_override = hw_comp
                                    comp_toks = hw_comp
                            scheduler.release_node(
                                used_node_id,
                                latency_ms=int(elapsed_node * 1000),
                                tokens_per_sec=node_tps,
                                loaded_model=used_model,
                            )
                            released = True
                            succeeded = True
                            break
                        except Exception as exc:
                            last_err = str(exc)
                            scheduler.release_node(used_node_id)
                            released = True
                            if got_first:
                                status_str = "error"
                                msg = f"\n\nStream interrupted: {last_err}"
                                output_chunks.append(msg)
                                await emit("delta", {"text": msg})
                                await emit("error", {"message": f"Stream interrupted: {last_err}"})
                                break
                            excluded_nodes.add(used_node_id)
                            continue
                        finally:
                            # Guarantee slot release even on CancelledError / GeneratorExit
                            if not released:
                                scheduler.release_node(used_node_id)

                    if not succeeded and last_err and not output_chunks:
                        status_str = "error"
                        fail_msg = f"Local LAN worker inference failed after failover retries: {last_err}"
                        output_chunks.append(fail_msg)
                        await emit("delta", {"text": fail_msg})
                        await emit("error", {"message": fail_msg})

                # Never silently finish with zero output on "ok"
                if status_str == "ok" and not output_chunks:
                    status_str = "error"
                    empty_msg = (
                        f"Model '{used_model or 'unknown'}' completed with an empty response. "
                        "Check model compatibility, provider status, or retry."
                    )
                    detail_safe = "empty_model_response"
                    output_chunks.append(empty_msg)
                    await emit("delta", {"text": empty_msg})
                    await emit("error", {"message": empty_msg})

            except asyncio.CancelledError:
                status_str = "cancelled"
                detail_safe = "client_disconnected"
                raise
            except Exception as exc:
                status_str = "error"
                raw_err = str(exc)[:260]
                if route_path in ("MASKED_CLOUD_PROXY", "DIRECT_CLOUD"):
                    detail_safe = f"Cloud API failed: {raw_err} — switch to Local or fix Provider settings in Admin → Cloud Providers."
                else:
                    detail_safe = f"Inference error: {raw_err}"
                visible_chunk = f"\n\n{detail_safe}" if output_chunks else detail_safe
                output_chunks.append(visible_chunk)
                await emit("delta", {"text": visible_chunk})
                await emit("error", {"message": detail_safe})
            finally:
                vault.wipe()

                total_elapsed = max(0.01, time.perf_counter() - start_time)
                ttft_ms = (
                    int((first_token_time - start_time) * 1000)
                    if first_token_time
                    else int(total_elapsed * 1000)
                )
                final_text = "".join(output_chunks)
                asst_msg_id = str(uuid.uuid4())
                created_drafts: list[dict[str, Any]] = []
                if final_text and "<SIYAJ_EMAIL_DRAFT>" in final_text:
                    clean_text, parsed_drafts = email_agent.parse_and_strip_email_drafts(final_text)
                    final_text = clean_text
                    for pd in parsed_drafts:
                        try:
                            saved_draft = email_agent.create_email_draft(
                                user["id"],
                                to_addresses=pd["to_addresses"],
                                cc_addresses=pd["cc_addresses"],
                                subject=pd["subject"],
                                body_text=pd["body_text"],
                                conversation_id=payload.conversation_id,
                                message_id=asst_msg_id,
                                in_reply_to_message_id=pd.get("in_reply_to_message_id"),
                            )
                            created_drafts.append(saved_draft)
                            await emit("email_draft_created", {"message_id": asst_msg_id, "draft": saved_draft})
                        except Exception:
                            pass

                if status_str == "error":
                    comp_tokens = 0
                    tps = 0.0
                else:
                    comp_tokens = hw_comp_override if hw_comp_override > 0 else (estimate_tokens(final_text) if final_text else 0)
                    gen_window = max(0.05, time.perf_counter() - (first_token_time or start_time))
                    tps = round(hw_tps_override, 2) if hw_tps_override > 0 else (round(comp_tokens / gen_window, 2) if comp_tokens > 0 else 0.0)

                receipt_meta = {
                    "extracted_chars": extracted_chars_total,
                    "extracted_tokens": extracted_tokens_total,
                    "attached_files": attached_files_count,
                    "node_name": used_node_name,
                    "provider_name": provider_name,
                    "scaling_applied": scaling_applied,
                    "verified_tools": verified_tools,
                    "verified_calculations": verified_summary,
                    "rag_sources": rag_sources,
                    "ocr_confidence": min_ocr_conf,
                }
                if final_text or status_str != "cancelled":
                    with db_session() as conn:
                        conn.execute(
                            """
                            INSERT INTO messages (
                                id, conversation_id, role, content, attachments_json, route_path, node_id, model_used,
                                redaction_summary_json, ttft_ms, tokens_per_sec, prompt_tokens,
                                completion_tokens, created_at
                            ) VALUES (?, ?, 'assistant', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (
                                asst_msg_id,
                                payload.conversation_id,
                                final_text,
                                json.dumps(receipt_meta, ensure_ascii=False),
                                route_path,
                                used_node_id,
                                used_model,
                                json.dumps(redaction_counts, ensure_ascii=False),
                                ttft_ms,
                                tps,
                                decision.estimated_tokens,
                                comp_tokens,
                                utc_now_iso(),
                            ),
                        )
                        conn.execute(
                            "UPDATE conversations SET updated_at = ? WHERE id = ?",
                            (utc_now_iso(), payload.conversation_id),
                        )

                log_audit_event(
                    action="CHAT_COMPLETION",
                    user_id=user["id"],
                    username=user["username"],
                    route_path=route_path,
                    node_id=used_node_id,
                    provider_name=provider_name,
                    pii_counts=redaction_counts,
                    scaling_applied=scaling_applied,
                    payload_tokens=decision.estimated_tokens + comp_tokens,
                    latency_ms=int(total_elapsed * 1000),
                    tokens_per_sec=tps,
                    status=status_str,
                    detail_safe=f"{detail_safe} | model={used_model} | doc_chars={extracted_chars_total} | tools={','.join(verified_tools)} | rag={len(rag_sources)}",
                )

                await emit(
                    "done",
                    {
                        "message_id": asst_msg_id,
                        "status": status_str,
                        "clean_content": final_text if created_drafts else None,
                        "email_drafts": created_drafts,
                        "route_path": route_path,
                        "node_id": used_node_id,
                        "node_name": used_node_name,
                        "model_used": used_model,
                        "provider_name": provider_name,
                        "redaction_summary": redaction_counts,
                        "scaling_applied": scaling_applied,
                        "extracted_chars": extracted_chars_total,
                        "extracted_tokens": extracted_tokens_total,
                        "attached_files": attached_files_count,
                        "verified_tools": verified_tools,
                        "verified_calculations": verified_summary,
                        "rag_sources": rag_sources,
                        "ocr_confidence": min_ocr_conf,
                        "ttft_ms": ttft_ms,
                        "tokens_per_sec": tps,
                        "prompt_tokens": decision.estimated_tokens,
                        "completion_tokens": comp_tokens,
                    },
                )
                await event_queue.put(None)

        producer_task = asyncio.create_task(_producer())
        try:
            while True:
                item = await event_queue.get()
                if item is None:
                    break
                yield item
        finally:
            if not producer_task.done():
                producer_task.cancel()
                try:
                    await producer_task
                except (asyncio.CancelledError, Exception):
                    pass

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
