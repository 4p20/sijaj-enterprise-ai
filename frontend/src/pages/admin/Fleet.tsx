import React, { useCallback, useEffect, useState } from "react";
import { Check, Copy, Download, Laptop, Pause, Play, Plus, PowerOff, Trash2, X } from "lucide-react";
import { apiRequest, PairingCodeData, WorkerNode } from "../../lib/api";
import { useApp } from "../../store/appStore";
import { formatMbToGb, nodeStatusColor } from "../../lib/utils";

export const AdminFleet: React.FC = () => {
  const { t, notify } = useApp();
  const [nodes, setNodes] = useState<WorkerNode[]>([]);
  const [modalOpen, setModalOpen] = useState(false);
  const [labelHint, setLabelHint] = useState("");
  const [pairData, setPairData] = useState<PairingCodeData | null>(null);
  const [countdown, setCountdown] = useState<number>(0);
  const [copiedKey, setCopiedKey] = useState<string>("");

  const loadNodes = useCallback(async () => {
    try {
      const list = await apiRequest<WorkerNode[]>("/api/v1/admin/nodes");
      setNodes(list);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to load nodes", "error");
    }
  }, [notify]);

  useEffect(() => {
    void loadNodes();
    const id = window.setInterval(() => void loadNodes(), 4000);
    return () => window.clearInterval(id);
  }, [loadNodes]);

  useEffect(() => {
    if (!pairData) return;
    const update = () => {
      const diff = Math.max(0, Math.floor((new Date(pairData.expires_at).getTime() - Date.now()) / 1000));
      setCountdown(diff);
    };
    update();
    const id = window.setInterval(update, 1000);
    return () => window.clearInterval(id);
  }, [pairData]);

  const handleGenerateCode = async () => {
    try {
      const res = await apiRequest<PairingCodeData>("/api/v1/admin/nodes/pair-code", {
        method: "POST",
        body: JSON.stringify({ label_hint: labelHint }),
      });
      setPairData(res);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to issue code", "error");
    }
  };

  const handleCopy = async (key: string, text: string) => {
    try {
      await navigator.clipboard.writeText(text);
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey(""), 1600);
    } catch {
      notify("Clipboard copy failed", "error");
    }
  };

  const handleDrain = async (id: string) => {
    try {
      await apiRequest(`/api/v1/admin/nodes/${id}/drain`, { method: "POST" });
      await loadNodes();
      notify("Node drain state updated", "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed", "error");
    }
  };

  const handleUnload = async (id: string) => {
    try {
      await apiRequest(`/api/v1/admin/nodes/${id}/unload`, { method: "POST" });
      await loadNodes();
      notify("Model unloaded from worker", "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Worker unload failed", "error");
    }
  };

  const handleRemove = async (id: string) => {
    try {
      await apiRequest(`/api/v1/admin/nodes/${id}`, { method: "DELETE" });
      await loadNodes();
      notify("Node removed", "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Remove failed", "error");
    }
  };

  const mins = Math.floor(countdown / 60);
  const secs = countdown % 60;

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div>
          <h1 className="text-lg font-semibold tracking-[-0.02em] text-txtprimary">{t("navFleet")}</h1>
          <p className="text-xs text-txtsecondary">Idle-first distributed LAN worker laptops with 3s heartbeats</p>
        </div>
        <button
          type="button"
          onClick={() => {
            setPairData(null);
            setLabelHint("");
            setModalOpen(true);
            void apiRequest<PairingCodeData>("/api/v1/admin/nodes/pair-code", {
              method: "POST",
              body: JSON.stringify({ label_hint: "" }),
            })
              .then(setPairData)
              .catch(() => {});
          }}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium rounded-md bg-ctabg text-ctatext hover:opacity-90"
        >
          <Plus size={14} strokeWidth={1.5} />
          <span>{t("addLaptop")}</span>
        </button>
      </div>

      {/* Nodes Table */}
      <div className="bg-surface border border-subtle rounded-lg overflow-x-auto">
        <table className="w-full text-xs text-start border-collapse">
          <thead>
            <tr className="border-b border-subtle text-[11px] font-mono text-txtmuted uppercase">
              <th className="py-2.5 px-3 text-start font-medium">Node</th>
              <th className="py-2.5 px-3 text-start font-medium">GPU / Backend</th>
              <th className="py-2.5 px-3 text-start font-medium">VRAM / RAM Free</th>
              <th className="py-2.5 px-3 text-start font-medium">Idle / Jobs</th>
              <th className="py-2.5 px-3 text-start font-medium">Model / Speed</th>
              <th className="py-2.5 px-3 text-end font-medium">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-subtle font-mono tabular-nums">
            {nodes.length === 0 ? (
              <tr>
                <td colSpan={6} className="py-12 text-center font-sans text-txtsecondary">
                  {t("noNodesPaired")}
                </td>
              </tr>
            ) : (
              nodes.map((node) => (
                <tr key={node.id} className="hover:bg-elevated/40">
                  <td className="py-3 px-3">
                    <div className="flex items-center gap-2">
                      <span className={`w-2 h-2 rounded-full shrink-0 ${nodeStatusColor(node.status)}`} />
                      <div>
                        <div className="font-sans font-medium text-txtprimary">{node.display_name}</div>
                        <div className="text-[10px] text-txtmuted">
                          {node.lan_ip}:{node.worker_port} · {node.status}
                        </div>
                      </div>
                    </div>
                  </td>
                  <td className="py-3 px-3">
                    <div className="text-txtprimary truncate max-w-[180px]">{node.gpu_name}</div>
                    <div className="text-[10px] text-txtmuted uppercase">
                      {node.backend} · -ngl {node.recommended_ngl}
                    </div>
                  </td>
                  <td className="py-3 px-3">
                    <div className="text-txtprimary">{formatMbToGb(node.vram_free_mb)} / {formatMbToGb(node.vram_total_mb)}</div>
                    <div className="text-[10px] text-txtmuted">RAM {formatMbToGb(node.ram_free_mb)} free</div>
                  </td>
                  <td className="py-3 px-3">
                    <div className="text-txtprimary">{node.idle_seconds}s idle</div>
                    <div className="text-[10px] text-txtmuted">Jobs: {node.active_jobs} · Score: {node.score ?? "--"}</div>
                  </td>
                  <td className="py-3 px-3">
                    <div className="text-txtprimary truncate max-w-[160px]">{node.loaded_model || "Standby"}</div>
                    <div className="text-[10px] text-[#10B981]">{node.tokens_per_sec_avg.toFixed(1)} tok/s</div>
                  </td>
                  <td className="py-3 px-3 text-end">
                    <div className="inline-flex items-center gap-1">
                      <button
                        type="button"
                        onClick={() => void handleUnload(node.id)}
                        className="p-1.5 rounded border border-subtle text-txtsecondary hover:text-txtprimary hover:bg-elevated"
                        title={t("unloadModel")}
                      >
                        <PowerOff size={13} strokeWidth={1.5} />
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleDrain(node.id)}
                        className="p-1.5 rounded border border-subtle text-txtsecondary hover:text-[#F59E0B] hover:bg-elevated"
                        title={node.is_drained ? t("resumeNode") : t("drainNode")}
                      >
                        {node.is_drained ? <Play size={13} strokeWidth={1.5} /> : <Pause size={13} strokeWidth={1.5} />}
                      </button>
                      <button
                        type="button"
                        onClick={() => void handleRemove(node.id)}
                        className="p-1.5 rounded border border-subtle text-txtsecondary hover:text-[#EF4444] hover:bg-elevated"
                        title={t("removeNode")}
                      >
                        <Trash2 size={13} strokeWidth={1.5} />
                      </button>
                    </div>
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>

      {/* + Add Laptop Pairing Modal */}
      {modalOpen && (
        <div
          className="fixed inset-0 z-50 bg-black/70 flex items-center justify-center p-4"
          onClick={() => setModalOpen(false)}
        >
          <div
            className="w-full max-w-xl bg-surface border border-strong rounded-lg p-5 space-y-5"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="flex items-center justify-between border-b border-subtle pb-3">
              <div className="flex items-center gap-2">
                <Laptop size={16} strokeWidth={1.5} className="text-txtprimary" />
                <h2 className="text-sm font-semibold text-txtprimary">{t("pairModalTitle")}</h2>
              </div>
              <button
                type="button"
                onClick={() => setModalOpen(false)}
                className="text-txtmuted hover:text-txtprimary"
              >
                <X size={16} strokeWidth={1.5} />
              </button>
            </div>

            <div className="flex items-center gap-2">
              <input
                value={labelHint}
                onChange={(e) => setLabelHint(e.target.value)}
                placeholder="Optional label e.g. Finance-Laptop-02"
                className="flex-1 px-3 py-2 text-xs rounded-md bg-inputbg border border-subtle text-txtprimary focus:outline-none focus:border-strong"
              />
              <button
                type="button"
                onClick={() => void handleGenerateCode()}
                className="px-3 py-2 text-xs font-medium rounded-md border border-subtle bg-elevated text-txtprimary hover:border-strong"
              >
                New Code
              </button>
            </div>

            {pairData && (
              <div className="space-y-4">
                <div className="p-4 rounded-md bg-inputbg border border-subtle flex items-center justify-between">
                  <div>
                    <div className="text-[11px] text-txtmuted">{t("pairCodeLabel")}</div>
                    <div className="text-3xl font-mono font-semibold tracking-[0.25em] tabular-nums text-txtprimary mt-1">
                      {pairData.code}
                    </div>
                  </div>
                  <div className="text-end font-mono text-xs tabular-nums">
                    <div className="text-txtmuted">{t("pairExpiresIn")}</div>
                    <div className={countdown < 120 ? "text-[#EF4444]" : "text-[#10B981]"}>
                      {String(mins).padStart(2, "0")}:{String(secs).padStart(2, "0")}
                    </div>
                  </div>
                </div>

                <div className="space-y-2">
                  <div className="text-xs font-medium text-txtprimary">Option A — 1-Click Download Bundle (Recommended)</div>
                  <a
                    href={pairData.download_zip_url}
                    className="w-full inline-flex items-center justify-center gap-2 py-2.5 px-4 rounded-md bg-ctabg text-ctatext text-xs font-medium hover:opacity-90"
                  >
                    <Download size={14} strokeWidth={1.5} />
                    <span>{t("downloadWorkerZip")}</span>
                  </a>
                  <p className="text-[11px] text-txtmuted font-mono break-all">
                    URL: {pairData.download_zip_url}
                  </p>
                </div>

                <div className="space-y-2">
                  <div className="flex items-center justify-between">
                    <span className="text-xs font-medium text-txtprimary">Option B — PowerShell 1-Liner on Laptop 2</span>
                    <button
                      type="button"
                      onClick={() => void handleCopy("ps", pairData.powershell_command)}
                      className="inline-flex items-center gap-1 text-[11px] font-mono text-txtsecondary hover:text-txtprimary"
                    >
                      {copiedKey === "ps" ? <Check size={12} className="text-[#10B981]" /> : <Copy size={12} />}
                      <span>{copiedKey === "ps" ? t("copied") : t("copyPowershell")}</span>
                    </button>
                  </div>
                  <pre className="p-3 rounded-md bg-inputbg border border-subtle text-[11px] font-mono text-txtsecondary overflow-x-auto whitespace-pre-wrap break-all">
                    {pairData.powershell_command}
                  </pre>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
