import React, { useCallback, useEffect, useState } from "react";
import {
  ArrowLeft,
  Check,
  Cpu,
  Download,
  FolderSearch,
  HardDrive,
  MessageSquare,
  Play,
  Plus,
  PowerOff,
  RefreshCw,
} from "lucide-react";
import { apiRequest, ModelCatalogItem } from "../lib/api";
import { useApp } from "../store/appStore";
import { SiyajLogo } from "../components/ui/SiyajLogo";
import { formatBytes, formatMbToGb } from "../lib/utils";

interface LocalStatusPayload {
  local_enabled: boolean;
  hardware: {
    hostname: string;
    gpu_name: string;
    backend: string;
    vram_total_mb: number;
    ram_total_mb: number;
    ram_free_mb: number;
    recommended_ngl: number;
  };
  llama_binary_ready: boolean;
  llama_running: boolean;
  loaded_model: string;
  last_tps: number;
  acceleration?: {
    enabled: boolean;
    spec_type: string;
    draft_model: string;
    kv_cache: string;
    last_spec_acceptance?: number;
  };
  binary_download: { status: string; asset: string; percent: number; error: string };
  ollama_running: boolean;
  ollama_models: Array<{ name: string; slug: string; size_bytes: number }>;
  ollama_pull: { status: string; model: string; percent: number; detail: string; error: string };
  models: ModelCatalogItem[];
}

interface ScannedFile {
  filename: string;
  path: string;
  size_bytes: number;
}

export const LocalModelsPage: React.FC = () => {
  const { setMode, setSelectedModel, notify, t } = useApp();
  const [status, setStatus] = useState<LocalStatusPayload | null>(null);
  const [customPath, setCustomPath] = useState("");
  const [customName, setCustomName] = useState("");
  const [scannedFiles, setScannedFiles] = useState<ScannedFile[]>([]);
  const [scanning, setScanning] = useState(false);
  const [ollamaPullName, setOllamaPullName] = useState("qwen2.5:3b");
  const [loadingRef, setLoadingRef] = useState("");

  const loadStatus = useCallback(async () => {
    try {
      const data = await apiRequest<LocalStatusPayload>("/api/v1/local/status");
      setStatus(data);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to load local runtime status", "error");
    }
  }, [notify]);

  useEffect(() => {
    void loadStatus();
    const id = window.setInterval(() => void loadStatus(), 3000);
    return () => window.clearInterval(id);
  }, [loadStatus]);

  const handleInstallEngine = async () => {
    try {
      await apiRequest("/api/v1/local/engine/install", { method: "POST" });
      notify("Engine installation started", "success");
      await loadStatus();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Install failed", "error");
    }
  };

  const handleDownloadModel = async (id: string) => {
    try {
      await apiRequest(`/api/v1/local/models/${id}/download`, { method: "POST" });
      notify("Model download started", "success");
      await loadStatus();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Download failed", "error");
    }
  };

  const handleImport = async (pathToImport: string, displayLabel = "") => {
    try {
      const res = await apiRequest<ModelCatalogItem>("/api/v1/local/models/import-path", {
        method: "POST",
        body: JSON.stringify({ file_path: pathToImport, display_name: displayLabel }),
      });
      setCustomPath("");
      setCustomName("");
      notify(`Imported ${res.filename}`, "success");
      await loadStatus();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Import failed", "error");
    }
  };

  const handleScan = async () => {
    setScanning(true);
    try {
      const files = await apiRequest<ScannedFile[]>("/api/v1/local/models/scan");
      setScannedFiles(files);
      if (files.length === 0) {
        notify("No .gguf files found in Downloads / LM Studio / HuggingFace cache", "warn");
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : "Scan failed", "error");
    } finally {
      setScanning(false);
    }
  };

  const handleLoadModel = async (modelRef: string) => {
    setLoadingRef(modelRef);
    try {
      await apiRequest("/api/v1/local/models/load", {
        method: "POST",
        body: JSON.stringify({ model: modelRef }),
      });
      setSelectedModel(modelRef);
      notify(`Loaded ${modelRef}`, "success");
      await loadStatus();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Load failed", "error");
    } finally {
      setLoadingRef("");
    }
  };

  const handleUnload = async () => {
    try {
      await apiRequest("/api/v1/local/models/unload", { method: "POST" });
      notify("Model unloaded from GPU/RAM", "success");
      await loadStatus();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Unload failed", "error");
    }
  };

  const handleOllamaPull = async () => {
    if (!ollamaPullName.trim()) return;
    try {
      await apiRequest("/api/v1/local/ollama/pull", {
        method: "POST",
        body: JSON.stringify({ model_name: ollamaPullName.trim() }),
      });
      notify(`Pulling ${ollamaPullName.trim()} via Ollama`, "success");
      await loadStatus();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Ollama pull failed", "error");
    }
  };

  const hw = status?.hardware;
  const binDl = status?.binary_download;
  const isBinInstalling = binDl && (binDl.status === "downloading" || binDl.status === "extracting");

  return (
    <div className="min-h-screen bg-canvas text-txtprimary flex flex-col">
      <header className="h-12 shrink-0 border-b border-subtle bg-surface px-4 flex items-center justify-between">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => setMode("chat")}
            className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs rounded-md border border-subtle bg-inputbg text-txtsecondary hover:text-txtprimary"
          >
            <ArrowLeft size={13} strokeWidth={1.5} />
            <span>{t("backToChat")}</span>
          </button>
          <SiyajLogo size={20} label={t("brand")} />
          <span className="text-xs font-mono text-txtmuted">/ {t("localModels")}</span>
        </div>
        <button
          type="button"
          onClick={() => void loadStatus()}
          className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs rounded-md border border-subtle text-txtsecondary hover:text-txtprimary"
        >
          <RefreshCw size={12} strokeWidth={1.5} />
          <span>Refresh</span>
        </button>
      </header>

      <main className="flex-1 overflow-y-auto p-6">
        <div className="max-w-5xl mx-auto space-y-6">
          <div className="space-y-1">
            <h1 className="text-lg font-semibold tracking-[-0.02em] text-txtprimary">{t("localModelsTitle")}</h1>
            <p className="text-xs text-txtsecondary">{t("localModelsDesc")}</p>
          </div>

          {/* Hardware + Engine Strip */}
          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <div className="bg-surface border border-subtle rounded-lg p-4 space-y-1.5">
              <div className="text-[11px] font-mono text-txtmuted uppercase">GPU / Hardware</div>
              <div className="text-sm font-medium text-txtprimary truncate">{hw?.gpu_name || "Detecting..."}</div>
              <div className="text-[11px] font-mono tabular-nums text-txtsecondary">
                {hw ? `${hw.backend.toUpperCase()} · ${formatMbToGb(hw.vram_total_mb)} VRAM · ${formatMbToGb(hw.ram_free_mb)} RAM Free` : "--"}
              </div>
            </div>

            <div className="bg-surface border border-subtle rounded-lg p-4 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-mono text-txtmuted uppercase">llama-server Engine</span>
                <span
                  className={`text-[10px] font-mono px-1.5 py-0.5 rounded border ${
                    status?.llama_binary_ready
                      ? "text-[#10B981] border-[#10B981]/30 bg-[rgba(16,185,129,0.10)]"
                      : "text-[#F59E0B] border-[#F59E0B]/30 bg-[rgba(245,158,11,0.10)]"
                  }`}
                >
                  {status?.llama_binary_ready ? t("engineReady") : t("engineMissing")}
                </span>
              </div>
              {status?.llama_binary_ready ? (
                <div className="space-y-1.5">
                  <div className="flex items-center justify-between text-xs gap-2">
                    <span className="font-mono text-txtsecondary truncate">
                      {status.llama_running ? `Loaded: ${status.loaded_model}` : "Standby (Auto-loads on chat)"}
                    </span>
                    {status.llama_running && (
                      <button
                        type="button"
                        onClick={() => void handleUnload()}
                        className="inline-flex items-center gap-1 px-2 py-1 rounded border border-subtle text-[11px] text-txtsecondary hover:text-[#EF4444] shrink-0"
                      >
                        <PowerOff size={11} strokeWidth={1.5} />
                        <span>{t("unloadModel")}</span>
                      </button>
                    )}
                  </div>
                  {status.llama_running && status.acceleration?.enabled && (
                    <div className="inline-flex items-center gap-1.5 text-[10px] font-mono tabular-nums px-1.5 py-0.5 rounded border border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981]">
                      <span>TURBO · {status.acceleration.spec_type}</span>
                      {status.last_tps > 0 && <span>· {status.last_tps.toFixed(1)} tok/s</span>}
                    </div>
                  )}
                </div>
              ) : (
                <button
                  type="button"
                  disabled={Boolean(isBinInstalling)}
                  onClick={() => void handleInstallEngine()}
                  className="w-full inline-flex items-center justify-center gap-1.5 py-1.5 text-xs font-medium rounded-md bg-ctabg text-ctatext disabled:opacity-50"
                >
                  <Download size={13} strokeWidth={1.5} />
                  <span>{isBinInstalling ? `${binDl.status} ${binDl.percent}%` : t("installEngine")}</span>
                </button>
              )}
            </div>

            <div className="bg-surface border border-subtle rounded-lg p-4 space-y-2">
              <div className="flex items-center justify-between">
                <span className="text-[11px] font-mono text-txtmuted uppercase">Ollama Bridge</span>
                <span
                  className={`text-[10px] font-mono px-1.5 py-0.5 rounded border ${
                    status?.ollama_running
                      ? "text-[#10B981] border-[#10B981]/30 bg-[rgba(16,185,129,0.10)]"
                      : "text-txtmuted border-subtle bg-elevated"
                  }`}
                >
                  {status?.ollama_running ? t("ollamaConnected") : t("ollamaOffline")}
                </span>
              </div>
              {status?.ollama_running ? (
                <div className="flex gap-1.5">
                  <input
                    value={ollamaPullName}
                    onChange={(e) => setOllamaPullName(e.target.value)}
                    placeholder="qwen2.5:3b"
                    className="flex-1 px-2 py-1 text-xs font-mono rounded bg-inputbg border border-subtle"
                  />
                  <button
                    type="button"
                    onClick={() => void handleOllamaPull()}
                    className="px-2.5 py-1 text-xs rounded border border-subtle bg-elevated hover:border-strong"
                  >
                    Pull
                  </button>
                </div>
              ) : (
                <div className="text-[11px] text-txtmuted">
                  Optional — start Ollama anytime and models appear here automatically.
                </div>
              )}
            </div>
          </div>

          {/* Ollama Installed Models */}
          {status?.ollama_running && status.ollama_models.length > 0 && (
            <div className="bg-surface border border-subtle rounded-lg p-4 space-y-3">
              <h2 className="text-xs font-mono uppercase text-txtmuted">Installed Ollama Models</h2>
              <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                {status.ollama_models.map((om) => (
                  <div key={om.slug} className="p-3 rounded-md bg-inputbg border border-subtle flex items-center justify-between gap-2">
                    <div className="min-w-0">
                      <div className="text-xs font-mono font-medium text-txtprimary truncate">{om.name}</div>
                      <div className="text-[10px] font-mono text-txtmuted">{formatBytes(om.size_bytes)}</div>
                    </div>
                    <button
                      type="button"
                      onClick={() => {
                        setSelectedModel(om.slug);
                        setMode("chat");
                      }}
                      className="inline-flex items-center gap-1 px-2.5 py-1 text-xs rounded-md bg-ctabg text-ctatext"
                    >
                      <MessageSquare size={12} strokeWidth={1.5} />
                      <span>{t("useInChat")}</span>
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* Import Local .gguf from Disk */}
          <div className="bg-surface border border-subtle rounded-lg p-4 space-y-3">
            <div className="flex items-center justify-between flex-wrap gap-2">
              <div className="flex items-center gap-2">
                <HardDrive size={15} strokeWidth={1.5} className="text-txtmuted" />
                <h2 className="text-sm font-medium text-txtprimary">{t("importGgufTitle")}</h2>
              </div>
              <button
                type="button"
                disabled={scanning}
                onClick={() => void handleScan()}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-md border border-subtle bg-elevated text-txtprimary hover:border-strong"
              >
                <FolderSearch size={13} strokeWidth={1.5} />
                <span>{scanning ? "Scanning..." : t("scanPcGguf")}</span>
              </button>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-4 gap-2">
              <input
                value={customPath}
                onChange={(e) => setCustomPath(e.target.value)}
                placeholder="C:\Users\...\Downloads\model.gguf"
                className="md:col-span-2 px-3 py-2 text-xs font-mono rounded-md bg-inputbg border border-subtle"
              />
              <input
                value={customName}
                onChange={(e) => setCustomName(e.target.value)}
                placeholder="Display Name (optional)"
                className="px-3 py-2 text-xs rounded-md bg-inputbg border border-subtle"
              />
              <button
                type="button"
                disabled={!customPath.trim()}
                onClick={() => void handleImport(customPath, customName)}
                className="inline-flex items-center justify-center gap-1.5 px-3 py-2 text-xs font-medium rounded-md bg-ctabg text-ctatext disabled:opacity-40"
              >
                <Plus size={13} strokeWidth={1.5} />
                <span>{t("importBtn")}</span>
              </button>
            </div>

            {scannedFiles.length > 0 && (
              <div className="pt-2 space-y-1.5 max-h-48 overflow-y-auto">
                {scannedFiles.map((sf) => (
                  <div key={sf.path} className="p-2.5 rounded bg-inputbg border border-subtle flex items-center justify-between gap-2 text-xs">
                    <div className="min-w-0">
                      <div className="font-mono text-txtprimary truncate">{sf.filename}</div>
                      <div className="text-[10px] font-mono text-txtmuted truncate">
                        {formatBytes(sf.size_bytes)} · {sf.path}
                      </div>
                    </div>
                    <button
                      type="button"
                      onClick={() => void handleImport(sf.path)}
                      className="px-2.5 py-1 rounded border border-subtle bg-elevated text-txtprimary hover:border-strong shrink-0"
                    >
                      {t("importBtn")}
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* Open GGUF Catalog */}
          <div className="space-y-2.5">
            <h2 className="text-xs font-mono uppercase text-txtmuted">Open GGUF Models (1-Click Download)</h2>
            {(status?.models || []).map((m) => {
              const prog = m.download_progress;
              const isDl = prog && (prog.status === "downloading" || prog.status === "verifying");
              const isLoaded = status?.llama_running && status.loaded_model === m.filename;
              return (
                <div key={m.id} className="bg-surface border border-subtle rounded-lg p-4 space-y-2.5">
                  <div className="flex items-center justify-between gap-3 flex-wrap">
                    <div className="space-y-0.5 min-w-0">
                      <div className="flex items-center gap-2 flex-wrap">
                        <Cpu size={14} strokeWidth={1.5} className="text-txtmuted" />
                        <span className="text-sm font-medium text-txtprimary">{m.display_name}</span>
                        <span className="text-[10px] font-mono uppercase px-1.5 py-0.5 rounded border border-subtle bg-elevated text-txtsecondary">
                          {m.params_label} · {m.quantization}
                        </span>
                        {m.is_cached && (
                          <span className="inline-flex items-center gap-1 text-[10px] font-mono px-1.5 py-0.5 rounded border border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981]">
                            <Check size={10} strokeWidth={1.5} /> READY
                          </span>
                        )}
                      </div>
                      <div className="text-[11px] font-mono text-txtmuted tabular-nums">
                        {m.filename} · {formatBytes(m.size_bytes)} · Min {m.min_ram_gb}GB RAM / {m.min_vram_gb}GB VRAM
                      </div>
                    </div>

                    <div className="flex items-center gap-2">
                      {m.is_cached ? (
                        <>
                          <button
                            type="button"
                            disabled={loadingRef === m.filename}
                            onClick={() => void handleLoadModel(m.filename)}
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-md border border-subtle bg-elevated text-txtprimary hover:border-strong disabled:opacity-50"
                          >
                            <Play size={12} strokeWidth={1.5} />
                            <span>{loadingRef === m.filename ? "Loading..." : isLoaded ? "Loaded" : t("loadNow")}</span>
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setSelectedModel(m.filename);
                              setMode("chat");
                            }}
                            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-md bg-ctabg text-ctatext"
                          >
                            <MessageSquare size={12} strokeWidth={1.5} />
                            <span>{t("useInChat")}</span>
                          </button>
                        </>
                      ) : (
                        <button
                          type="button"
                          disabled={Boolean(isDl)}
                          onClick={() => void handleDownloadModel(m.id)}
                          className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-md bg-ctabg text-ctatext disabled:opacity-50"
                        >
                          <Download size={13} strokeWidth={1.5} />
                          <span>{isDl ? `${prog.percent}%` : t("downloadToCache")}</span>
                        </button>
                      )}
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
        </div>
      </main>
    </div>
  );
};
