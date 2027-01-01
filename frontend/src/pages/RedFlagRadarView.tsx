import React, { useRef, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  GitCompare,
  Mail,
  ShieldAlert,
  ShieldCheck,
  Upload,
} from "lucide-react";
import { apiRequest, EmailDraftItem, RadarCompareResponse } from "../lib/api";
import { useApp } from "../store/appStore";
import { WorkspaceNavHeader } from "../components/layout/WorkspaceNavHeader";
import { VerifiedNumberText } from "../components/ui/VerifiedNumberText";
import { EmailDraftCard } from "../components/chat/EmailDraftCard";

type PresetKey = "po_vs_invoice" | "rfq_vs_quote" | "contract_v1_v2";

const sevBadge = (sev: string): string => {
  switch (sev) {
    case "CRITICAL":
    case "MISMATCH":
      return "text-[#EF4444] border-[#EF4444]/30 bg-[rgba(239,68,68,0.10)]";
    case "HIGH":
      return "text-[#F59E0B] border-[#F59E0B]/30 bg-[rgba(245,158,11,0.10)]";
    case "MEDIUM":
      return "text-[#38BDF8] border-[#38BDF8]/30 bg-[rgba(56,189,248,0.10)]";
    case "MATCH":
    case "VERIFIED":
      return "text-[#10B981] border-[#10B981]/30 bg-[rgba(16,185,129,0.10)]";
    default:
      return "text-txtsecondary border-subtle bg-elevated";
  }
};

export const RedFlagRadarView: React.FC = () => {
  const { lang, telemetry, selectedModel, selectedNodeId, notify, t } = useApp();
  const [preset, setPreset] = useState<PresetKey>("po_vs_invoice");
  const [fileA, setFileA] = useState<File | null>(null);
  const [fileB, setFileB] = useState<File | null>(null);
  const [routingMode, setRoutingMode] = useState<"local" | "cloud">("local");
  const [running, setRunning] = useState(false);
  const [sevFilter, setSevFilter] = useState<"ALL" | "CRITICAL" | "HIGH" | "MEDIUM" | "INFO">("ALL");
  const [result, setResult] = useState<RadarCompareResponse | null>(null);
  const [draft, setDraft] = useState<EmailDraftItem | null>(null);
  const [drafting, setDrafting] = useState(false);

  const refA = useRef<HTMLInputElement | null>(null);
  const refB = useRef<HTMLInputElement | null>(null);

  const cloudDisabledReason = telemetry?.global_airgap
    ? t("cloudBlockedAirgap")
    : telemetry && !telemetry.cloud_ready
    ? t("cloudBlockedNoProvider")
    : "";

  const handleCompare = async () => {
    if (!fileA || !fileB) {
      notify("Select both Baseline Document A and Comparison Document B.", "warn");
      return;
    }
    if (routingMode === "cloud" && cloudDisabledReason) {
      notify(cloudDisabledReason, "warn");
      return;
    }
    setRunning(true);
    setDraft(null);
    try {
      const form = new FormData();
      form.append("file_a", fileA);
      form.append("file_b", fileB);
      form.append("preset", preset);
      form.append("routing_mode", routingMode);
      form.append("model_slug", selectedModel || "");
      form.append("preferred_node_id", selectedNodeId || "");
      form.append("language", lang);
      const res = await apiRequest<RadarCompareResponse>("/api/v1/radar/compare", {
        method: "POST",
        body: form,
      });
      setResult(res);
      if (res.llm_blocked && res.llm_error) {
        notify(res.llm_error, "warn");
      } else {
        notify(
          `${res.kpis.total_variances} variances (${res.kpis.critical_flags} critical)`,
          res.kpis.critical_flags > 0 ? "error" : "success"
        );
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : "Comparison failed", "error");
    } finally {
      setRunning(false);
    }
  };

  const handleDraftDispute = async () => {
    if (!result) return;
    setDrafting(true);
    try {
      const created = await apiRequest<EmailDraftItem>("/api/v1/radar/draft-email", {
        method: "POST",
        body: JSON.stringify({
          run_id: result.run_id,
          to_addresses: result.suggested_email?.to || [],
          cc_addresses: [],
          subject: result.suggested_email?.subject || `Dispute — ${result.filename_a} vs ${result.filename_b}`,
          body_text: result.suggested_email?.body || result.llm_summary || "Please clarify variances.",
        }),
      });
      setDraft(created);
      notify(t("emailDraftHeader"), "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to create draft", "error");
    } finally {
      setDrafting(false);
    }
  };

  const filteredFlags = (result?.flags || []).filter(
    (f) => sevFilter === "ALL" || f.severity === sevFilter
  );

  return (
    <div className="h-screen flex flex-col bg-canvas text-txtprimary overflow-hidden">
      <WorkspaceNavHeader />

      <main className="flex-1 overflow-y-auto p-5">
        <div className="max-w-6xl mx-auto space-y-5">
          {/* Header & Presets */}
          <div className="flex items-start justify-between gap-4 flex-wrap">
            <div>
              <h1 className="text-base font-semibold tracking-[-0.02em] text-txtprimary">{t("radarTitle")}</h1>
              <p className="text-xs text-txtsecondary">{t("radarDesc")}</p>
            </div>
            <div className="flex items-center gap-2 flex-wrap">
              <div className="inline-flex rounded-md border border-subtle bg-surface p-0.5 text-[11px]">
                {(
                  [
                    ["po_vs_invoice", t("radarPresetPoInv")],
                    ["rfq_vs_quote", t("radarPresetRfqQuote")],
                    ["contract_v1_v2", t("radarPresetContract")],
                  ] as Array<[PresetKey, string]>
                ).map(([key, label]) => (
                  <button
                    key={key}
                    type="button"
                    onClick={() => setPreset(key)}
                    className={`px-2.5 py-1 rounded transition-colors ${
                      preset === key ? "bg-elevated text-txtprimary font-medium" : "text-txtsecondary hover:text-txtprimary"
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <div className="inline-flex rounded-md border border-subtle bg-inputbg p-0.5 text-[11px] font-mono">
                <button
                  type="button"
                  onClick={() => setRoutingMode("local")}
                  className={`px-2 py-0.5 rounded ${
                    routingMode === "local" ? "bg-[rgba(16,185,129,0.14)] text-[#10B981]" : "text-txtsecondary"
                  }`}
                >
                  {t("modeLocal")}
                </button>
                <button
                  type="button"
                  disabled={Boolean(cloudDisabledReason)}
                  title={cloudDisabledReason || undefined}
                  onClick={() => setRoutingMode("cloud")}
                  className={`px-2 py-0.5 rounded disabled:opacity-35 ${
                    routingMode === "cloud" ? "bg-[rgba(245,158,11,0.14)] text-[#F59E0B]" : "text-txtsecondary"
                  }`}
                >
                  {t("routeMasked")}
                </button>
              </div>
            </div>
          </div>

          {/* Dual Dropzone */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div
              onClick={() => refA.current?.click()}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                if (e.dataTransfer.files?.[0]) setFileA(e.dataTransfer.files[0]);
              }}
              className="rounded-lg border border-dashed border-strong bg-surface hover:bg-elevated/40 p-5 cursor-pointer flex items-center justify-between gap-3"
            >
              <input
                ref={refA}
                type="file"
                accept=".pdf,.xlsx,.csv,.docx,.txt,.md,.png,.jpg,.jpeg,.webp"
                className="hidden"
                onChange={(e) => {
                  if (e.target.files?.[0]) setFileA(e.target.files[0]);
                }}
              />
              <div className="space-y-1 min-w-0">
                <div className="text-[10px] font-mono uppercase text-txtmuted">{t("radarBaselineLabel")}</div>
                <div className="text-xs font-medium text-txtprimary truncate">
                  {fileA ? fileA.name : "Drop or click to select baseline (PO / RFQ / Contract v1)"}
                </div>
              </div>
              <Upload size={16} strokeWidth={1.5} className="text-txtmuted shrink-0" />
            </div>

            <div
              onClick={() => refB.current?.click()}
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                if (e.dataTransfer.files?.[0]) setFileB(e.dataTransfer.files[0]);
              }}
              className="rounded-lg border border-dashed border-strong bg-surface hover:bg-elevated/40 p-5 cursor-pointer flex items-center justify-between gap-3"
            >
              <input
                ref={refB}
                type="file"
                accept=".pdf,.xlsx,.csv,.docx,.txt,.md,.png,.jpg,.jpeg,.webp"
                className="hidden"
                onChange={(e) => {
                  if (e.target.files?.[0]) setFileB(e.target.files[0]);
                }}
              />
              <div className="space-y-1 min-w-0">
                <div className="text-[10px] font-mono uppercase text-txtmuted">{t("radarTargetLabel")}</div>
                <div className="text-xs font-medium text-txtprimary truncate">
                  {fileB ? fileB.name : "Drop or click to select comparison (Invoice / Quote / v2)"}
                </div>
              </div>
              <Upload size={16} strokeWidth={1.5} className="text-txtmuted shrink-0" />
            </div>
          </div>

          <div className="flex items-center justify-end">
            <button
              type="button"
              disabled={!fileA || !fileB || running}
              onClick={() => void handleCompare()}
              className="inline-flex items-center gap-2 px-4 py-2 rounded-md bg-ctabg text-ctatext text-xs font-medium hover:opacity-90 disabled:opacity-40"
            >
              <GitCompare size={14} strokeWidth={1.5} />
              <span>{running ? t("analyzing") : t("radarRunBtn")}</span>
            </button>
          </div>

          {result && (
            <div className="space-y-5">
              {/* Fraud Alert Banner (hairline matte, zero glow/pulse) */}
              {result.kpis.identity_status === "FRAUD_ALERT" && (
                <div className="rounded-md border border-[#EF4444]/40 bg-[rgba(239,68,68,0.08)] px-4 py-3 flex items-center gap-3">
                  <ShieldAlert size={18} strokeWidth={1.5} className="text-[#EF4444] shrink-0" />
                  <div className="text-xs">
                    <div className="font-semibold text-[#EF4444]">{t("radarFraudAlert")}</div>
                    <div className="text-txtsecondary">
                      One or more bank/IBAN/CR/VAT/email identifiers changed between {result.filename_a} and{" "}
                      {result.filename_b}. Hold payment pending independent verification.
                    </div>
                  </div>
                </div>
              )}

              {/* KPI Strip */}
              <div className="grid grid-cols-2 lg:grid-cols-4 gap-3 font-mono tabular-nums">
                <div className="p-3.5 rounded-lg border border-subtle bg-surface">
                  <div className="text-[10px] uppercase text-txtmuted font-sans">{t("radarKpiCritical")}</div>
                  <div
                    className={`text-xl font-semibold mt-1 ${
                      result.kpis.critical_flags > 0 ? "text-[#EF4444]" : "text-[#10B981]"
                    }`}
                  >
                    {result.kpis.critical_flags}
                  </div>
                </div>
                <div className="p-3.5 rounded-lg border border-subtle bg-surface">
                  <div className="text-[10px] uppercase text-txtmuted font-sans">{t("radarKpiDrift")}</div>
                  <div className="text-xl font-semibold mt-1 text-txtprimary">
                    {result.kpis.price_drift_sar} <span className="text-xs text-txtmuted">{result.kpis.currency}</span>
                  </div>
                  <div className="text-[11px] text-txtsecondary">
                    {result.kpis.price_drift_pct}%
                    {result.kpis.price_drift_pre_vat &&
                    result.kpis.price_drift_pre_vat !== result.kpis.price_drift_sar
                      ? ` · ${result.kpis.price_drift_pre_vat} ${result.kpis.currency} pre-VAT`
                      : ""}
                  </div>
                </div>
                <div className="p-3.5 rounded-lg border border-subtle bg-surface">
                  <div className="text-[10px] uppercase text-txtmuted font-sans">{t("radarKpiIdentity")}</div>
                  <div className="mt-1.5">
                    <span
                      className={`inline-flex items-center gap-1 px-2 py-0.5 rounded border text-[11px] ${sevBadge(
                        result.kpis.identity_status === "FRAUD_ALERT"
                          ? "CRITICAL"
                          : result.kpis.identity_status === "VERIFIED_MATCH"
                          ? "MATCH"
                          : "INFO"
                      )}`}
                    >
                      {result.kpis.identity_status === "FRAUD_ALERT" ? (
                        <AlertTriangle size={11} strokeWidth={1.5} />
                      ) : (
                        <CheckCircle2 size={11} strokeWidth={1.5} />
                      )}
                      {result.kpis.identity_status}
                    </span>
                  </div>
                </div>
                <div className="p-3.5 rounded-lg border border-subtle bg-surface">
                  <div className="text-[10px] uppercase text-txtmuted font-sans">{t("radarKpiTotal")}</div>
                  <div className="text-xl font-semibold mt-1 text-txtprimary">{result.kpis.total_variances}</div>
                </div>
              </div>

              {/* Risk Impact Brief + HITL Dispute Action */}
              <div className="rounded-lg border border-subtle bg-surface overflow-hidden">
                <div className="px-4 py-3 border-b border-subtle flex items-center justify-between gap-2 flex-wrap">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-semibold text-txtprimary">{t("radarImpactBrief")}</span>
                    <span
                      className={`inline-flex items-center gap-1 px-2 py-0.5 rounded border font-mono text-[10px] tabular-nums ${sevBadge(
                        result.verification_report.status === "VERIFIED" ? "VERIFIED" : "CRITICAL"
                      )}`}
                    >
                      <ShieldCheck size={11} strokeWidth={1.5} />
                      {result.verification_report.status} ({result.verification_report.verified_count}/
                      {result.verification_report.total_numbers_checked})
                    </span>
                  </div>
                  <button
                    type="button"
                    disabled={drafting}
                    onClick={() => void handleDraftDispute()}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-ctabg text-ctatext text-xs font-medium hover:opacity-90 disabled:opacity-50"
                  >
                    <Mail size={12} strokeWidth={1.5} />
                    <span>{t("radarDraftDispute")}</span>
                  </button>
                </div>
                <div className="p-4 space-y-3 text-xs leading-relaxed text-txtprimary">
                  <p className="whitespace-pre-wrap">
                    <VerifiedNumberText
                      text={result.llm_summary}
                      flaggedNumbers={result.verification_report.flagged_numbers}
                      unverifiedLabel={t("statusUnverified")}
                    />
                  </p>
                  {draft && <EmailDraftCard draft={draft} onUpdated={setDraft} />}
                </div>
              </div>

              {/* Side-by-Side Diff Flags Table */}
              <div className="rounded-lg border border-subtle bg-surface overflow-hidden">
                <div className="px-4 py-2.5 border-b border-subtle flex items-center justify-between gap-2 flex-wrap">
                  <span className="text-xs font-medium text-txtprimary">
                    Detected Anomalies & Term Shifts ({filteredFlags.length})
                  </span>
                  <div className="inline-flex rounded-md border border-subtle bg-inputbg p-0.5 text-[10px] font-mono">
                    {(["ALL", "CRITICAL", "HIGH", "MEDIUM", "INFO"] as const).map((sv) => (
                      <button
                        key={sv}
                        type="button"
                        onClick={() => setSevFilter(sv)}
                        className={`px-2 py-0.5 rounded ${
                          sevFilter === sv ? "bg-elevated text-txtprimary" : "text-txtmuted hover:text-txtprimary"
                        }`}
                      >
                        {sv}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="overflow-x-auto">
                  <table className="w-full text-xs border-collapse font-mono tabular-nums">
                    <thead>
                      <tr className="border-b border-subtle bg-elevated/50 text-[10px] uppercase text-txtmuted">
                        <th className="py-2 px-3 text-start">Severity</th>
                        <th className="py-2 px-3 text-start">Finding</th>
                        <th className="py-2 px-3 text-start">{result.filename_a}</th>
                        <th className="py-2 px-3 text-start">{result.filename_b}</th>
                        <th className="py-2 px-3 text-end">Delta</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-subtle">
                      {filteredFlags.length === 0 ? (
                        <tr>
                          <td colSpan={5} className="py-8 text-center font-sans text-txtmuted">
                            No variances match this severity filter.
                          </td>
                        </tr>
                      ) : (
                        filteredFlags.map((fl) => (
                          <tr key={fl.id} className="hover:bg-elevated/30">
                            <td className="py-2.5 px-3 whitespace-nowrap">
                              <span className={`px-1.5 py-0.5 rounded border text-[10px] ${sevBadge(fl.severity)}`}>
                                {fl.severity}
                              </span>
                            </td>
                            <td className="py-2.5 px-3 font-sans">
                              <div className="font-medium text-txtprimary">{fl.title}</div>
                              <div className="text-[11px] text-txtmuted">{fl.detail}</div>
                            </td>
                            <td className="py-2.5 px-3 text-txtsecondary break-all">{fl.baseline_value}</td>
                            <td className="py-2.5 px-3 text-txtprimary break-all">{fl.target_value}</td>
                            <td className="py-2.5 px-3 text-end whitespace-nowrap">
                              <div className={fl.severity === "CRITICAL" ? "text-[#EF4444]" : "text-[#F59E0B]"}>
                                {fl.delta_amount || "—"}
                              </div>
                              {fl.delta_pct && <div className="text-[10px] text-txtmuted">{fl.delta_pct}</div>}
                            </td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              </div>

              {/* Line-Item Alignment Table */}
              {result.line_diffs.length > 0 && (
                <div className="rounded-lg border border-subtle bg-surface overflow-hidden">
                  <div className="px-4 py-2.5 border-b border-subtle text-xs font-medium text-txtprimary">
                    Line-Item Side-by-Side Comparison ({result.line_diffs.length})
                  </div>
                  <div className="overflow-x-auto">
                    <table className="w-full text-[11px] border-collapse font-mono tabular-nums">
                      <thead>
                        <tr className="border-b border-subtle bg-elevated/50 text-[10px] uppercase text-txtmuted">
                          <th className="py-2 px-3 text-start">Item</th>
                          <th className="py-2 px-3 text-end">Qty A / B</th>
                          <th className="py-2 px-3 text-end">Unit Price A / B</th>
                          <th className="py-2 px-3 text-end">Total A / B</th>
                          <th className="py-2 px-3 text-end">Delta</th>
                        </tr>
                      </thead>
                      <tbody className="divide-y divide-subtle">
                        {result.line_diffs.map((ld, idx) => (
                          <tr key={idx} className="hover:bg-elevated/30">
                            <td className="py-2 px-3 font-sans text-txtprimary">{ld.item}</td>
                            <td className="py-2 px-3 text-end text-txtsecondary">
                              {ld.qty_a} / {ld.qty_b}
                            </td>
                            <td className="py-2 px-3 text-end text-txtsecondary">
                              {ld.unit_price_a} / {ld.unit_price_b}
                            </td>
                            <td className="py-2 px-3 text-end text-txtprimary">
                              {ld.total_a} / {ld.total_b}
                            </td>
                            <td className="py-2 px-3 text-end text-txtsecondary">
                              {ld.delta_amount} ({ld.delta_pct}%)
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </div>
          )}
        </div>
      </main>
    </div>
  );
};
