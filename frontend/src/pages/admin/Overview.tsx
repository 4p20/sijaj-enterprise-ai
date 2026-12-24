import React, { useCallback, useEffect, useState } from "react";
import { Activity, Cpu, RefreshCw, Server, Shield } from "lucide-react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { apiRequest, WorkerNode } from "../../lib/api";
import { useApp } from "../../store/appStore";
import { formatMbToGb, nodeStatusColor } from "../../lib/utils";

interface OverviewData {
  kpis: {
    online_nodes: number;
    total_nodes: number;
    idle_nodes: number;
    queue_depth: number;
    total_vram_mb: number;
    total_ram_free_mb: number;
    avg_tokens_per_sec: number;
    total_completions: number;
    total_redactions: number;
    enabled_providers: number;
    cached_models: number;
    global_airgap: boolean;
  };
  route_totals: Record<string, number>;
  chart_series: Array<{ time: string; local: number; masked: number; direct: number; avg_tps: number }>;
  nodes: WorkerNode[];
}

export const AdminOverview: React.FC = () => {
  const { t, notify, setAdminSection } = useApp();
  const [data, setData] = useState<OverviewData | null>(null);
  const [loading, setLoading] = useState(true);

  const fetchOverview = useCallback(async () => {
    try {
      const res = await apiRequest<OverviewData>("/api/v1/admin/overview");
      setData(res);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to load overview", "error");
    } finally {
      setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    void fetchOverview();
    const id = window.setInterval(() => void fetchOverview(), 5000);
    return () => window.clearInterval(id);
  }, [fetchOverview]);

  if (loading && !data) {
    return <div className="text-xs font-mono text-txtmuted p-4">Loading cluster telemetry...</div>;
  }

  const kpis = data?.kpis;
  const nodes = data?.nodes || [];
  const chartData = data?.chart_series || [];

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-lg font-semibold tracking-[-0.02em] text-txtprimary">{t("navOverview")}</h1>
          <p className="text-xs text-txtsecondary">Real-time LAN cluster topology, throughput, and routing ledger</p>
        </div>
        <button
          type="button"
          onClick={() => void fetchOverview()}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-md border border-subtle bg-surface text-txtsecondary hover:text-txtprimary hover:border-strong"
        >
          <RefreshCw size={13} strokeWidth={1.5} />
          <span>Refresh</span>
        </button>
      </div>

      {/* 4 KPI Hairline Cards */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        <div className="bg-surface border border-subtle rounded-lg p-4 space-y-2">
          <div className="flex items-center justify-between text-xs text-txtsecondary">
            <span>{t("kpiOnlineNodes")}</span>
            <Server size={14} strokeWidth={1.5} className="text-txtmuted" />
          </div>
          <div className="text-2xl font-semibold font-mono tabular-nums text-txtprimary">
            {kpis?.online_nodes ?? 0}
            <span className="text-xs text-txtmuted font-normal ms-1.5">/ {kpis?.total_nodes ?? 0}</span>
          </div>
          <div className="text-[11px] font-mono text-[#10B981] tabular-nums">
            {kpis?.idle_nodes ?? 0} idle ready · {formatMbToGb(kpis?.total_vram_mb ?? 0)} VRAM
          </div>
        </div>

        <div className="bg-surface border border-subtle rounded-lg p-4 space-y-2">
          <div className="flex items-center justify-between text-xs text-txtsecondary">
            <span>{t("kpiAvgTps")}</span>
            <Cpu size={14} strokeWidth={1.5} className="text-txtmuted" />
          </div>
          <div className="text-2xl font-semibold font-mono tabular-nums text-txtprimary">
            {(kpis?.avg_tokens_per_sec ?? 0).toFixed(1)}
            <span className="text-xs text-txtmuted font-normal ms-1.5">tok/s</span>
          </div>
          <div className="text-[11px] font-mono text-txtmuted tabular-nums">
            Queue: {kpis?.queue_depth ?? 0} · RAM Free: {formatMbToGb(kpis?.total_ram_free_mb ?? 0)}
          </div>
        </div>

        <div className="bg-surface border border-subtle rounded-lg p-4 space-y-2">
          <div className="flex items-center justify-between text-xs text-txtsecondary">
            <span>{t("kpiTotalRedactions")}</span>
            <Shield size={14} strokeWidth={1.5} className="text-[#F59E0B]" />
          </div>
          <div className="text-2xl font-semibold font-mono tabular-nums text-txtprimary">
            {kpis?.total_redactions ?? 0}
          </div>
          <div className="text-[11px] font-mono text-[#F59E0B] tabular-nums">
            Masked: {data?.route_totals?.MASKED_CLOUD_PROXY ?? 0} · Local: {data?.route_totals?.LOCAL_LAN ?? 0}
          </div>
        </div>

        <div className="bg-surface border border-subtle rounded-lg p-4 space-y-2">
          <div className="flex items-center justify-between text-xs text-txtsecondary">
            <span>{t("kpiCompletions")}</span>
            <Activity size={14} strokeWidth={1.5} className="text-txtmuted" />
          </div>
          <div className="text-2xl font-semibold font-mono tabular-nums text-txtprimary">
            {kpis?.total_completions ?? 0}
          </div>
          <div className="text-[11px] font-mono text-txtmuted tabular-nums">
            Cloud Providers: {kpis?.enabled_providers ?? 0} · Cached GGUFs: {kpis?.cached_models ?? 0}
          </div>
        </div>
      </div>

      {/* Live Cluster Topology & Real Audit Chart */}
      <div className="grid grid-cols-1 lg:grid-cols-5 gap-4">
        <div className="lg:col-span-3 bg-surface border border-subtle rounded-lg p-4 space-y-4">
          <div className="flex items-center justify-between">
            <h2 className="text-sm font-medium text-txtprimary">{t("clusterTopology")}</h2>
            <button
              type="button"
              onClick={() => setAdminSection("fleet")}
              className="text-xs text-txtsecondary hover:text-txtprimary underline underline-offset-4"
            >
              {t("addLaptop")}
            </button>
          </div>

          {nodes.length === 0 ? (
            <div className="py-10 text-center border border-dashed border-subtle rounded-md space-y-2">
              <p className="text-xs text-txtsecondary">{t("noNodesPaired")}</p>
              <button
                type="button"
                onClick={() => setAdminSection("fleet")}
                className="px-3 py-1.5 text-xs font-medium rounded-md bg-ctabg text-ctatext"
              >
                + {t("addLaptop")}
              </button>
            </div>
          ) : (
            <div className="space-y-2.5">
              {nodes.map((node) => {
                const ramPct =
                  node.ram_total_mb > 0
                    ? Math.min(100, Math.round(((node.ram_total_mb - node.ram_free_mb) / node.ram_total_mb) * 100))
                    : 0;
                const vramPct =
                  node.vram_total_mb > 0
                    ? Math.min(100, Math.round(((node.vram_total_mb - node.vram_free_mb) / node.vram_total_mb) * 100))
                    : 0;
                return (
                  <div key={node.id} className="p-3 rounded-md bg-inputbg border border-subtle space-y-2">
                    <div className="flex items-center justify-between gap-2 text-xs">
                      <div className="flex items-center gap-2 min-w-0">
                        <span className={`w-2 h-2 rounded-full shrink-0 ${nodeStatusColor(node.status)}`} />
                        <span className="font-medium text-txtprimary truncate">{node.display_name}</span>
                        <span className="font-mono text-[10px] text-txtmuted">{node.lan_ip}</span>
                      </div>
                      <div className="flex items-center gap-2 font-mono text-[11px] tabular-nums shrink-0">
                        <span className="px-1.5 py-0.5 rounded border border-subtle bg-elevated text-txtsecondary uppercase text-[10px]">
                          {node.backend}
                        </span>
                        <span className="text-txtsecondary">{node.tokens_per_sec_avg.toFixed(1)} tok/s</span>
                      </div>
                    </div>
                    <div className="grid grid-cols-3 gap-3 text-[10px] font-mono tabular-nums text-txtmuted">
                      <div>
                        <div className="flex justify-between mb-1">
                          <span>CPU</span>
                          <span>{node.cpu_percent.toFixed(0)}%</span>
                        </div>
                        <div className="h-1 bg-elevated rounded overflow-hidden">
                          <div className="h-full bg-txtsecondary" style={{ width: `${Math.min(100, node.cpu_percent)}%` }} />
                        </div>
                      </div>
                      <div>
                        <div className="flex justify-between mb-1">
                          <span>RAM</span>
                          <span>{formatMbToGb(node.ram_free_mb)} free</span>
                        </div>
                        <div className="h-1 bg-elevated rounded overflow-hidden">
                          <div className="h-full bg-[#3B82F6]" style={{ width: `${ramPct}%` }} />
                        </div>
                      </div>
                      <div>
                        <div className="flex justify-between mb-1">
                          <span>VRAM</span>
                          <span>{node.vram_total_mb > 0 ? formatMbToGb(node.vram_total_mb) : "CPU"}</span>
                        </div>
                        <div className="h-1 bg-elevated rounded overflow-hidden">
                          <div className="h-full bg-[#10B981]" style={{ width: `${vramPct}%` }} />
                        </div>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </div>

        <div className="lg:col-span-2 bg-surface border border-subtle rounded-lg p-4 flex flex-col">
          <h2 className="text-sm font-medium text-txtprimary mb-4">{t("routingDistribution")}</h2>
          {chartData.length === 0 ? (
            <div className="flex-1 flex items-center justify-center text-xs font-mono text-txtmuted border border-dashed border-subtle rounded-md p-6 text-center">
              No completed inferences recorded yet. Real routing metrics appear here automatically.
            </div>
          ) : (
            <div className="h-60 w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={chartData} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
                  <CartesianGrid stroke="#27272A" strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="time" stroke="#71717A" fontSize={10} />
                  <YAxis stroke="#71717A" fontSize={10} allowDecimals={false} />
                  <Tooltip
                    contentStyle={{
                      backgroundColor: "#18181B",
                      borderColor: "#27272A",
                      fontSize: "11px",
                      fontFamily: "JetBrains Mono, monospace",
                    }}
                  />
                  <Bar dataKey="local" stackId="a" fill="#10B981" name="Local LAN" />
                  <Bar dataKey="masked" stackId="a" fill="#F59E0B" name="Masked Cloud" />
                  <Bar dataKey="direct" stackId="a" fill="#3B82F6" name="Direct Cloud" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
