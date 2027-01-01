import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Check,
  ChevronDown,
  ChevronRight,
  Code2,
  Eye,
  FileText,
  Mail,
  Play,
  Shield,
  ShieldAlert,
  ShieldCheck,
  Square,
  Upload,
  X,
} from "lucide-react";
import {
  apiRequest,
  EmailDraftItem,
  PrivacyDiffSegment,
  streamWarRoomRun,
  VerificationReport,
  VerifiedFact,
  WarRoomDecisionBrief,
  WarRoomRiskItem,
  WarRoomStageEvent,
} from "../lib/api";
import { useApp } from "../store/appStore";
import { WorkspaceNavHeader } from "../components/layout/WorkspaceNavHeader";
import { VerifiedNumberText } from "../components/ui/VerifiedNumberText";
import { EmailDraftCard } from "../components/chat/EmailDraftCard";

interface StageState {
  key: string;
  order: number;
  titleKey: "warRoomStageExtract" | "warRoomStagePrivacy" | "warRoomStageRisk" | "warRoomStageStrategy" | "warRoomStageVerify";
  status: "idle" | "running" | "ok" | "masked" | "verified" | "flagged" | "error";
  duration_ms: number;
  model_used?: string;
  tokens_per_sec?: number;
  context_used?: number;
  context_max?: number;
  data?: WarRoomStageEvent;
}

const INITIAL_STAGES: StageState[] = [
  { key: "extract_and_math", order: 1, titleKey: "warRoomStageExtract", status: "idle", duration_ms: 0 },
  { key: "privacy_xray", order: 2, titleKey: "warRoomStagePrivacy", status: "idle", duration_ms: 0 },
  { key: "risk_analyst", order: 3, titleKey: "warRoomStageRisk", status: "idle", duration_ms: 0 },
  { key: "decision_strategist", order: 4, titleKey: "warRoomStageStrategy", status: "idle", duration_ms: 0 },
  { key: "number_verifier", order: 5, titleKey: "warRoomStageVerify", status: "idle", duration_ms: 0 },
];

const pillClass = (status: string): string => {
  switch (status) {
    case "verified":
    case "VERIFIED":
    case "ok":
      return "text-[#10B981] border-[#10B981]/30 bg-[rgba(16,185,129,0.10)]";
    case "masked":
    case "MASKED":
    case "HIGH":
    case "MEDIUM":
      return "text-[#F59E0B] border-[#F59E0B]/30 bg-[rgba(245,158,11,0.10)]";
    case "flagged":
    case "FLAGGED":
    case "CRITICAL":
    case "error":
      return "text-[#EF4444] border-[#EF4444]/30 bg-[rgba(239,68,68,0.10)]";
    default:
      return "text-txtsecondary border-subtle bg-elevated";
  }
};

export const WarRoomView: React.FC = () => {
  const { lang, telemetry, selectedModel, setSelectedModel, selectedNodeId, notify, t } = useApp();
  const [files, setFiles] = useState<File[]>([]);
  const [objective, setObjective] = useState("");
  const [routingMode, setRoutingMode] = useState<"local" | "cloud">("local");
  const [availableModels, setAvailableModels] = useState<Array<{ value: string; label: string }>>([]);
  const [xrayOpen, setXrayOpen] = useState(true);
  const [running, setRunning] = useState(false);
  const [runId, setRunId] = useState("");
  const [stages, setStages] = useState<StageState[]>(INITIAL_STAGES);
  const [expandedJson, setExpandedJson] = useState<Record<string, boolean>>({});
  const [factsOpen, setFactsOpen] = useState(true);
  const [verifiedFacts, setVerifiedFacts] = useState<VerifiedFact[]>([]);
  const [highlightedFactId, setHighlightedFactId] = useState<string>("");
  const [risks, setRisks] = useState<WarRoomRiskItem[]>([]);
  const [decisionBrief, setDecisionBrief] = useState<WarRoomDecisionBrief | null>(null);
  const [verifReport, setVerifReport] = useState<VerificationReport | null>(null);
  const [xrayData, setXrayData] = useState<{
    entities_by_type: Record<string, number>;
    total_entities_masked: number;
    original_bytes: number;
    masked_bytes: number;
    scaling_applied: boolean;
    outbound_leakage: number;
    diff_segments: PrivacyDiffSegment[];
    original_preview: string;
    masked_preview: string;
  } | null>(null);
  const [draft, setDraft] = useState<EmailDraftItem | null>(null);
  const [draftingEmail, setDraftingEmail] = useState(false);
  const [liveTelemetry, setLiveTelemetry] = useState<{
    durationMs: number;
    tps: number;
    ctxUsed: number;
    ctxMax: number;
    activeModel: string;
  }>({ durationMs: 0, tps: 0, ctxUsed: 0, ctxMax: 0, activeModel: "" });

  const abortRef = useRef<AbortController | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const factRowRefs = useRef<Record<string, HTMLTableRowElement | null>>({});

  const cloudDisabledReason = telemetry?.global_airgap
    ? t("cloudBlockedAirgap")
    : telemetry && !telemetry.cloud_ready
    ? t("cloudBlockedNoProvider")
    : "";

  const loadModels = useCallback(async () => {
    try {
      const localSt = await apiRequest<{
        ollama_models: Array<{ name: string; slug: string }>;
        models: Array<{ slug: string; filename: string; display_name: string; is_cached: boolean }>;
      }>("/api/v1/local/status");
      const opts: Array<{ value: string; label: string }> = [];
      for (const m of localSt.models || []) {
        if (m.is_cached) opts.push({ value: m.filename, label: m.display_name });
      }
      for (const om of localSt.ollama_models || []) {
        opts.push({ value: om.slug, label: `Ollama · ${om.name}` });
      }
      setAvailableModels(opts);
    } catch {
      // silent
    }
  }, []);

  useEffect(() => {
    void loadModels();
  }, [loadModels]);

  const handleFactClick = (factId: string) => {
    setFactsOpen(true);
    setHighlightedFactId(factId);
    window.setTimeout(() => {
      factRowRefs.current[factId]?.scrollIntoView({ behavior: "smooth", block: "center" });
    }, 60);
    window.setTimeout(() => {
      setHighlightedFactId((cur) => (cur === factId ? "" : cur));
    }, 3200);
  };

  const handleRun = async () => {
    if (files.length === 0) {
      notify(t("warRoomDropHint"), "warn");
      return;
    }
    if (routingMode === "cloud" && cloudDisabledReason) {
      notify(cloudDisabledReason, "warn");
      return;
    }

    setRunning(true);
    setRunId("");
    setDraft(null);
    setRisks([]);
    setDecisionBrief(null);
    setVerifReport(null);
    setVerifiedFacts([]);
    setXrayData(null);
    setStages(INITIAL_STAGES);
    setLiveTelemetry({ durationMs: 0, tps: 0, ctxUsed: 0, ctxMax: 0, activeModel: selectedModel || "" });

    const form = new FormData();
    for (const f of files) form.append("files", f);
    form.append("objective", objective.trim());
    form.append("routing_mode", routingMode);
    form.append("model_slug", selectedModel || "");
    form.append("preferred_node_id", selectedNodeId || "");
    form.append("language", lang);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await streamWarRoomRun(
        form,
        {
          onRunStart: (d) => setRunId(d.run_id),
          onStageStart: (d) => {
            setStages((prev) =>
              prev.map((s) => (s.key === d.stage ? { ...s, status: "running" } : s))
            );
          },
          onStageComplete: (d) => {
            setStages((prev) =>
              prev.map((s) =>
                s.key === d.stage
                  ? {
                      ...s,
                      status: (d.status as StageState["status"]) || "ok",
                      duration_ms: Number(d.duration_ms || 0),
                      model_used: d.model_used || s.model_used,
                      tokens_per_sec: d.tokens_per_sec ?? s.tokens_per_sec,
                      context_used: d.context_used ?? s.context_used,
                      context_max: d.context_max ?? s.context_max,
                      data: d,
                    }
                  : s
              )
            );
            setLiveTelemetry((prev) => ({
              durationMs: prev.durationMs + Number(d.duration_ms || 0),
              tps: d.tokens_per_sec && d.tokens_per_sec > 0 ? d.tokens_per_sec : prev.tps,
              ctxUsed: d.context_used && d.context_used > prev.ctxUsed ? d.context_used : prev.ctxUsed,
              ctxMax: d.context_max && d.context_max > prev.ctxMax ? d.context_max : prev.ctxMax,
              activeModel: d.model_used || prev.activeModel,
            }));

            if (d.stage === "extract_and_math" && Array.isArray(d.verified_facts)) {
              setVerifiedFacts(d.verified_facts);
            } else if (d.stage === "privacy_xray") {
              setXrayData({
                entities_by_type: d.entities_by_type || {},
                total_entities_masked: Number(d.total_entities_masked || 0),
                original_bytes: Number(d.original_bytes || 0),
                masked_bytes: Number(d.masked_bytes || 0),
                scaling_applied: Boolean(d.scaling_applied),
                outbound_leakage: Number(d.outbound_leakage || 0),
                diff_segments: d.diff_segments || [],
                original_preview: String(d.original_preview || ""),
                masked_preview: String(d.masked_preview || ""),
              });
            } else if (d.stage === "risk_analyst" && Array.isArray(d.risks)) {
              setRisks(d.risks);
            } else if (d.stage === "decision_strategist" && d.decision_brief) {
              setDecisionBrief(d.decision_brief);
            } else if (d.stage === "number_verifier" && d.verification_report) {
              setVerifReport(d.verification_report);
            }
          },
          onRunComplete: (d) => {
            const telem = (d.telemetry || {}) as Record<string, unknown>;
            if (telem.total_duration_ms) {
              setLiveTelemetry((prev) => ({
                ...prev,
                durationMs: Number(telem.total_duration_ms || prev.durationMs),
                tps: Number(telem.tokens_per_sec || prev.tps),
                activeModel: String(telem.model_used || prev.activeModel),
              }));
            }
            notify(
              d.verification_status === "VERIFIED"
                ? `${t("warRoomTitle")} — ${t("statusVerified")}`
                : `${t("warRoomTitle")} — ${t("statusFlagged")}`,
              d.verification_status === "VERIFIED" ? "success" : "warn"
            );
          },
          onError: (err) => {
            notify(err.message || "War Room error", "error");
            if (err.stage) {
              setStages((prev) =>
                prev.map((s) => (s.key === err.stage ? { ...s, status: "error" } : s))
              );
            }
          },
        },
        controller.signal
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        notify(err instanceof Error ? err.message : "War Room failed", "error");
      }
    } finally {
      setRunning(false);
      abortRef.current = null;
    }
  };

  const handleDraftEmail = async () => {
    if (!decisionBrief) return;
    setDraftingEmail(true);
    try {
      const em = decisionBrief.action_email || {
        to: [],
        subject: `Decision & Negotiation Brief — ${files.map((f) => f.name).join(", ").slice(0, 60)}`,
        body: `${decisionBrief.executive_summary}\n\n${decisionBrief.recommendation}`,
      };
      const created = await apiRequest<EmailDraftItem>("/api/v1/war-room/draft-email", {
        method: "POST",
        body: JSON.stringify({
          run_id: runId,
          to_addresses: em.to || [],
          cc_addresses: [],
          subject: em.subject || "SIYAJ War Room Action Email",
          body_text: em.body || decisionBrief.executive_summary || "Action required.",
        }),
      });
      setDraft(created);
      notify(t("emailDraftHeader"), "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to create draft", "error");
    } finally {
      setDraftingEmail(false);
    }
  };

  const entityEntries = xrayData
    ? Object.entries(xrayData.entities_by_type).filter(([, v]) => v > 0)
    : [];

  return (
    <div className="h-screen flex flex-col bg-canvas text-txtprimary overflow-hidden">
      <WorkspaceNavHeader
        rightSlot={
          <button
            type="button"
            onClick={() => setXrayOpen((v) => !v)}
            className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border text-[11px] font-mono transition-colors ${
              xrayOpen
                ? "border-[#F59E0B]/40 bg-[rgba(245,158,11,0.10)] text-[#F59E0B]"
                : "border-subtle bg-surface text-txtsecondary hover:text-txtprimary"
            }`}
          >
            <Eye size={12} strokeWidth={1.5} />
            <span>{t("warRoomXRayToggle")}</span>
          </button>
        }
      />

      {/* Top Execution Bar */}
      <div className="shrink-0 border-b border-subtle bg-surface px-4 py-2.5 flex flex-wrap items-center gap-2.5">
        <input
          ref={fileInputRef}
          type="file"
          multiple
          accept=".pdf,.xlsx,.csv,.docx,.txt,.md,.png,.jpg,.jpeg,.webp"
          className="hidden"
          onChange={(e) => {
            if (e.target.files) setFiles(Array.from(e.target.files));
          }}
        />
        <button
          type="button"
          onClick={() => fileInputRef.current?.click()}
          className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-md border border-dashed border-strong bg-inputbg text-xs text-txtsecondary hover:text-txtprimary hover:border-txtmuted"
        >
          <Upload size={13} strokeWidth={1.5} />
          <span className="max-w-[160px] truncate">
            {files.length > 0 ? `${files.length} file(s)` : t("attachFile")}
          </span>
        </button>

        {files.length > 0 && (
          <div className="flex items-center gap-1 flex-wrap">
            {files.map((f, idx) => (
              <span
                key={`${f.name}-${idx}`}
                className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-subtle bg-elevated text-[10px] font-mono text-txtsecondary"
              >
                <FileText size={10} strokeWidth={1.5} />
                <span className="max-w-[110px] truncate">{f.name}</span>
                <button
                  type="button"
                  onClick={() => setFiles((prev) => prev.filter((_, i) => i !== idx))}
                  className="text-txtmuted hover:text-txtprimary"
                >
                  <X size={10} strokeWidth={1.5} />
                </button>
              </span>
            ))}
          </div>
        )}

        <input
          value={objective}
          onChange={(e) => setObjective(e.target.value)}
          placeholder={t("warRoomObjectivePlaceholder")}
          dir="auto"
          className="flex-1 min-w-[200px] h-8 px-3 rounded-md border border-subtle bg-inputbg text-xs text-txtprimary placeholder:text-txtmuted focus:outline-none focus:border-strong"
        />

        {/* Routing Pill */}
        <div className="inline-flex rounded-md border border-subtle bg-inputbg p-0.5 text-[11px] font-mono">
          <button
            type="button"
            onClick={() => setRoutingMode("local")}
            className={`px-2 py-0.5 rounded ${
              routingMode === "local"
                ? "bg-[rgba(16,185,129,0.14)] text-[#10B981]"
                : "text-txtsecondary hover:text-txtprimary"
            }`}
          >
            {t("modeLocal")}
          </button>
          <button
            type="button"
            disabled={Boolean(cloudDisabledReason)}
            title={cloudDisabledReason || undefined}
            onClick={() => setRoutingMode("cloud")}
            className={`px-2 py-0.5 rounded disabled:opacity-35 disabled:cursor-not-allowed ${
              routingMode === "cloud"
                ? "bg-[rgba(245,158,11,0.14)] text-[#F59E0B]"
                : "text-txtsecondary hover:text-txtprimary"
            }`}
          >
            {t("routeMasked")}
          </button>
        </div>

        <select
          value={selectedModel}
          onChange={(e) => setSelectedModel(e.target.value)}
          className="h-8 max-w-[165px] px-2 rounded-md border border-subtle bg-inputbg text-[11px] font-mono text-txtprimary focus:outline-none focus:border-strong"
        >
          <option value="">{t("modelAuto")}</option>
          {availableModels.map((m) => (
            <option key={m.value} value={m.value}>
              {m.label}
            </option>
          ))}
        </select>

        {running ? (
          <button
            type="button"
            onClick={() => abortRef.current?.abort()}
            className="inline-flex items-center gap-1.5 h-8 px-3 rounded-md border border-[#EF4444]/40 bg-[rgba(239,68,68,0.10)] text-[#EF4444] text-xs font-medium"
          >
            <Square size={12} strokeWidth={1.5} />
            <span>{t("stop")}</span>
          </button>
        ) : (
          <button
            type="button"
            onClick={() => void handleRun()}
            disabled={files.length === 0}
            className="inline-flex items-center gap-1.5 h-8 px-3.5 rounded-md bg-ctabg text-ctatext text-xs font-medium hover:opacity-90 disabled:opacity-40"
          >
            <Play size={12} strokeWidth={1.5} />
            <span>{t("warRoomRunBtn")}</span>
          </button>
        )}

        {/* Live Telemetry Readout */}
        <div className="flex items-center gap-3 text-[11px] font-mono tabular-nums text-txtmuted ms-auto">
          <span>{liveTelemetry.durationMs}ms</span>
          <span>{liveTelemetry.tps > 0 ? `${liveTelemetry.tps.toFixed(1)} tok/s` : "-- tok/s"}</span>
          <span>
            ctx {liveTelemetry.ctxUsed || 0} / {liveTelemetry.ctxMax || "--"}
          </span>
        </div>
      </div>

      {/* Main Split Body */}
      <div className="flex-1 flex min-h-0 overflow-hidden">
        {/* Left/Main Workspace */}
        <div className="flex-1 overflow-y-auto p-5 space-y-5 min-w-0">
          <div className="flex items-center justify-between gap-3 flex-wrap">
            <div>
              <h1 className="text-base font-semibold tracking-[-0.02em] text-txtprimary">{t("warRoomTitle")}</h1>
              <p className="text-xs text-txtsecondary">{t("warRoomDesc")}</p>
            </div>
            {verifReport && (
              <span className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded border font-mono text-[11px] tabular-nums ${pillClass(verifReport.status)}`}>
                {verifReport.status === "VERIFIED" ? (
                  <ShieldCheck size={13} strokeWidth={1.5} />
                ) : (
                  <ShieldAlert size={13} strokeWidth={1.5} />
                )}
                <span>{verifReport.status === "VERIFIED" ? t("statusVerified") : t("statusFlagged")}</span>
                <span>
                  ({verifReport.verified_count}/{verifReport.total_numbers_checked})
                </span>
              </span>
            )}
          </div>

          {/* 5-Stage Sequential Execution Trace */}
          <div className="space-y-2">
            {stages.map((st) => {
              const jsonOpen = Boolean(expandedJson[st.key]);
              return (
                <div key={st.key} className="rounded-md border border-subtle bg-surface overflow-hidden">
                  <div className="px-3.5 py-2 flex items-center justify-between gap-2 text-xs">
                    <div className="flex items-center gap-2.5 min-w-0">
                      <span
                        className={`w-2 h-2 rounded-full shrink-0 ${
                          st.status === "verified" || st.status === "ok"
                            ? "bg-[#10B981]"
                            : st.status === "masked"
                            ? "bg-[#F59E0B]"
                            : st.status === "flagged" || st.status === "error"
                            ? "bg-[#EF4444]"
                            : st.status === "running"
                            ? "bg-txtprimary"
                            : "bg-strong"
                        }`}
                      />
                      <span className="font-medium text-txtprimary truncate">{t(st.titleKey)}</span>
                      {st.model_used && (
                        <span className="px-1.5 py-0.5 rounded border border-subtle bg-inputbg text-[10px] font-mono text-txtmuted truncate max-w-[160px]">
                          {st.model_used}
                        </span>
                      )}
                    </div>
                    <div className="flex items-center gap-2.5 shrink-0 font-mono text-[11px] tabular-nums">
                      {st.tokens_per_sec && st.tokens_per_sec > 0 ? (
                        <span className="text-txtmuted">{st.tokens_per_sec.toFixed(1)} tok/s</span>
                      ) : null}
                      {st.duration_ms > 0 && <span className="text-txtsecondary">{st.duration_ms}ms</span>}
                      <span className={`px-1.5 py-0.5 rounded border text-[10px] uppercase ${pillClass(st.status)}`}>
                        {st.status}
                      </span>
                      {st.data && (
                        <button
                          type="button"
                          onClick={() => setExpandedJson((prev) => ({ ...prev, [st.key]: !prev[st.key] }))}
                          className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded border border-subtle bg-inputbg text-[10px] text-txtsecondary hover:text-txtprimary"
                        >
                          <Code2 size={10} strokeWidth={1.5} />
                          <span>{t("warRoomInspectJson")}</span>
                        </button>
                      )}
                    </div>
                  </div>
                  {jsonOpen && st.data && (
                    <pre
                      dir="ltr"
                      className="max-h-56 overflow-auto p-3 border-t border-subtle bg-inputbg font-mono text-[10px] leading-relaxed text-txtsecondary"
                    >
                      {JSON.stringify(st.data, null, 2)}
                    </pre>
                  )}
                </div>
              );
            })}
          </div>

          {/* Decision Brief */}
          {decisionBrief && (
            <div className="rounded-lg border border-subtle bg-surface overflow-hidden">
              <div className="px-4 py-3 border-b border-subtle flex items-center justify-between gap-2 flex-wrap">
                <div className="flex items-center gap-2">
                  <ShieldCheck size={15} strokeWidth={1.5} className="text-[#10B981]" />
                  <h2 className="text-sm font-semibold text-txtprimary">{t("warRoomDecisionBrief")}</h2>
                  {decisionBrief.winner && (
                    <span className="px-2 py-0.5 rounded border border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981] text-[11px] font-mono">
                      {decisionBrief.winner}
                    </span>
                  )}
                </div>
                <button
                  type="button"
                  disabled={draftingEmail}
                  onClick={() => void handleDraftEmail()}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-ctabg text-ctatext text-xs font-medium hover:opacity-90 disabled:opacity-50"
                >
                  <Mail size={12} strokeWidth={1.5} />
                  <span>{t("warRoomDraftEmail")}</span>
                </button>
              </div>

              <div className="p-4 space-y-4 text-xs leading-relaxed">
                <div className="text-txtprimary text-sm">
                  <VerifiedNumberText
                    text={decisionBrief.executive_summary}
                    flaggedNumbers={verifReport?.flagged_numbers}
                    onFactClick={handleFactClick}
                    unverifiedLabel={t("statusUnverified")}
                  />
                </div>

                {decisionBrief.recommendation && (
                  <div className="p-3 rounded-md border border-subtle bg-inputbg text-txtsecondary">
                    <div className="text-[10px] font-mono uppercase text-txtmuted mb-1">Recommendation</div>
                    <VerifiedNumberText
                      text={decisionBrief.recommendation}
                      flaggedNumbers={verifReport?.flagged_numbers}
                      onFactClick={handleFactClick}
                      unverifiedLabel={t("statusUnverified")}
                    />
                  </div>
                )}

                <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
                  {decisionBrief.trade_offs?.length > 0 && (
                    <div className="p-3 rounded-md border border-subtle bg-inputbg space-y-1.5">
                      <div className="text-[10px] font-mono uppercase text-txtmuted">Trade-Offs</div>
                      <ul className="space-y-1 list-disc ps-4 text-txtsecondary">
                        {decisionBrief.trade_offs.map((item, i) => (
                          <li key={i}>
                            <VerifiedNumberText
                              text={item}
                              flaggedNumbers={verifReport?.flagged_numbers}
                              onFactClick={handleFactClick}
                              unverifiedLabel={t("statusUnverified")}
                            />
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                  {decisionBrief.negotiation_levers?.length > 0 && (
                    <div className="p-3 rounded-md border border-subtle bg-inputbg space-y-1.5">
                      <div className="text-[10px] font-mono uppercase text-txtmuted">Negotiation Levers</div>
                      <ul className="space-y-1 list-disc ps-4 text-txtsecondary">
                        {decisionBrief.negotiation_levers.map((item, i) => (
                          <li key={i}>
                            <VerifiedNumberText
                              text={item}
                              flaggedNumbers={verifReport?.flagged_numbers}
                              onFactClick={handleFactClick}
                              unverifiedLabel={t("statusUnverified")}
                            />
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>

                {decisionBrief.split_award_option && (
                  <div className="p-3 rounded-md border border-subtle bg-elevated/40 text-txtsecondary">
                    <span className="text-[10px] font-mono uppercase text-txtmuted me-2">Split Award Option:</span>
                    <VerifiedNumberText
                      text={decisionBrief.split_award_option}
                      flaggedNumbers={verifReport?.flagged_numbers}
                      onFactClick={handleFactClick}
                      unverifiedLabel={t("statusUnverified")}
                    />
                  </div>
                )}

                {decisionBrief.cited_facts?.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5 pt-1">
                    <span className="text-[10px] font-mono text-txtmuted">Evidence:</span>
                    {decisionBrief.cited_facts.map((fid) => (
                      <button
                        key={fid}
                        type="button"
                        onClick={() => handleFactClick(fid)}
                        className="px-1.5 py-0.5 rounded border border-subtle bg-elevated hover:border-strong text-[10px] font-mono tabular-nums text-txtprimary"
                      >
                        {fid}
                      </button>
                    ))}
                  </div>
                )}

                {draft && <EmailDraftCard draft={draft} onUpdated={setDraft} />}
              </div>
            </div>
          )}

          {/* Pass 1 Risk Analyst Findings */}
          {risks.length > 0 && (
            <div className="rounded-lg border border-subtle bg-surface overflow-hidden">
              <div className="px-4 py-2.5 border-b border-subtle flex items-center gap-2 text-xs font-medium text-txtprimary">
                <AlertTriangle size={14} strokeWidth={1.5} className="text-[#F59E0B]" />
                <span>Identified Commercial / Legal / Operational Risks ({risks.length})</span>
              </div>
              <div className="divide-y divide-subtle">
                {risks.map((rk, idx) => (
                  <div key={idx} className="p-3.5 flex items-start justify-between gap-3 text-xs">
                    <div className="space-y-1 min-w-0">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className={`px-1.5 py-0.5 rounded border text-[10px] font-mono ${pillClass(rk.severity)}`}>
                          {rk.severity}
                        </span>
                        <span className="font-medium text-txtprimary">{rk.title}</span>
                        <span className="text-[10px] font-mono text-txtmuted uppercase">{rk.category}</span>
                      </div>
                      <p className="text-txtsecondary leading-relaxed">
                        <VerifiedNumberText
                          text={rk.detail}
                          flaggedNumbers={verifReport?.flagged_numbers}
                          onFactClick={handleFactClick}
                          unverifiedLabel={t("statusUnverified")}
                        />
                      </p>
                    </div>
                    {rk.fact_ids && rk.fact_ids.length > 0 && (
                      <div className="flex gap-1 shrink-0 flex-wrap justify-end">
                        {rk.fact_ids.map((fid) => (
                          <button
                            key={fid}
                            type="button"
                            onClick={() => handleFactClick(fid)}
                            className="px-1.5 py-0.5 rounded border border-subtle bg-elevated text-[10px] font-mono tabular-nums text-txtprimary hover:border-strong"
                          >
                            {fid}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Verified Facts Ledger */}
          {verifiedFacts.length > 0 && (
            <div className="rounded-lg border border-subtle bg-surface overflow-hidden">
              <button
                type="button"
                onClick={() => setFactsOpen((v) => !v)}
                className="w-full px-4 py-2.5 flex items-center justify-between text-xs font-medium text-txtprimary hover:bg-elevated/40"
              >
                <span className="inline-flex items-center gap-2">
                  <Check size={13} strokeWidth={1.5} className="text-[#10B981]" />
                  <span>{t("warRoomFactsLedger")}</span>
                  <span className="font-mono tabular-nums text-[10px] text-txtmuted">({verifiedFacts.length})</span>
                </span>
                {factsOpen ? <ChevronDown size={13} strokeWidth={1.5} /> : <ChevronRight size={13} strokeWidth={1.5} />}
              </button>
              {factsOpen && (
                <div className="border-t border-subtle overflow-x-auto max-h-72 overflow-y-auto">
                  <table className="w-full text-[11px] font-mono border-collapse">
                    <thead className="sticky top-0 bg-elevated text-[10px] uppercase text-txtmuted">
                      <tr>
                        <th className="py-2 px-3 text-start">ID</th>
                        <th className="py-2 px-3 text-start">Label</th>
                        <th className="py-2 px-3 text-end">Value</th>
                        <th className="py-2 px-3 text-start">Source Reference</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-subtle tabular-nums">
                      {verifiedFacts.map((f) => {
                        const hl = highlightedFactId === f.fact_id;
                        return (
                          <tr
                            key={f.fact_id}
                            ref={(el) => {
                              factRowRefs.current[f.fact_id] = el;
                            }}
                            className={hl ? "bg-[rgba(16,185,129,0.12)]" : "hover:bg-elevated/30"}
                          >
                            <td className="py-1.5 px-3 text-[#10B981] whitespace-nowrap">{f.fact_id}</td>
                            <td className="py-1.5 px-3 font-sans text-txtprimary">{f.label}</td>
                            <td className="py-1.5 px-3 text-end text-txtprimary whitespace-nowrap">
                              {f.value} {f.unit}
                            </td>
                            <td className="py-1.5 px-3 text-txtmuted whitespace-nowrap">{f.source_ref}</td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          )}

          {!running && !decisionBrief && verifiedFacts.length === 0 && (
            <div className="rounded-lg border border-dashed border-subtle bg-surface/50 p-10 text-center space-y-2">
              <div className="text-sm font-medium text-txtprimary">{t("warRoomTitle")}</div>
              <p className="text-xs text-txtmuted max-w-md mx-auto">{t("warRoomDropHint")}</p>
            </div>
          )}
        </div>

        {/* Right Side Panel: Live X-Ray Privacy Glass */}
        {xrayOpen && (
          <aside className="w-[380px] shrink-0 border-s border-subtle bg-surface flex flex-col overflow-hidden">
            <div className="h-11 px-4 border-b border-subtle flex items-center justify-between gap-2">
              <span className="inline-flex items-center gap-1.5 text-xs font-medium text-txtprimary">
                <Shield size={14} strokeWidth={1.5} className="text-[#F59E0B]" />
                <span>{t("xrayTitle")}</span>
              </span>
              <span className="px-2 py-0.5 rounded border border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981] font-mono text-[10px]">
                {t("xrayZeroLeak")}
              </span>
            </div>

            <div className="flex-1 overflow-y-auto p-4 space-y-4 text-xs">
              {!xrayData ? (
                <div className="text-txtmuted text-[11px] font-mono py-8 text-center">
                  Run War Room to inspect Before / After PII masking and byte metrics.
                </div>
              ) : (
                <>
                  <div className="grid grid-cols-3 gap-2 font-mono tabular-nums">
                    <div className="p-2.5 rounded border border-subtle bg-inputbg">
                      <div className="text-[10px] text-txtmuted">MASKED</div>
                      <div className="text-base font-semibold text-[#F59E0B]">{xrayData.total_entities_masked}</div>
                    </div>
                    <div className="p-2.5 rounded border border-subtle bg-inputbg">
                      <div className="text-[10px] text-txtmuted">RAW BYTES</div>
                      <div className="text-base font-semibold text-txtprimary">{xrayData.original_bytes}</div>
                    </div>
                    <div className="p-2.5 rounded border border-subtle bg-inputbg">
                      <div className="text-[10px] text-txtmuted">LEAKED</div>
                      <div className="text-base font-semibold text-[#10B981]">{xrayData.outbound_leakage}</div>
                    </div>
                  </div>

                  {entityEntries.length > 0 && (
                    <div className="flex flex-wrap gap-1.5 font-mono tabular-nums">
                      {entityEntries.map(([cat, count]) => (
                        <span
                          key={cat}
                          className="px-2 py-0.5 rounded border border-[#F59E0B]/30 bg-[rgba(245,158,11,0.10)] text-[#F59E0B] text-[10px]"
                        >
                          {cat}: {count}
                        </span>
                      ))}
                    </div>
                  )}

                  {xrayData.diff_segments.length > 0 && (
                    <div className="space-y-2">
                      <div className="text-[10px] font-mono uppercase text-txtmuted">
                        Before vs After Diff ({xrayData.diff_segments.length} lines)
                      </div>
                      <div className="space-y-2">
                        {xrayData.diff_segments.slice(0, 20).map((seg, i) => (
                          <div key={i} className="rounded border border-subtle bg-inputbg overflow-hidden font-mono text-[10px]">
                            <div className="px-2 py-1 bg-elevated/60 border-b border-subtle text-txtmuted">
                              L{seg.line_num}
                            </div>
                            <div className="p-2 border-b border-subtle/60 text-txtsecondary break-words whitespace-pre-wrap" dir="auto">
                              <span className="text-[#EF4444] me-1">-</span>
                              {seg.before}
                            </div>
                            <div className="p-2 text-[#10B981] break-words whitespace-pre-wrap" dir="auto">
                              <span className="me-1">+</span>
                              {seg.after}
                            </div>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}

                  <div className="space-y-1.5">
                    <div className="text-[10px] font-mono uppercase text-txtmuted">{t("xrayMaskedLabel")}</div>
                    <pre
                      dir="auto"
                      className="max-h-48 overflow-auto p-2.5 rounded border border-subtle bg-inputbg font-mono text-[10px] text-txtsecondary whitespace-pre-wrap break-words"
                    >
                      {xrayData.masked_preview}
                    </pre>
                  </div>
                </>
              )}
            </div>
          </aside>
        )}
      </div>
    </div>
  );
};
