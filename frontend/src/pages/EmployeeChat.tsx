import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  ChevronDown,
  ChevronRight,
  Command,
  Cpu,
  Download,
  FileText,
  HardDrive,
  Languages,
  LogOut,
  Menu,
  Moon,
  Paperclip,
  Plus,
  Search,
  Send,
  Settings,
  Shield,
  Square,
  Sun,
  Trash2,
  Wifi,
  X,
} from "lucide-react";
import {
  apiRequest,
  AttachmentMeta,
  ChatMessage,
  Conversation,
  RouteDecision,
  streamChatMessage,
} from "../lib/api";
import { useApp } from "../store/appStore";
import { SiyajLogo } from "../components/ui/SiyajLogo";
import { TelemetryBar } from "../components/chat/TelemetryBar";
import { MarkdownContent } from "../components/chat/MarkdownContent";
import { formatBytes, routeSignalStyle } from "../lib/utils";

const RedactionReceipt: React.FC<{
  summary: Record<string, number>;
  routePath?: string;
  modelUsed?: string;
  nodeName?: string;
  providerName?: string;
  scalingApplied?: boolean;
  extractedChars?: number;
  extractedTokens?: number;
  attachedFiles?: number;
  promptTokens?: number;
}> = ({
  summary,
  routePath,
  modelUsed,
  nodeName,
  providerName,
  scalingApplied,
  extractedChars,
  extractedTokens,
  attachedFiles,
  promptTokens,
}) => {
  const { t } = useApp();
  const [open, setOpen] = useState(false);
  const entries = Object.entries(summary || {}).filter(([, v]) => v > 0);
  const hasDoc = Boolean((extractedChars && extractedChars > 0) || (attachedFiles && attachedFiles > 0));
  if (!routePath && entries.length === 0 && !hasDoc) return null;

  const total = entries.reduce((acc, [, v]) => acc + v, 0);
  const sig = routeSignalStyle(routePath);
  const targetLabel = providerName || nodeName || "";

  return (
    <div className="mt-2.5 border border-subtle rounded-md bg-surface overflow-hidden">
      <button
        type="button"
        onClick={() => setOpen((o) => !o)}
        className="w-full px-3 py-1.5 flex items-center justify-between gap-2 text-[11px] font-mono text-txtsecondary hover:bg-elevated flex-wrap"
      >
        <span className="inline-flex items-center gap-2 flex-wrap">
          <Shield size={12} strokeWidth={1.5} className={routePath === "MASKED_CLOUD_PROXY" ? "text-[#F59E0B]" : "text-[#10B981]"} />
          <span>{t("redactionReceipt")}</span>
          {routePath && (
            <span className={`px-1.5 py-0.2 rounded border text-[10px] ${sig.badge}`}>
              {routePath}
            </span>
          )}
          {modelUsed && (
            <span className="px-1.5 py-0.2 rounded bg-elevated border border-subtle text-[10px] text-txtprimary max-w-[190px] truncate">
              {modelUsed}
            </span>
          )}
          {hasDoc && (
            <span className="px-1.5 py-0.2 rounded bg-elevated border border-subtle text-[10px] text-txtsecondary tabular-nums">
              DOC: {(extractedChars || 0).toLocaleString()} chars · {extractedTokens || 0} tok
            </span>
          )}
          {(entries.length > 0 || routePath === "MASKED_CLOUD_PROXY") && (
            <span className="text-[#10B981] bg-[rgba(16,185,129,0.10)] border border-[#10B981]/30 px-1.5 py-0.2 rounded text-[10px]">
              {t("zeroRawLeaks")}
            </span>
          )}
        </span>
        <span className="inline-flex items-center gap-1.5 text-txtmuted tabular-nums shrink-0">
          <span>{total > 0 ? `${total} redacted` : `${promptTokens || 0} tok`}</span>
          {open ? <ChevronDown size={13} strokeWidth={1.5} /> : <ChevronRight size={13} strokeWidth={1.5} />}
        </span>
      </button>
      {open && (
        <div className="px-3 py-2 border-t border-subtle space-y-2 font-mono text-[11px] tabular-nums">
          <div className="flex flex-wrap gap-1.5">
            {routePath && (
              <span className="px-2 py-0.5 rounded bg-inputbg border border-subtle text-txtsecondary">
                ROUTE: <span className="text-txtprimary">{routePath}</span>
              </span>
            )}
            {modelUsed && (
              <span className="px-2 py-0.5 rounded bg-inputbg border border-subtle text-txtsecondary">
                MODEL: <span className="text-txtprimary">{modelUsed}</span>
              </span>
            )}
            {targetLabel && (
              <span className="px-2 py-0.5 rounded bg-inputbg border border-subtle text-txtsecondary">
                ENGINE: <span className="text-txtprimary">{targetLabel}</span>
              </span>
            )}
            <span className="px-2 py-0.5 rounded bg-inputbg border border-subtle text-txtsecondary">
              DOC_EXTRACTED:{" "}
              <span className="text-txtprimary">
                {(extractedChars || 0).toLocaleString()} chars / {extractedTokens || 0} tok ({attachedFiles || 0} file)
              </span>
            </span>
          </div>
          {(entries.length > 0 || scalingApplied) && (
            <div className="flex flex-wrap gap-1.5">
              {entries.map(([cat, count]) => (
                <span key={cat} className="px-2 py-0.5 rounded bg-elevated border border-subtle text-txtprimary">
                  {cat}: {count}
                </span>
              ))}
              {scalingApplied && (
                <span className="px-2 py-0.5 rounded border border-[#F59E0B]/30 bg-[rgba(245,158,11,0.10)] text-[#F59E0B]">
                  LINEAR_SCALE: ACTIVE
                </span>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
};

export const EmployeeChat: React.FC = () => {
  const {
    user,
    lang,
    theme,
    toggleLang,
    toggleTheme,
    setMode,
    setCmdOpen,
    logout,
    notify,
    selectedModel,
    setSelectedModel,
    selectedNodeId,
    setSelectedNodeId,
    t,
  } = useApp();
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [availableModels, setAvailableModels] = useState<Array<{ value: string; label: string }>>([]);
  const [availableNodes, setAvailableNodes] = useState<Array<{ id: string; display_name: string; backend: string }>>([]);
  const [hasLocalModel, setHasLocalModel] = useState(true);
  const [conversations, setConversations] = useState<Conversation[]>([]);
  const [searchQuery, setSearchQuery] = useState("");
  const [activeConvId, setActiveConvId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [input, setInput] = useState("");
  const [forceLocal, setForceLocal] = useState(false);
  const [attachments, setAttachments] = useState<AttachmentMeta[]>([]);
  const [previewRoute, setPreviewRoute] = useState<RouteDecision | null>(null);
  const [streaming, setStreaming] = useState(false);
  const [activeRoute, setActiveRoute] = useState<string | undefined>(undefined);
  const [lastTtft, setLastTtft] = useState<number>(0);
  const [lastTps, setLastTps] = useState<number>(0);
  const [queuePos, setQueuePos] = useState<number>(0);

  const abortRef = useRef<AbortController | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  const loadConversations = useCallback(async () => {
    try {
      const list = await apiRequest<Conversation[]>("/api/v1/chat/conversations");
      setConversations(list);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to load conversations", "error");
    }
  }, [notify]);

  const loadLocalChoices = useCallback(async () => {
    try {
      const [localSt, nodeList] = await Promise.all([
        apiRequest<{
          ollama_models: Array<{ name: string; slug: string }>;
          models: Array<{ slug: string; filename: string; display_name: string; is_cached: boolean }>;
        }>("/api/v1/local/status"),
        apiRequest<Array<{ id: string; display_name: string; backend: string }>>("/api/v1/local/nodes"),
      ]);
      const opts: Array<{ value: string; label: string }> = [];
      for (const m of localSt.models || []) {
        if (m.is_cached) {
          opts.push({ value: m.filename, label: m.display_name });
        }
      }
      for (const om of localSt.ollama_models || []) {
        opts.push({ value: om.slug, label: `Ollama · ${om.name}` });
      }
      setAvailableModels(opts);
      setHasLocalModel(opts.length > 0);
      setAvailableNodes(nodeList || []);
    } catch {
      // keep silent in background poll
    }
  }, []);

  useEffect(() => {
    void loadConversations();
    void loadLocalChoices();
    const id = window.setInterval(() => void loadLocalChoices(), 8000);
    return () => window.clearInterval(id);
  }, [loadConversations, loadLocalChoices]);

  useEffect(() => {
    if (!activeConvId) {
      setMessages([]);
      return;
    }
    let cancelled = false;
    apiRequest<ChatMessage[]>(`/api/v1/chat/conversations/${activeConvId}/messages`)
      .then((rows) => {
        if (!cancelled) setMessages(rows);
      })
      .catch((err) => notify(err instanceof Error ? err.message : "Failed to load messages", "error"));
    return () => {
      cancelled = true;
    };
  }, [activeConvId, notify]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages.length, streaming]);

  // Debounced live pre-send routing preview
  useEffect(() => {
    if (!input.trim() && attachments.length === 0) {
      setPreviewRoute(null);
      return;
    }
    const timer = window.setTimeout(() => {
      apiRequest<RouteDecision>("/api/v1/chat/preview-route", {
        method: "POST",
        body: JSON.stringify({
          content: input,
          force_local: forceLocal,
          attachment_ids: attachments.map((a) => a.id),
        }),
      })
        .then(setPreviewRoute)
        .catch(() => {});
    }, 280);
    return () => window.clearTimeout(timer);
  }, [input, forceLocal, attachments]);

  const handleNewChat = () => {
    if (streaming) abortRef.current?.abort();
    setActiveConvId(null);
    setMessages([]);
    setAttachments([]);
    setActiveRoute(undefined);
  };

  const handleDeleteConv = async (id: string, e: React.MouseEvent) => {
    e.stopPropagation();
    try {
      await apiRequest(`/api/v1/chat/conversations/${id}`, { method: "DELETE" });
      setConversations((prev) => prev.filter((c) => c.id !== id));
      if (activeConvId === id) {
        setActiveConvId(null);
        setMessages([]);
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : "Delete failed", "error");
    }
  };

  const handleFileUpload = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    for (const file of Array.from(files)) {
      const form = new FormData();
      form.append("file", file);
      try {
        const res = await apiRequest<{
          attachment_id: string;
          filename: string;
          size_bytes: number;
          estimated_tokens: number;
          is_sensitive: boolean;
          pii_counts: Record<string, number>;
        }>("/api/v1/chat/upload", { method: "POST", body: form });
        setAttachments((prev) => [
          ...prev,
          {
            id: res.attachment_id,
            filename: res.filename,
            size_bytes: res.size_bytes,
            tokens: res.estimated_tokens,
            is_sensitive: res.is_sensitive,
            pii_counts: res.pii_counts,
          },
        ]);
        notify(`${res.filename} parsed (${res.estimated_tokens} tok)`, "success");
      } catch (err) {
        notify(err instanceof Error ? err.message : "Upload failed", "error");
      }
    }
    if (fileInputRef.current) fileInputRef.current.value = "";
  };

  const handleSend = async () => {
    const prompt = input.trim();
    if (!prompt || streaming) return;

    let convId = activeConvId;
    if (!convId) {
      try {
        const created = await apiRequest<Conversation>("/api/v1/chat/conversations", {
          method: "POST",
          body: JSON.stringify({ title: prompt.slice(0, 60) }),
        });
        convId = created.id;
        setActiveConvId(convId);
        setConversations((prev) => [created, ...prev]);
      } catch (err) {
        notify(err instanceof Error ? err.message : "Failed to create conversation", "error");
        return;
      }
    }

    const usedAttachments = [...attachments];
    const tempUserId = `tmp-u-${Date.now()}`;
    const tempAsstId = `tmp-a-${Date.now()}`;

    setInput("");
    setAttachments([]);
    setPreviewRoute(null);
    setStreaming(true);
    setQueuePos(0);

    setMessages((prev) => [
      ...prev,
      {
        id: tempUserId,
        conversation_id: convId!,
        role: "user",
        content: prompt,
        attachments: usedAttachments,
        created_at: new Date().toISOString(),
      },
      {
        id: tempAsstId,
        conversation_id: convId!,
        role: "assistant",
        content: "",
        created_at: new Date().toISOString(),
      },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;

    try {
      await streamChatMessage(
        {
          conversation_id: convId,
          content: prompt,
          force_local: forceLocal,
          attachment_ids: usedAttachments.map((a) => a.id),
          model_slug: selectedModel || null,
          preferred_node_id: selectedNodeId || null,
        },
        {
          onMeta: (meta) => {
            const rp = String(meta.route_path || "");
            setActiveRoute(rp);
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAsstId
                  ? {
                      ...m,
                      route_path: rp,
                      redaction_summary: (meta.pii_counts as Record<string, number>) || m.redaction_summary,
                      extracted_chars: Number(meta.extracted_chars || 0),
                      extracted_tokens: Number(meta.extracted_tokens || 0),
                      attached_files: Number(meta.attached_files || 0),
                      prompt_tokens: Number(meta.estimated_tokens || 0),
                    }
                  : m
              )
            );
          },
          onNode: (nodeInfo) => {
            setQueuePos(0);
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAsstId
                  ? {
                      ...m,
                      node_name: String(nodeInfo.node_name || ""),
                      model_used: String(nodeInfo.model || ""),
                    }
                  : m
              )
            );
          },
          onQueue: (q) => setQueuePos(q.queue_position),
          onDelta: (text) => {
            setMessages((prev) =>
              prev.map((m) => (m.id === tempAsstId ? { ...m, content: m.content + text } : m))
            );
          },
          onDone: (done) => {
            const ttft = Number(done.ttft_ms || 0);
            const tps = Number(done.tokens_per_sec || 0);
            setLastTtft(ttft);
            setLastTps(tps);
            setQueuePos(0);
            setActiveRoute(String(done.route_path || ""));
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAsstId
                  ? {
                      ...m,
                      id: String(done.message_id || tempAsstId),
                      route_path: String(done.route_path || m.route_path || ""),
                      node_name: String(done.node_name || m.node_name || ""),
                      provider_name: String(done.provider_name || m.provider_name || ""),
                      model_used: String(done.model_used || m.model_used || ""),
                      redaction_summary: (done.redaction_summary as Record<string, number>) || m.redaction_summary,
                      scaling_applied: Boolean(done.scaling_applied),
                      extracted_chars: Number(done.extracted_chars ?? m.extracted_chars ?? 0),
                      extracted_tokens: Number(done.extracted_tokens ?? m.extracted_tokens ?? 0),
                      attached_files: Number(done.attached_files ?? m.attached_files ?? 0),
                      prompt_tokens: Number(done.prompt_tokens ?? m.prompt_tokens ?? 0),
                      ttft_ms: ttft,
                      tokens_per_sec: tps,
                    }
                  : m
              )
            );
            void loadConversations();
          },
          onError: (msg) => notify(msg, "error"),
        },
        controller.signal
      );
    } catch (err) {
      if ((err as Error).name !== "AbortError") {
        notify(err instanceof Error ? err.message : "Streaming error", "error");
      }
    } finally {
      setStreaming(false);
      abortRef.current = null;
    }
  };

  const filteredConvs = conversations.filter((c) =>
    c.title.toLowerCase().includes(searchQuery.trim().toLowerCase())
  );

  const previewSig = previewRoute ? routeSignalStyle(previewRoute.route_path) : null;

  return (
    <div className="h-screen flex bg-canvas text-txtprimary overflow-hidden">
      {/* Collapsible 240px Sidebar */}
      {sidebarOpen && (
        <aside className="w-[240px] shrink-0 bg-surface border-e border-subtle flex flex-col">
          <div className="h-12 px-3 flex items-center justify-between border-b border-subtle">
            <SiyajLogo size={22} label={t("brand")} />
            <button
              type="button"
              onClick={handleNewChat}
              className="inline-flex items-center gap-1 px-2 py-1 text-xs rounded-md bg-ctabg text-ctatext hover:opacity-90"
            >
              <Plus size={13} strokeWidth={1.5} />
              <span>{t("newChat")}</span>
            </button>
          </div>

          <div className="p-2.5 border-b border-subtle">
            <div className="flex items-center gap-2 px-2.5 py-1.5 rounded-md bg-inputbg border border-subtle">
              <Search size={13} strokeWidth={1.5} className="text-txtmuted shrink-0" />
              <input
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder={t("searchChats")}
                className="w-full bg-transparent text-xs text-txtprimary placeholder:text-txtmuted focus:outline-none"
              />
            </div>
          </div>

          <div className="flex-1 overflow-y-auto p-1.5 space-y-0.5">
            {filteredConvs.map((conv) => (
              <div
                key={conv.id}
                onClick={() => setActiveConvId(conv.id)}
                className={`group flex items-center justify-between gap-2 px-2.5 py-2 rounded-md text-xs cursor-pointer ${
                  activeConvId === conv.id
                    ? "bg-elevated text-txtprimary border border-subtle"
                    : "text-txtsecondary hover:bg-elevated/60 hover:text-txtprimary border border-transparent"
                }`}
              >
                <span className="truncate">{conv.title}</span>
                <button
                  type="button"
                  onClick={(e) => handleDeleteConv(conv.id, e)}
                  className="opacity-0 group-hover:opacity-100 text-txtmuted hover:text-[#EF4444] shrink-0"
                  aria-label="Delete"
                >
                  <Trash2 size={12} strokeWidth={1.5} />
                </button>
              </div>
            ))}
          </div>

          <div className="p-2.5 border-t border-subtle space-y-1.5">
            <button
              type="button"
              onClick={() => setMode("models")}
              className="w-full flex items-center gap-2 px-2.5 py-2 text-xs rounded-md border border-subtle bg-inputbg text-txtprimary hover:bg-elevated hover:border-strong"
            >
              <Cpu size={14} strokeWidth={1.5} className="text-[#10B981]" />
              <span>{t("localModels")}</span>
            </button>
            <button
              type="button"
              onClick={() => setMode("connect")}
              className="w-full flex items-center gap-2 px-2.5 py-2 text-xs rounded-md border border-subtle bg-inputbg text-txtprimary hover:bg-elevated hover:border-strong"
            >
              <Wifi size={14} strokeWidth={1.5} className="text-[#3B82F6]" />
              <span>{t("connectDevices")}</span>
            </button>
            {user?.role === "admin" && (
              <button
                type="button"
                onClick={() => setMode("admin")}
                className="w-full flex items-center gap-2 px-2.5 py-2 text-xs rounded-md border border-subtle bg-elevated text-txtprimary hover:border-strong"
              >
                <Settings size={14} strokeWidth={1.5} />
                <span>{t("adminConsole")}</span>
              </button>
            )}

            <div className="flex items-center gap-1.5">
              <button
                type="button"
                onClick={toggleLang}
                className="flex-1 inline-flex items-center justify-center gap-1.5 py-1.5 text-[11px] rounded-md border border-subtle text-txtsecondary hover:text-txtprimary hover:bg-elevated"
              >
                <Languages size={13} strokeWidth={1.5} />
                <span>{lang === "en" ? "العربية" : "EN"}</span>
              </button>
              <button
                type="button"
                onClick={toggleTheme}
                className="flex-1 inline-flex items-center justify-center gap-1.5 py-1.5 text-[11px] rounded-md border border-subtle text-txtsecondary hover:text-txtprimary hover:bg-elevated"
              >
                {theme === "dark" ? <Sun size={13} strokeWidth={1.5} /> : <Moon size={13} strokeWidth={1.5} />}
                <span>{theme === "dark" ? t("lightMode") : t("darkMode")}</span>
              </button>
            </div>

            <div className="flex items-center justify-between pt-1.5 px-1 text-xs">
              <div className="min-w-0">
                <div className="text-txtprimary font-medium truncate">{user?.display_name}</div>
                <div className="text-[10px] font-mono text-txtmuted uppercase">{user?.role}</div>
              </div>
              <button
                type="button"
                onClick={logout}
                className="p-1.5 rounded-md text-txtmuted hover:text-[#EF4444] hover:bg-elevated"
                title={t("logout")}
              >
                <LogOut size={14} strokeWidth={1.5} />
              </button>
            </div>
          </div>
        </aside>
      )}

      {/* Main Column */}
      <div className="flex-1 flex flex-col min-w-0">
        {/* Minimal Header */}
        <header className="h-12 shrink-0 border-b border-subtle bg-canvas px-3 flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <button
              type="button"
              onClick={() => setSidebarOpen((v) => !v)}
              className="p-1.5 rounded-md text-txtsecondary hover:text-txtprimary hover:bg-elevated"
              aria-label="Toggle Sidebar"
            >
              <Menu size={16} strokeWidth={1.5} />
            </button>
            <span className="text-xs font-medium text-txtsecondary truncate">
              {conversations.find((c) => c.id === activeConvId)?.title || t("brandSub")}
            </span>
          </div>
          <div className="flex items-center gap-2 shrink-0">
            <select
              value={selectedModel}
              onChange={(e) => {
                if (e.target.value === "__OPEN_MODELS__") {
                  setMode("models");
                } else {
                  setSelectedModel(e.target.value);
                }
              }}
              className="max-w-[180px] px-2 py-1 rounded-md border border-subtle bg-surface text-[11px] font-mono text-txtprimary focus:outline-none focus:border-strong"
              title="Model"
            >
              <option value="">{t("modelAuto")}</option>
              {availableModels.map((m) => (
                <option key={m.value} value={m.value}>
                  {m.label}
                </option>
              ))}
              <option value="__OPEN_MODELS__">+ {t("openModelsCatalog")}</option>
            </select>

            <select
              value={selectedNodeId}
              onChange={(e) => setSelectedNodeId(e.target.value)}
              className="max-w-[165px] px-2 py-1 rounded-md border border-subtle bg-surface text-[11px] font-mono text-txtprimary focus:outline-none focus:border-strong"
              title="Device"
            >
              <option value="">{t("deviceAuto")}</option>
              {availableNodes.map((n) => (
                <option key={n.id} value={n.id}>
                  {n.display_name} ({n.backend.toUpperCase()})
                </option>
              ))}
            </select>

            <button
              type="button"
              onClick={() => setCmdOpen(true)}
              className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border border-subtle bg-surface text-[11px] font-mono text-txtmuted hover:text-txtprimary hover:border-strong"
            >
              <Command size={11} strokeWidth={1.5} />
              <span>Ctrl+K</span>
            </button>
          </div>
        </header>

        {/* 30px Live Telemetry Bar */}
        <TelemetryBar activeRoute={activeRoute} lastTtftMs={lastTtft} lastTps={lastTps} queuePos={queuePos} />

        {/* Centered 768px Chat Column */}
        <main className="flex-1 overflow-y-auto px-4 py-6">
          <div className="max-w-[768px] mx-auto space-y-6">
            {messages.length === 0 ? (
              <div className="pt-20 text-center space-y-3">
                <div className="inline-flex items-center justify-center p-3 rounded-lg bg-surface border border-subtle">
                  <SiyajLogo size={32} showWordmark={false} />
                </div>
                <h2 className="text-lg font-semibold tracking-[-0.02em] text-txtprimary">
                  {t("emptyWorkspaceTitle")}
                </h2>
                <p className="text-xs text-txtsecondary max-w-md mx-auto leading-relaxed">
                  {t("emptyWorkspaceDesc")}
                </p>
                {!hasLocalModel && (
                  <div className="pt-4 flex flex-wrap items-center justify-center gap-2">
                    <button
                      type="button"
                      onClick={() => setMode("models")}
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium rounded-md bg-ctabg text-ctatext"
                    >
                      <Download size={13} strokeWidth={1.5} />
                      <span>{t("quickStarterDownload")}</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setMode("models")}
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs rounded-md border border-subtle bg-surface text-txtprimary hover:border-strong"
                    >
                      <HardDrive size={13} strokeWidth={1.5} />
                      <span>{t("quickStarterImport")}</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setMode("connect")}
                      className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs rounded-md border border-subtle bg-surface text-txtprimary hover:border-strong"
                    >
                      <Wifi size={13} strokeWidth={1.5} />
                      <span>{t("quickStarterConnect")}</span>
                    </button>
                  </div>
                )}
              </div>
            ) : (
              messages.map((msg) => {
                const sig = msg.route_path ? routeSignalStyle(msg.route_path) : null;
                return (
                  <div
                    key={msg.id}
                    className={`flex flex-col ${msg.role === "user" ? "items-end" : "items-start"}`}
                  >
                    <div
                      className={`w-full rounded-lg border px-4 py-3 ${
                        msg.role === "user"
                          ? "max-w-[85%] bg-elevated border-subtle"
                          : "bg-surface border-subtle"
                      }`}
                    >
                      {msg.role === "assistant" && (
                        <div className="flex flex-wrap items-center justify-between gap-2 pb-2 mb-2 border-b border-subtle text-[11px] font-mono tabular-nums text-txtmuted">
                          <div className="flex items-center gap-2">
                            {sig && (
                              <span className={`inline-flex items-center gap-1.5 px-1.5 py-0.5 rounded border text-[10px] ${sig.badge}`}>
                                <span className={`w-1.5 h-1.5 rounded-full ${sig.dot}`} />
                                {t(sig.labelKey)}
                              </span>
                            )}
                            {msg.node_name && <span className="text-txtsecondary">{msg.node_name}</span>}
                            {msg.model_used && <span className="truncate max-w-[180px]">{msg.model_used}</span>}
                          </div>
                          {msg.tokens_per_sec && msg.tokens_per_sec > 0 ? (
                            <span>
                              {msg.tokens_per_sec.toFixed(1)} tok/s · {msg.ttft_ms}ms
                            </span>
                          ) : null}
                        </div>
                      )}

                      {msg.attachments && msg.attachments.length > 0 && (
                        <div className="flex flex-wrap gap-1.5 mb-2">
                          {msg.attachments.map((att) => (
                            <span
                              key={att.id}
                              className="inline-flex items-center gap-1.5 px-2 py-0.5 rounded border border-subtle bg-inputbg text-[11px] font-mono text-txtsecondary"
                            >
                              <FileText size={11} strokeWidth={1.5} />
                              <span>{att.filename}</span>
                              <span className="text-txtmuted">({att.tokens} tok)</span>
                            </span>
                          ))}
                        </div>
                      )}

                      {msg.role === "assistant" ? (
                        msg.content ? (
                          <MarkdownContent content={msg.content} />
                        ) : (
                          <span className="text-xs font-mono text-txtmuted">...</span>
                        )
                      ) : (
                        <p className="text-sm whitespace-pre-wrap leading-relaxed text-txtprimary">{msg.content}</p>
                      )}

                      {msg.role === "assistant" && (
                        <RedactionReceipt
                          summary={msg.redaction_summary || {}}
                          routePath={msg.route_path}
                          modelUsed={msg.model_used}
                          nodeName={msg.node_name}
                          providerName={msg.provider_name}
                          scalingApplied={msg.scaling_applied}
                          extractedChars={msg.extracted_chars}
                          extractedTokens={msg.extracted_tokens}
                          attachedFiles={msg.attached_files}
                          promptTokens={msg.prompt_tokens}
                        />
                      )}
                    </div>
                  </div>
                );
              })
            )}
            <div ref={bottomRef} />
          </div>
        </main>

        {/* Hairline Composer */}
        <footer className="shrink-0 border-t border-subtle bg-canvas px-4 py-3">
          <div className="max-w-[768px] mx-auto space-y-2">
            {attachments.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {attachments.map((att) => (
                  <span
                    key={att.id}
                    className="inline-flex items-center gap-1.5 px-2 py-1 rounded-md border border-subtle bg-surface text-xs font-mono"
                  >
                    <FileText size={12} strokeWidth={1.5} className="text-txtmuted" />
                    <span className="max-w-[180px] truncate">{att.filename}</span>
                    <span className="text-txtmuted text-[10px]">{formatBytes(att.size_bytes)}</span>
                    {att.is_sensitive && <span className="w-1.5 h-1.5 rounded-full bg-[#F59E0B]" title="Sensitive" />}
                    <button
                      type="button"
                      onClick={() => setAttachments((prev) => prev.filter((a) => a.id !== att.id))}
                      className="text-txtmuted hover:text-txtprimary"
                    >
                      <X size={12} strokeWidth={1.5} />
                    </button>
                  </span>
                ))}
              </div>
            )}

            <div className="rounded-lg border border-subtle bg-surface focus-within:border-strong transition-colors">
              <textarea
                rows={2}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    void handleSend();
                  }
                }}
                placeholder={t("composerPlaceholder")}
                className="w-full resize-none bg-transparent px-3.5 pt-3 pb-2 text-sm text-txtprimary placeholder:text-txtmuted focus:outline-none"
              />

              <div className="flex items-center justify-between gap-2 px-2.5 pb-2.5 pt-1 border-t border-subtle/60">
                <div className="flex items-center gap-2 flex-wrap">
                  <input
                    ref={fileInputRef}
                    type="file"
                    multiple
                    accept=".txt,.md,.csv,.pdf,.docx,.xlsx"
                    className="hidden"
                    onChange={(e) => void handleFileUpload(e.target.files)}
                  />
                  <button
                    type="button"
                    onClick={() => fileInputRef.current?.click()}
                    className="inline-flex items-center gap-1.5 px-2 py-1 rounded-md text-xs text-txtsecondary hover:text-txtprimary hover:bg-elevated border border-transparent hover:border-subtle"
                    title={t("attachFile")}
                  >
                    <Paperclip size={14} strokeWidth={1.5} />
                  </button>

                  <button
                    type="button"
                    onClick={() => setForceLocal((v) => !v)}
                    className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md text-xs border transition-colors ${
                      forceLocal
                        ? "border-[#10B981]/40 bg-[rgba(16,185,129,0.10)] text-[#10B981]"
                        : "border-subtle bg-inputbg text-txtsecondary hover:text-txtprimary"
                    }`}
                  >
                    <Shield size={13} strokeWidth={1.5} />
                    <span>{t("forceLocalShort")}</span>
                  </button>

                  {previewRoute && previewSig && (
                    <span
                      className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded border font-mono text-[10px] tabular-nums ${previewSig.badge}`}
                    >
                      <span className={`w-1.5 h-1.5 rounded-full ${previewSig.dot}`} />
                      <span>{t(previewSig.labelKey)}</span>
                      <span className="opacity-75">· {previewRoute.estimated_tokens} tok</span>
                    </span>
                  )}
                </div>

                {streaming ? (
                  <button
                    type="button"
                    onClick={() => abortRef.current?.abort()}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md text-xs font-medium border border-[#EF4444]/40 bg-[rgba(239,68,68,0.10)] text-[#EF4444]"
                  >
                    <Square size={12} strokeWidth={1.5} />
                    <span>{t("stop")}</span>
                  </button>
                ) : (
                  <button
                    type="button"
                    onClick={() => void handleSend()}
                    disabled={!input.trim()}
                    className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-md text-xs font-medium bg-ctabg text-ctatext hover:opacity-90 disabled:opacity-40"
                  >
                    <Send size={13} strokeWidth={1.5} />
                    <span>{t("send")}</span>
                  </button>
                )}
              </div>
            </div>
          </div>
        </footer>
      </div>
    </div>
  );
};
