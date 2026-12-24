import React, { useCallback, useEffect, useState } from "react";
import { Check, Copy, Cpu, Download, Layers, Plus, Star, Trash2 } from "lucide-react";
import { apiRequest, ModelCatalogItem, WorkerNode } from "../../lib/api";
import { useApp } from "../../store/appStore";
import { formatBytes, formatMbToGb } from "../../lib/utils";

export const AdminModels: React.FC = () => {
  const { t, notify } = useApp();
  const [tab, setTab] = useState<"catalog" | "rpc">("catalog");
  const [models, setModels] = useState<ModelCatalogItem[]>([]);
  const [nodes, setNodes] = useState<WorkerNode[]>([]);
  const [showAdd, setShowAdd] = useState(false);

  // Add custom GGUF form
  const [slug, setSlug] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [filename, setFilename] = useState("");
  const [downloadUrl, setDownloadUrl] = useState("");
  const [paramsLabel, setParamsLabel] = useState("7B");
  const [quant, setQuant] = useState("Q4_K_M");
  const [tier, setTier] = useState<"eco" | "balanced" | "reasoning">("balanced");

  // RPC Pooling state
  const [selectedNodes, setSelectedNodes] = useState<string[]>([]);
  const [rpcModel, setRpcModel] = useState("");
  const [rpcResult, setRpcResult] = useState<{
    coordinator_command: string;
    worker_commands: Array<{ display_name: string; lan_ip: string; command: string }>;
    combined_vram_mb: number;
    combined_ram_mb: number;
  } | null>(null);
  const [copiedId, setCopiedId] = useState("");

  const loadData = useCallback(async () => {
    try {
      const [mList, nList] = await Promise.all([
        apiRequest<ModelCatalogItem[]>("/api/v1/admin/models"),
        apiRequest<WorkerNode[]>("/api/v1/admin/nodes"),
      ]);
      setModels(mList);
      setNodes(nList);
      if (!rpcModel && mList.length > 0) setRpcModel(mList[0].filename);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to load models", "error");
    }
  }, [notify, rpcModel]);

  useEffect(() => {
    void loadData();
    const id = window.setInterval(() => void loadData(), 3500);
    return () => window.clearInterval(id);
  }, [loadData]);

  const handleDownload = async (id: string) => {
    try {
      await apiRequest(`/api/v1/admin/models/${id}/download`, { method: "POST" });
      notify("LAN Cache download started", "success");
      await loadData();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Download failed", "error");
    }
  };

  const handleSetDefault = async (id: string) => {
    try {
      await apiRequest(`/api/v1/admin/models/${id}/set-default`, { method: "POST" });
      notify("Default local model updated", "success");
      await loadData();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed", "error");
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await apiRequest(`/api/v1/admin/models/${id}`, { method: "DELETE" });
      await loadData();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Delete failed", "error");
    }
  };

  const handleAddModel = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await apiRequest("/api/v1/admin/models", {
        method: "POST",
        body: JSON.stringify({
          slug,
          display_name: displayName,
          filename,
          quantization: quant,
          params_label: paramsLabel,
          download_url: downloadUrl,
          tier,
        }),
      });
      setShowAdd(false);
      setSlug("");
      setDisplayName("");
      setFilename("");
      setDownloadUrl("");
      notify("Custom GGUF added to registry", "success");
      await loadData();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Add failed", "error");
    }
  };

  const handleGenerateRpc = async () => {
    if (selectedNodes.length === 0 || !rpcModel) return;
    try {
      const res = await apiRequest<typeof rpcResult>("/api/v1/admin/rpc/commands", {
        method: "POST",
        body: JSON.stringify({ node_ids: selectedNodes, model_filename: rpcModel }),
      });
      setRpcResult(res);
    } catch (err) {
      notify(err instanceof Error ? err.message : "RPC generation failed", "error");
    }
  };

  const copyText = async (id: string, text: string) => {
    await navigator.clipboard.writeText(text);
    setCopiedId(id);
    window.setTimeout(() => setCopiedId(""), 1400);
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-lg font-semibold tracking-[-0.02em] text-txtprimary">{t("modelsCatalog")}</h1>
          <p className="text-xs text-txtsecondary">Download once to Gateway cache; paired laptops sync over LAN via HTTP Range</p>
        </div>

        <div className="flex items-center gap-2">
          <div className="inline-flex rounded-md border border-subtle bg-surface p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setTab("catalog")}
              className={`px-3 py-1 rounded ${tab === "catalog" ? "bg-elevated text-txtprimary" : "text-txtsecondary"}`}
            >
              {t("catalogTab")}
            </button>
            <button
              type="button"
              onClick={() => setTab("rpc")}
              className={`px-3 py-1 rounded ${tab === "rpc" ? "bg-elevated text-txtprimary" : "text-txtsecondary"}`}
            >
              {t("rpcTab")}
            </button>
          </div>
          {tab === "catalog" && (
            <button
              type="button"
              onClick={() => setShowAdd((v) => !v)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-md bg-ctabg text-ctatext"
            >
              <Plus size={13} strokeWidth={1.5} />
              <span>{t("addCustomModel")}</span>
            </button>
          )}
        </div>
      </div>

      {tab === "catalog" ? (
        <>
          {showAdd && (
            <form onSubmit={handleAddModel} className="bg-surface border border-subtle rounded-lg p-4 grid grid-cols-1 md:grid-cols-3 gap-3">
              <input
                required
                placeholder="Slug (e.g. mistral-7b-q4)"
                value={slug}
                onChange={(e) => setSlug(e.target.value)}
                className="px-3 py-2 text-xs font-mono rounded-md bg-inputbg border border-subtle"
              />
              <input
                required
                placeholder="Display Name"
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
                className="px-3 py-2 text-xs rounded-md bg-inputbg border border-subtle"
              />
              <input
                required
                placeholder="Filename (model.gguf)"
                value={filename}
                onChange={(e) => setFilename(e.target.value)}
                className="px-3 py-2 text-xs font-mono rounded-md bg-inputbg border border-subtle"
              />
              <input
                required
                placeholder="Direct GGUF Download URL (HuggingFace)"
                value={downloadUrl}
                onChange={(e) => setDownloadUrl(e.target.value)}
                className="md:col-span-2 px-3 py-2 text-xs font-mono rounded-md bg-inputbg border border-subtle"
              />
              <div className="flex gap-2">
                <input
                  value={paramsLabel}
                  onChange={(e) => setParamsLabel(e.target.value)}
                  className="w-16 px-2 py-2 text-xs font-mono rounded-md bg-inputbg border border-subtle"
                />
                <select
                  value={tier}
                  onChange={(e) => setTier(e.target.value as "eco" | "balanced" | "reasoning")}
                  className="flex-1 px-2 py-2 text-xs rounded-md bg-inputbg border border-subtle"
                >
                  <option value="eco">eco</option>
                  <option value="balanced">balanced</option>
                  <option value="reasoning">reasoning</option>
                </select>
                <button type="submit" className="px-3 py-2 text-xs font-medium rounded-md bg-ctabg text-ctatext">
                  Save
                </button>
              </div>
            </form>
          )}

          <div className="space-y-2.5">
            {models.map((m) => {
              const prog = m.download_progress;
              const isDownloading = prog && (prog.status === "downloading" || prog.status === "verifying");
              return (
                <div key={m.id} className="bg-surface border border-subtle rounded-lg p-4 space-y-2.5">
                  <div className="flex items-center justify-between gap-3 flex-wrap">
                    <div className="space-y-0.5 min-w-0">
                      <div className="flex items-center gap-2 flex-wrap">
                        <Cpu size={14} strokeWidth={1.5} className="text-txtmuted" />
                        <span className="text-sm font-medium text-txtprimary">{m.display_name}</span>
                        <span className="text-[10px] font-mono uppercase px-1.5 py-0.5 rounded border border-subtle bg-elevated text-txtsecondary">
                          {m.params_label} · {m.quantization} · {m.tier}
                        </span>
                        {m.is_default_local && (
                          <span className="text-[10px] font-mono px-1.5 py-0.5 rounded border border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981]">
                            {t("defaultBadge")}
                          </span>
                        )}
                      </div>
                      <div className="text-[11px] font-mono text-txtmuted tabular-nums">
                        {m.filename} · {formatBytes(m.size_bytes)} · Min {m.min_ram_gb}GB RAM / {m.min_vram_gb}GB VRAM
                      </div>
                    </div>

                    <div className="flex items-center gap-2">
                      {m.is_cached ? (
                        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs font-mono rounded border border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981]">
                          <Check size={12} strokeWidth={1.5} />
                          {t("cachedReady")}
                        </span>
                      ) : (
                        <button
                          type="button"
                          disabled={Boolean(isDownloading)}
                          onClick={() => void handleDownload(m.id)}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-md border border-subtle bg-elevated text-txtprimary hover:border-strong disabled:opacity-50"
                        >
                          <Download size={13} strokeWidth={1.5} />
                          <span>{isDownloading ? `${prog.percent}%` : t("downloadToCache")}</span>
                        </button>
                      )}

                      {!m.is_default_local && (
                        <button
                          type="button"
                          onClick={() => void handleSetDefault(m.id)}
                          className="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs rounded-md border border-subtle text-txtsecondary hover:text-txtprimary hover:bg-elevated"
                        >
                          <Star size={12} strokeWidth={1.5} />
                          <span>{t("setDefault")}</span>
                        </button>
                      )}

                      <button
                        type="button"
                        onClick={() => void handleDelete(m.id)}
                        className="p-1.5 rounded border border-subtle text-txtmuted hover:text-[#EF4444]"
                      >
                        <Trash2 size={13} strokeWidth={1.5} />
                      </button>
                    </div>
                  </div>

                  {prog && prog.status !== "completed" && (
                    <div className="space-y-1">
                      <div className="flex justify-between text-[11px] font-mono tabular-nums text-txtsecondary">
                        <span>{prog.status.toUpperCase()} {prog.error && `— ${prog.error}`}</span>
                        <span>{prog.percent.toFixed(1)}%</span>
                      </div>
                      <div className="h-1.5 bg-elevated rounded overflow-hidden">
                        <div className="h-full bg-[#10B981] transition-all" style={{ width: `${prog.percent}%` }} />
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </>
      ) : (
        <div className="bg-surface border border-subtle rounded-lg p-5 space-y-4">
          <div className="flex items-center gap-2">
            <Layers size={15} strokeWidth={1.5} className="text-[#F59E0B]" />
            <h2 className="text-sm font-medium text-txtprimary">Experimental llama.cpp RPC Memory Pooling</h2>
          </div>
          <p className="text-xs text-txtsecondary">
            Select 2 or more idle LAN laptops to pool VRAM + RAM across machines for 32B–70B models.
          </p>

          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <div className="space-y-2">
              <label className="text-xs text-txtsecondary">Select Nodes</label>
              <div className="space-y-1.5 max-h-48 overflow-y-auto">
                {nodes.length === 0 ? (
                  <div className="text-xs text-txtmuted font-mono p-3 border border-dashed border-subtle rounded">
                    Pair at least one worker laptop first.
                  </div>
                ) : (
                  nodes.map((n) => (
                    <label
                      key={n.id}
                      className="flex items-center justify-between p-2.5 rounded border border-subtle bg-inputbg text-xs cursor-pointer"
                    >
                      <div className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={selectedNodes.includes(n.id)}
                          onChange={(e) =>
                            setSelectedNodes((prev) =>
                              e.target.checked ? [...prev, n.id] : prev.filter((id) => id !== n.id)
                            )
                          }
                        />
                        <span>{n.display_name}</span>
                      </div>
                      <span className="font-mono text-[11px] text-txtmuted">{n.lan_ip} · {formatMbToGb(n.vram_total_mb)}</span>
                    </label>
                  ))
                )}
              </div>
            </div>

            <div className="space-y-3">
              <div className="space-y-1.5">
                <label className="text-xs text-txtsecondary">Target GGUF Filename</label>
                <input
                  value={rpcModel}
                  onChange={(e) => setRpcModel(e.target.value)}
                  className="w-full px-3 py-2 text-xs font-mono rounded-md bg-inputbg border border-subtle"
                />
              </div>
              <button
                type="button"
                disabled={selectedNodes.length === 0}
                onClick={() => void handleGenerateRpc()}
                className="px-4 py-2 text-xs font-medium rounded-md bg-ctabg text-ctatext disabled:opacity-40"
              >
                Generate PowerShell RPC Commands
              </button>
            </div>
          </div>

          {rpcResult && (
            <div className="space-y-3 pt-3 border-t border-subtle">
              <div className="text-xs font-mono text-[#10B981]">
                Pooled Capacity: {formatMbToGb(rpcResult.combined_vram_mb)} VRAM · {formatMbToGb(rpcResult.combined_ram_mb)} RAM
              </div>
              {rpcResult.worker_commands.map((wc, idx) => (
                <div key={wc.lan_ip} className="space-y-1">
                  <div className="flex justify-between text-xs text-txtsecondary">
                    <span>Step {idx + 1}: Run on {wc.display_name} ({wc.lan_ip})</span>
                    <button onClick={() => void copyText(wc.lan_ip, wc.command)} className="font-mono text-[11px] inline-flex items-center gap-1">
                      {copiedId === wc.lan_ip ? <Check size={12} className="text-[#10B981]" /> : <Copy size={12} />}
                      Copy
                    </button>
                  </div>
                  <pre className="p-2.5 rounded bg-inputbg border border-subtle text-[11px] font-mono overflow-x-auto">
                    {wc.command}
                  </pre>
                </div>
              ))}
              <div className="space-y-1">
                <div className="flex justify-between text-xs text-txtsecondary">
                  <span>Coordinator Command (Primary Node)</span>
                  <button onClick={() => void copyText("coord", rpcResult.coordinator_command)} className="font-mono text-[11px] inline-flex items-center gap-1">
                    {copiedId === "coord" ? <Check size={12} className="text-[#10B981]" /> : <Copy size={12} />}
                    Copy
                  </button>
                </div>
                <pre className="p-2.5 rounded bg-inputbg border border-subtle text-[11px] font-mono overflow-x-auto">
                  {rpcResult.coordinator_command}
                </pre>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
};
