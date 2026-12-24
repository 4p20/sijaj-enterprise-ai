import React, { useCallback, useEffect, useState } from "react";
import { Check, Copy, Cpu, Download, Eye, Layers, Plus, Search, Star, Trash2, X } from "lucide-react";
import { apiRequest, ModelCatalogItem, WorkerNode } from "../../lib/api";
import { useApp } from "../../store/appStore";
import { formatBytes, formatMbToGb } from "../../lib/utils";

type FilterTab = "recommended" | "all" | "fast" | "reasoning" | "vision" | "cached";

interface AdvisorResponse {
  target_label: string;
  hardware: { gpu_name: string; backend: string; vram_total_mb: number; ram_total_mb: number };
  models: ModelCatalogItem[];
}

export const AdminModels: React.FC = () => {
  const { lang, t, notify } = useApp();
  const [tab, setTab] = useState<"catalog" | "rpc">("catalog");
  const [filterTab, setFilterTab] = useState<FilterTab>("recommended");
  const [targetNodeId, setTargetNodeId] = useState<string>("local-self");
  const [advisorData, setAdvisorData] = useState<AdvisorResponse | null>(null);
  const [nodes, setNodes] = useState<WorkerNode[]>([]);
  const [showAdd, setShowAdd] = useState(false);

  // HF Repo resolver
  const [hfInput, setHfInput] = useState("");
  const [resolving, setResolving] = useState(false);
  const [resolvedFiles, setResolvedFiles] = useState<
    Array<{ filename: string; size_bytes: number; download_url: string; quantization: string }>
  >([]);

  // Add custom GGUF form
  const [slug, setSlug] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [filename, setFilename] = useState("");
  const [downloadUrl, setDownloadUrl] = useState("");
  const [paramsLabel, setParamsLabel] = useState("7B");
  const [family, setFamily] = useState("Custom");
  const [sizeBytes, setSizeBytes] = useState(0);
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
      const [adv, nList] = await Promise.all([
        apiRequest<AdvisorResponse>(`/api/v1/admin/models/advisor?node_id=${encodeURIComponent(targetNodeId)}`),
        apiRequest<WorkerNode[]>("/api/v1/admin/nodes"),
      ]);
      setAdvisorData(adv);
      setNodes(nList);
      if (!rpcModel && adv.models.length > 0) setRpcModel(adv.models[0].filename);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to load models", "error");
    }
  }, [notify, targetNodeId, rpcModel]);

  useEffect(() => {
    void loadData();
    const id = window.setInterval(() => void loadData(), 4000);
    return () => window.clearInterval(id);
  }, [loadData]);

  const handleResolveHf = async () => {
    if (!hfInput.trim()) return;
    setResolving(true);
    try {
      const res = await apiRequest<{
        mode: string;
        repo: string;
        files: Array<{ filename: string; size_bytes: number; download_url: string; quantization: string }>;
      }>("/api/v1/admin/models/resolve-hf", {
        method: "POST",
        body: JSON.stringify({ repo_or_url: hfInput.trim() }),
      });
      setResolvedFiles(res.files || []);
      if (res.files?.length === 0) notify("No GGUF files found in repository", "warn");
    } catch (err) {
      notify(err instanceof Error ? err.message : "HF resolve failed", "error");
    } finally {
      setResolving(false);
    }
  };

  const handlePickResolved = (f: { filename: string; size_bytes: number; download_url: string; quantization: string }) => {
    setFilename(f.filename);
    setDownloadUrl(f.download_url);
    setSizeBytes(f.size_bytes);
    const stem = f.filename.replace(/\.gguf$/i, "");
    setDisplayName(stem);
    setSlug(stem.toLowerCase().replace(/[^a-z0-9._-]+/g, "-"));
    setResolvedFiles([]);
  };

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
          family,
          size_bytes: sizeBytes,
          quantization: "Q4_K_M",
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
      setSizeBytes(0);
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

  const allModels = advisorData?.models || [];
  const filteredModels = allModels
    .filter((m) => {
      if (filterTab === "recommended") return m.advisor?.fit_status === "optimal" || m.advisor?.fit_status === "good";
      if (filterTab === "fast") return (m.advisor?.load_balance_score || 0) >= 8;
      if (filterTab === "reasoning") return m.tier === "reasoning" || m.quality_tier === "reasoning";
      if (filterTab === "vision") return Boolean(m.is_vision);
      if (filterTab === "cached") return m.is_cached;
      return true;
    })
    .sort((a, b) => (b.advisor?.overall_score || 0) - (a.advisor?.overall_score || 0));

  const fitBadge = (fit?: string) => {
    switch (fit) {
      case "VRAM_FIT":
        return "text-[#10B981] border-[#10B981]/30 bg-[rgba(16,185,129,0.10)]";
      case "HYBRID_FIT":
        return "text-[#F59E0B] border-[#F59E0B]/30 bg-[rgba(245,158,11,0.10)]";
      case "CPU_ONLY":
        return "text-[#3B82F6] border-[#3B82F6]/30 bg-[rgba(59,130,246,0.10)]";
      default:
        return "text-[#EF4444] border-[#EF4444]/30 bg-[rgba(239,68,68,0.10)]";
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-lg font-semibold tracking-[-0.02em] text-txtprimary">{t("modelsCatalog")}</h1>
          <p className="text-xs text-txtsecondary">
            Hardware-aware advisor evaluating 17 verified Hugging Face GGUFs (estimates marked per machine)
          </p>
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
          {/* Target Hardware Strip + Filter Tabs */}
          <div className="bg-surface border border-subtle rounded-lg p-3.5 flex flex-wrap items-center justify-between gap-3">
            <div className="flex items-center gap-3 flex-wrap text-xs">
              <span className="font-mono text-[10px] uppercase text-txtmuted">Target Hardware:</span>
              <select
                value={targetNodeId}
                onChange={(e) => setTargetNodeId(e.target.value)}
                className="px-2.5 py-1.5 rounded-md bg-inputbg border border-subtle font-mono text-xs text-txtprimary"
              >
                <option value="local-self">This PC / Host</option>
                {nodes
                  .filter((n) => n.id !== "local-self")
                  .map((n) => (
                    <option key={n.id} value={n.id}>
                      {n.display_name} ({n.backend.toUpperCase()})
                    </option>
                  ))}
              </select>
              {advisorData && (
                <span className="font-mono text-[11px] text-txtsecondary tabular-nums">
                  {advisorData.hardware.gpu_name} · {formatMbToGb(advisorData.hardware.vram_total_mb)} VRAM ·{" "}
                  {formatMbToGb(advisorData.hardware.ram_total_mb)} RAM
                </span>
              )}
            </div>

            <div className="flex flex-wrap gap-1 text-[11px]">
              {(
                [
                  ["recommended", t("advisorRecommended")],
                  ["all", t("advisorAll")],
                  ["fast", t("advisorFast")],
                  ["reasoning", t("advisorReasoning")],
                  ["vision", t("advisorVision")],
                  ["cached", t("advisorCached")],
                ] as Array<[FilterTab, string]>
              ).map(([fid, label]) => (
                <button
                  key={fid}
                  type="button"
                  onClick={() => setFilterTab(fid)}
                  className={`px-2.5 py-1 rounded-md border transition-colors ${
                    filterTab === fid
                      ? "bg-ctabg text-ctatext border-ctabg font-medium"
                      : "bg-inputbg text-txtsecondary border-subtle hover:text-txtprimary"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          {showAdd && (
            <div className="bg-surface border border-strong rounded-lg p-4 space-y-4">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium text-txtprimary">Add Custom GGUF / Resolve Hugging Face Repo</span>
                <button type="button" onClick={() => setShowAdd(false)} className="text-txtmuted hover:text-txtprimary">
                  <X size={14} />
                </button>
              </div>
              <div className="flex gap-2">
                <input
                  placeholder="Paste HF repo (e.g. unsloth/Qwen3-8B-GGUF) or direct .gguf URL"
                  value={hfInput}
                  onChange={(e) => setHfInput(e.target.value)}
                  className="flex-1 px-3 py-2 text-xs font-mono rounded-md bg-inputbg border border-subtle"
                />
                <button
                  type="button"
                  disabled={resolving || !hfInput.trim()}
                  onClick={() => void handleResolveHf()}
                  className="inline-flex items-center gap-1.5 px-3 py-2 text-xs rounded-md border border-subtle bg-elevated text-txtprimary"
                >
                  <Search size={12} strokeWidth={1.5} />
                  <span>{resolving ? "Checking..." : t("resolveHfRepo")}</span>
                </button>
              </div>
              {resolvedFiles.length > 0 && (
                <div className="max-h-40 overflow-y-auto space-y-1">
                  {resolvedFiles.map((rf) => (
                    <button
                      key={rf.filename}
                      type="button"
                      onClick={() => handlePickResolved(rf)}
                      className="w-full p-2 rounded bg-inputbg border border-subtle hover:border-strong flex items-center justify-between text-xs font-mono"
                    >
                      <span className="truncate">{rf.filename}</span>
                      <span className="text-txtmuted shrink-0 ms-2">
                        {rf.quantization} · {formatBytes(rf.size_bytes)}
                      </span>
                    </button>
                  ))}
                </div>
              )}

              <form onSubmit={handleAddModel} className="grid grid-cols-1 md:grid-cols-3 gap-3 pt-2 border-t border-subtle">
                <input
                  required
                  placeholder="Slug (e.g. qwen3-8b-q4)"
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
                  placeholder="Direct GGUF URL"
                  value={downloadUrl}
                  onChange={(e) => setDownloadUrl(e.target.value)}
                  className="md:col-span-2 px-3 py-2 text-xs font-mono rounded-md bg-inputbg border border-subtle"
                />
                <div className="flex gap-2">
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
            </div>
          )}

          <div className="space-y-2.5">
            {filteredModels.map((m) => {
              const prog = m.download_progress;
              const isDownloading = prog && (prog.status === "downloading" || prog.status === "verifying");
              const adv = m.advisor;
              return (
                <div
                  key={m.id}
                  className={`bg-surface border rounded-lg p-4 space-y-2.5 ${
                    adv?.is_best_overall ? "border-[#10B981]/50" : "border-subtle"
                  }`}
                >
                  <div className="flex items-start justify-between gap-3 flex-wrap">
                    <div className="space-y-1.5 min-w-0 flex-1">
                      <div className="flex items-center gap-2 flex-wrap">
                        {m.is_vision ? (
                          <Eye size={14} strokeWidth={1.5} className="text-[#3B82F6]" />
                        ) : (
                          <Cpu size={14} strokeWidth={1.5} className="text-txtmuted" />
                        )}
                        <span className="text-sm font-medium text-txtprimary">{m.display_name}</span>
                        <span className="text-[10px] font-mono uppercase px-1.5 py-0.5 rounded border border-subtle bg-elevated text-txtprimary">
                          {m.family || "LLM"}
                        </span>
                        <span className="text-[10px] font-mono uppercase px-1.5 py-0.5 rounded border border-subtle bg-inputbg text-txtsecondary">
                          {m.params_label} · {m.quantization} · {formatBytes(m.size_bytes)}
                        </span>
                        {adv && (
                          <span className={`text-[10px] font-mono px-1.5 py-0.5 rounded border ${fitBadge(adv.memory_fit)}`}>
                            {adv.memory_fit.replace("_", " ")} · {adv.est_speed_band}
                          </span>
                        )}
                        {adv?.is_best_overall && (
                          <span className="text-[10px] font-mono px-1.5 py-0.5 rounded border border-[#10B981]/40 bg-[rgba(16,185,129,0.12)] text-[#10B981]">
                            {lang === "ar" ? adv.recommendation_tag_ar : adv.recommendation_tag_en}
                          </span>
                        )}
                        {m.is_default_local && (
                          <span className="text-[10px] font-mono px-1.5 py-0.5 rounded border border-[#3B82F6]/30 bg-[rgba(59,130,246,0.10)] text-[#3B82F6]">
                            {t("defaultBadge")}
                          </span>
                        )}
                      </div>

                      {adv && (
                        <div className="flex flex-wrap items-center gap-4 text-[11px]">
                          <span className="text-txtsecondary">
                            {lang === "ar" ? adv.short_reason_ar : adv.short_reason_en}
                          </span>
                          <div className="inline-flex items-center gap-3 font-mono text-[10px] text-txtmuted tabular-nums">
                            <span>AR {adv.arabic_score}/10</span>
                            <span>LB {adv.load_balance_score}/10</span>
                            <span>{adv.quality_tier.toUpperCase()}</span>
                          </div>
                        </div>
                      )}
                    </div>

                    <div className="flex items-center gap-2 shrink-0">
                      {m.is_cached ? (
                        <span className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs font-mono rounded border border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981]">
                          <Check size={12} strokeWidth={1.5} />
                          {t("cachedReady")}
                        </span>
                      ) : (
                        <button
                          type="button"
                          disabled={Boolean(isDownloading) || adv?.memory_fit === "TOO_LARGE"}
                          onClick={() => void handleDownload(m.id)}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-md border border-subtle bg-elevated text-txtprimary hover:border-strong disabled:opacity-40"
                          title={adv?.memory_fit === "TOO_LARGE" ? "Exceeds target hardware memory" : undefined}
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
                {nodes.map((n) => (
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
                ))}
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
