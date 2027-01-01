import React, { useCallback, useEffect, useState } from "react";
import {
  Clock,
  Download,
  Lock,
  Printer,
  RefreshCw,
  ShieldCheck,
} from "lucide-react";
import { apiRequest, AuditReplayEvent, AuditRunDetail, AuditRunSummary, getStoredToken } from "../lib/api";
import { useApp } from "../store/appStore";
import { WorkspaceNavHeader } from "../components/layout/WorkspaceNavHeader";
import { formatRelativeTime } from "../lib/utils";

const badgeStyle = (val: string): string => {
  const up = (val || "").toUpperCase();
  if (up === "VERIFIED" || up === "OK" || up === "APPROVED_SENT") {
    return "text-[#10B981] border-[#10B981]/30 bg-[rgba(16,185,129,0.10)]";
  }
  if (up === "MASKED" || up === "EDITED" || up === "PENDING_APPROVAL") {
    return "text-[#F59E0B] border-[#F59E0B]/30 bg-[rgba(245,158,11,0.10)]";
  }
  if (up === "FLAGGED" || up === "BLOCKED" || up === "ERROR" || up === "REJECTED") {
    return "text-[#EF4444] border-[#EF4444]/30 bg-[rgba(239,68,68,0.10)]";
  }
  return "text-txtsecondary border-subtle bg-elevated";
};

export const AuditReplayView: React.FC = () => {
  const { notify, t } = useApp();
  const [runs, setRuns] = useState<AuditRunSummary[]>([]);
  const [loadingList, setLoadingList] = useState(false);
  const [selectedRunId, setSelectedRunId] = useState<string>("");
  const [detail, setDetail] = useState<AuditRunDetail | null>(null);
  const [activeEvent, setActiveEvent] = useState<AuditReplayEvent | null>(null);

  const [moduleFilter, setModuleFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [routeFilter, setRouteFilter] = useState("");

  const loadRuns = useCallback(async () => {
    setLoadingList(true);
    try {
      const qs = new URLSearchParams();
      if (moduleFilter) qs.set("module", moduleFilter);
      if (statusFilter) qs.set("status", statusFilter);
      if (routeFilter) qs.set("routing_mode", routeFilter);
      const res = await apiRequest<{ runs: AuditRunSummary[] }>(`/api/v1/audit/runs?${qs.toString()}`);
      setRuns(res.runs || []);
      if (res.runs?.length && !res.runs.some((r) => r.run_id === selectedRunId)) {
        setSelectedRunId(res.runs[0].run_id);
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to load audit runs", "error");
    } finally {
      setLoadingList(false);
    }
  }, [moduleFilter, statusFilter, routeFilter, selectedRunId, notify]);

  const loadDetail = useCallback(
    async (runId: string) => {
      if (!runId) {
        setDetail(null);
        setActiveEvent(null);
        return;
      }
      try {
        const d = await apiRequest<AuditRunDetail>(`/api/v1/audit/runs/${runId}`);
        setDetail(d);
        setActiveEvent(d.events?.[0] || null);
      } catch (err) {
        notify(err instanceof Error ? err.message : "Failed to load run details", "error");
      }
    },
    [notify]
  );

  useEffect(() => {
    void loadRuns();
  }, [loadRuns]);

  useEffect(() => {
    if (selectedRunId) void loadDetail(selectedRunId);
  }, [selectedRunId, loadDetail]);

  const handleExport = async (fmt: "json" | "html") => {
    if (!detail) return;
    try {
      const token = getStoredToken();
      const resp = await fetch(`/api/v1/audit/runs/${detail.run_id}/export?format=${fmt}`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!resp.ok) throw new Error(`Export failed (${resp.status})`);
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `sijaj-audit-${detail.run_id}.${fmt}`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Export failed", "error");
    }
  };

  return (
    <div className="h-screen flex flex-col bg-canvas text-txtprimary overflow-hidden">
      <WorkspaceNavHeader />

      {/* Filter Bar */}
      <div className="shrink-0 border-b border-subtle bg-surface px-4 py-2 flex items-center justify-between gap-3 flex-wrap">
        <div className="flex items-center gap-2 flex-wrap">
          <select
            value={moduleFilter}
            onChange={(e) => setModuleFilter(e.target.value)}
            className="h-8 px-2.5 rounded-md border border-subtle bg-inputbg text-xs text-txtprimary"
          >
            <option value="">All Modules</option>
            <option value="war_room">War Room</option>
            <option value="radar">Red-Flag Radar</option>
            <option value="email_hitl">Email HITL</option>
            <option value="chat">Chat</option>
          </select>
          <select
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
            className="h-8 px-2.5 rounded-md border border-subtle bg-inputbg text-xs text-txtprimary"
          >
            <option value="">All Verification</option>
            <option value="VERIFIED">VERIFIED</option>
            <option value="FLAGGED">FLAGGED</option>
            <option value="BLOCKED">BLOCKED</option>
          </select>
          <select
            value={routeFilter}
            onChange={(e) => setRouteFilter(e.target.value)}
            className="h-8 px-2.5 rounded-md border border-subtle bg-inputbg text-xs text-txtprimary"
          >
            <option value="">All Routing</option>
            <option value="local">Local</option>
            <option value="cloud">Cloud</option>
          </select>
        </div>

        <button
          type="button"
          onClick={() => void loadRuns()}
          className="inline-flex items-center gap-1.5 h-8 px-3 rounded-md border border-subtle bg-inputbg text-xs text-txtsecondary hover:text-txtprimary"
        >
          <RefreshCw size={12} strokeWidth={1.5} className={loadingList ? "animate-spin" : ""} />
          <span>Refresh</span>
        </button>
      </div>

      {/* Master-Detail Split */}
      <div className="flex-1 flex min-h-0 overflow-hidden">
        {/* Left List */}
        <aside className="w-[340px] shrink-0 border-e border-subtle bg-surface overflow-y-auto divide-y divide-subtle">
          {runs.length === 0 ? (
            <div className="p-6 text-center text-xs text-txtmuted leading-relaxed">{t("auditReplayNoRuns")}</div>
          ) : (
            runs.map((r) => {
              const active = r.run_id === selectedRunId;
              return (
                <button
                  key={r.run_id}
                  type="button"
                  onClick={() => setSelectedRunId(r.run_id)}
                  className={`w-full text-start p-3.5 transition-colors space-y-1.5 ${
                    active ? "bg-elevated" : "hover:bg-elevated/40"
                  }`}
                >
                  <div className="flex items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 min-w-0">
                      <span
                        className={`w-1.5 h-1.5 rounded-full shrink-0 ${
                          r.verification_status === "VERIFIED"
                            ? "bg-[#10B981]"
                            : r.verification_status === "FLAGGED" || r.verification_status === "BLOCKED"
                            ? "bg-[#EF4444]"
                            : "bg-txtmuted"
                        }`}
                      />
                      <span className="font-mono text-[10px] uppercase text-txtmuted">{r.module}</span>
                      <span className="font-mono text-[10px] text-txtsecondary truncate">{r.run_id}</span>
                    </div>
                    <span className={`px-1.5 py-0.2 rounded border font-mono text-[9px] ${badgeStyle(r.verification_status)}`}>
                      {r.verification_status}
                    </span>
                  </div>
                  <div className="text-xs font-medium text-txtprimary truncate" dir="auto">
                    {r.title}
                  </div>
                  <div className="flex items-center justify-between text-[10px] font-mono tabular-nums text-txtmuted">
                    <span>{formatRelativeTime(r.timestamp)}</span>
                    <span>
                      {r.routing_mode} · {r.duration_ms}ms
                    </span>
                  </div>
                </button>
              );
            })
          )}
        </aside>

        {/* Right Detail & Replay Pane */}
        <section className="flex-1 overflow-y-auto p-5 space-y-5 min-w-0">
          {!detail ? (
            <div className="h-full flex items-center justify-center text-xs text-txtmuted">
              Select a recorded run from the left panel to replay its decision timeline.
            </div>
          ) : (
            <>
              <div className="flex items-start justify-between gap-4 flex-wrap">
                <div className="space-y-1">
                  <div className="flex items-center gap-2 flex-wrap">
                    <span className="font-mono text-xs text-txtmuted">{detail.run_id}</span>
                    <span className={`px-2 py-0.5 rounded border font-mono text-[10px] ${badgeStyle(detail.verification_status)}`}>
                      {detail.verification_status}
                    </span>
                    {detail.hitl_decision && (
                      <span className={`px-2 py-0.5 rounded border font-mono text-[10px] ${badgeStyle(detail.hitl_decision)}`}>
                        HITL: {detail.hitl_decision}
                        {detail.hitl_actor ? ` · ${detail.hitl_actor}` : ""}
                        {detail.hitl_decided_at ? ` · ${detail.hitl_decided_at.slice(0, 19)}` : ""}
                      </span>
                    )}
                    {detail.has_encrypted_local_preview && (
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-subtle bg-elevated font-mono text-[10px] text-txtsecondary">
                        <Lock size={10} strokeWidth={1.5} />
                        Fernet-Encrypted Preview
                      </span>
                    )}
                  </div>
                  <h1 className="text-base font-semibold tracking-[-0.02em] text-txtprimary" dir="auto">
                    {detail.title}
                  </h1>
                  <div className="text-[11px] font-mono tabular-nums text-txtsecondary">
                    Actor: {detail.username} · Route: {detail.route_path} · Model: {detail.model_used || "deterministic"} ·{" "}
                    {detail.duration_ms}ms · Masked: {detail.entities_masked}
                  </div>
                </div>

                <div className="flex items-center gap-2">
                  <button
                    type="button"
                    onClick={() => void handleExport("json")}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-subtle bg-surface text-xs text-txtsecondary hover:text-txtprimary"
                  >
                    <Download size={12} strokeWidth={1.5} />
                    <span>{t("exportJson")}</span>
                  </button>
                  <button
                    type="button"
                    onClick={() => void handleExport("html")}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-subtle bg-surface text-xs text-txtsecondary hover:text-txtprimary"
                  >
                    <Printer size={12} strokeWidth={1.5} />
                    <span>{t("auditReplayExportHtml")}</span>
                  </button>
                </div>
              </div>

              {/* Clickable Timeline Steps */}
              <div className="rounded-lg border border-subtle bg-surface p-4 space-y-3">
                <div className="flex items-center gap-2 text-xs font-medium text-txtprimary">
                  <Clock size={13} strokeWidth={1.5} className="text-txtmuted" />
                  <span>{t("auditReplayTimeline")}</span>
                </div>
                <div className="flex items-stretch gap-2 overflow-x-auto pb-1">
                  {detail.events.map((ev) => {
                    const isActive = activeEvent?.id === ev.id;
                    return (
                      <button
                        key={ev.id}
                        type="button"
                        onClick={() => setActiveEvent(ev)}
                        className={`shrink-0 min-w-[165px] text-start p-3 rounded-md border transition-colors space-y-1 ${
                          isActive
                            ? "border-strong bg-elevated"
                            : "border-subtle bg-inputbg hover:border-strong"
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2 font-mono tabular-nums text-[10px]">
                          <span className="text-txtmuted">Step {ev.step_order}</span>
                          <span className={`px-1.5 py-0.2 rounded border uppercase ${badgeStyle(ev.status)}`}>
                            {ev.status}
                          </span>
                        </div>
                        <div className="text-xs font-medium text-txtprimary truncate">{ev.stage_title}</div>
                        <div className="text-[10px] font-mono tabular-nums text-txtmuted">{ev.duration_ms}ms</div>
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Active Node Snapshot Inspector */}
              {activeEvent && (
                <div className="rounded-lg border border-subtle bg-surface overflow-hidden">
                  <div className="px-4 py-2.5 border-b border-subtle flex items-center justify-between text-xs font-mono tabular-nums">
                    <span className="font-sans font-medium text-txtprimary">
                      Step {activeEvent.step_order}: {activeEvent.stage_title}
                    </span>
                    <span className="text-txtmuted">
                      {activeEvent.duration_ms}ms · {formatRelativeTime(activeEvent.timestamp)}
                    </span>
                  </div>
                  <pre
                    dir="ltr"
                    className="max-h-72 overflow-auto p-4 bg-inputbg font-mono text-[11px] leading-relaxed text-txtsecondary"
                  >
                    {JSON.stringify(activeEvent.payload, null, 2)}
                  </pre>
                </div>
              )}

              {/* Masked Snapshot */}
              {detail.masked_payload_snapshot && (
                <div className="rounded-lg border border-subtle bg-surface overflow-hidden">
                  <div className="px-4 py-2.5 border-b border-subtle flex items-center gap-2 text-xs font-medium text-txtprimary">
                    <ShieldCheck size={13} strokeWidth={1.5} className="text-[#10B981]" />
                    <span>{t("auditReplaySnapshot")}</span>
                  </div>
                  <pre
                    dir="auto"
                    className="max-h-56 overflow-auto p-4 bg-inputbg font-mono text-[10px] leading-relaxed text-txtsecondary whitespace-pre-wrap break-words"
                  >
                    {detail.masked_payload_snapshot}
                  </pre>
                </div>
              )}
            </>
          )}
        </section>
      </div>
    </div>
  );
};
