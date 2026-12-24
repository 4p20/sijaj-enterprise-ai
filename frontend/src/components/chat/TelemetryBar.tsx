import React from "react";
import { useApp } from "../../store/appStore";
import { formatMbToGb, routeSignalStyle } from "../../lib/utils";

interface TelemetryBarProps {
  activeRoute?: string;
  lastTtftMs?: number;
  lastTps?: number;
  queuePos?: number;
}

export const TelemetryBar: React.FC<TelemetryBarProps> = ({
  activeRoute,
  lastTtftMs,
  lastTps,
  queuePos,
}) => {
  const { telemetry, t } = useApp();
  const routeKey = activeRoute || (telemetry?.global_airgap ? "LOCAL_LAN" : telemetry?.online_nodes ? "LOCAL_LAN" : telemetry?.cloud_ready ? "DIRECT_CLOUD" : "BLOCKED");
  const sig = routeSignalStyle(routeKey);
  const node = telemetry?.active_node;
  const displayTps = lastTps && lastTps > 0 ? lastTps : telemetry?.avg_tps || 0;
  const qDepth = queuePos && queuePos > 0 ? queuePos : telemetry?.queue_depth || 0;

  return (
    <div className="h-[30px] shrink-0 border-b border-subtle bg-surface px-3 flex items-center justify-between gap-4 overflow-x-auto font-mono text-[11px] tabular-nums text-txtsecondary">
      <div className="flex items-center gap-3 shrink-0">
        <span className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded border text-[10px] font-medium ${sig.badge}`}>
          <span className={`w-1.5 h-1.5 rounded-full ${sig.dot}`} />
          {t(sig.labelKey)}
        </span>
        {telemetry?.global_airgap && (
          <span className="inline-flex items-center gap-1 text-[10px] text-[#10B981] border border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] px-1.5 py-0.5 rounded">
            {t("telemetryAirgap")}
          </span>
        )}
        <span className="text-txtmuted">|</span>
        <span className="truncate max-w-[200px]">
          <span className="text-txtmuted me-1">{t("telemetryNode")}:</span>
          <span className="text-txtprimary">
            {node ? `${node.display_name} (${node.backend.toUpperCase()})` : t("telemetryNoNode")}
          </span>
        </span>
      </div>

      <div className="flex items-center gap-4 shrink-0">
        <span>
          <span className="text-txtmuted me-1">{t("telemetryVram")}:</span>
          <span className="text-txtprimary">
            {telemetry ? `${formatMbToGb(telemetry.vram_free_mb)} / ${formatMbToGb(telemetry.vram_total_mb)}` : "--"}
          </span>
        </span>
        <span>
          <span className="text-txtmuted me-1">{t("telemetryRam")}:</span>
          <span className="text-txtprimary">{telemetry ? formatMbToGb(telemetry.ram_free_mb) : "--"}</span>
        </span>
        <span>
          <span className="text-txtprimary">{displayTps.toFixed(1)}</span>
          <span className="text-txtmuted ms-1">tok/s</span>
        </span>
        {lastTtftMs !== undefined && lastTtftMs > 0 && (
          <span>
            <span className="text-txtmuted me-1">TTFT</span>
            <span className="text-txtprimary">{lastTtftMs}ms</span>
          </span>
        )}
        <span>
          <span className="text-txtmuted me-1">{t("telemetryQueue")}:</span>
          <span className={qDepth > 0 ? "text-[#F59E0B]" : "text-txtprimary"}>{qDepth}</span>
        </span>
      </div>
    </div>
  );
};
