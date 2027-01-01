import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  Check,
  ChevronDown,
  ChevronRight,
  Command,
  Copy,
  Cpu,
  Download,
  Eye,
  FileText,
  GitCompare,
  HardDrive,
  History,
  Languages,
  Layers,
  LogOut,
  Mail,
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
  Upload,
  Wifi,
  X,
} from "lucide-react";
import {
  apiRequest,
  AttachmentMeta,
  ChatMessage,
  Conversation,
  DomainMode,
  EmailDraftItem,
  RouteDecision,
  RoutingMode,
  streamChatMessage,
} from "../lib/api";
import { useApp } from "../store/appStore";
import { SiyajLogo } from "../components/ui/SiyajLogo";
import { TelemetryBar } from "../components/chat/TelemetryBar";
import { MarkdownContent } from "../components/chat/MarkdownContent";
import { EmailDraftCard } from "../components/chat/EmailDraftCard";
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
  verifiedTools?: string[];
  verifiedCalculations?: ChatMessage["verified_calculations"];
  ragSources?: string[];
  ocrConfidence?: number | null;
  outboundMaskedPreview?: string;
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
  verifiedTools,
  verifiedCalculations,
  ragSources,
  ocrConfidence,
  outboundMaskedPreview,
  promptTokens,
}) => {
  const { user, t, notify } = useApp();
  const [open, setOpen] = useState(false);
  const [payloadOpen, setPayloadOpen] = useState(false);
  const [copiedPayload, setCopiedPayload] = useState(false);
  const isAdmin = user?.role === "admin";
  const showDebugPayload = isAdmin && Boolean(outboundMaskedPreview);
  const entries = Object.entries(summary || {}).filter(([, v]) => v > 0);
  const hasDoc = Boolean((extractedChars && extractedChars > 0) || (attachedFiles && attachedFiles > 0));
  const hasTools = Boolean(verifiedTools && verifiedTools.length > 0);
  const hasRag = Boolean(ragSources && ragSources.length > 0);
  if (!routePath && entries.length === 0 && !hasDoc && !hasTools && !hasRag && !showDebugPayload) return null;

  const handleCopyPayload = (e: React.MouseEvent) => {
    e.stopPropagation();
    if (!outboundMaskedPreview) return;
    void navigator.clipboard.writeText(outboundMaskedPreview).then(() => {
      setCopiedPayload(true);
      notify(t("copied"), "success");
      window.setTimeout(() => setCopiedPayload(false), 1800);
    });
  };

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
        <span className="inline-flex items-center gap-1.5 flex-wrap">
          <Shield size={12} strokeWidth={1.5} className={routePath === "MASKED_CLOUD_PROXY" ? "text-[#F59E0B]" : "text-[#10B981]"} />
          <span>{t("redactionReceipt")}</span>
          {routePath && <span className={`px-1.5 py-0.2 rounded border text-[10px] ${sig.badge}`}>{routePath}</span>}
          {modelUsed && (
            <span className="px-1.5 py-0.2 rounded bg-elevated border border-subtle text-[10px] text-txtprimary max-w-[170px] truncate">
              {modelUsed}
            </span>
          )}
          {hasDoc && (
            <span className="px-1.5 py-0.2 rounded bg-elevated border border-subtle text-[10px] text-txtsecondary tabular-nums">
              DOC: {(extractedChars || 0).toLocaleString()}c · {extractedTokens || 0}t
            </span>
          )}
          {ocrConfidence !== null && ocrConfidence !== undefined && (
            <span
              className={`px-1.5 py-0.2 rounded border text-[10px] tabular-nums ${
                ocrConfidence >= 75
                  ? "text-[#10B981] border-[#10B981]/30 bg-[rgba(16,185,129,0.10)]"
                  : "text-[#F59E0B] border-[#F59E0B]/30 bg-[rgba(245,158,11,0.10)]"
              }`}
            >
              OCR {ocrConfidence.toFixed(0)}%
            </span>
          )}
          {hasTools && (
            <span className="px-1.5 py-0.2 rounded border border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981] text-[10px]">
              Verified Math: {verifiedTools!.join(", ")}
            </span>
          )}
          {verifiedCalculations && (
            <div className="rounded border border-[#10B981]/25 bg-[rgba(16,185,129,0.06)] p-2.5 space-y-1.5 font-mono text-[11px] text-txtprimary">
              <div className="text-[10px] text-[#10B981] font-medium">VERIFIED PYTHON CALCULATIONS (DECIMAL)</div>
              {verifiedCalculations.income_statement && (
                <div className="grid grid-cols-2 md:grid-cols-4 gap-x-3 gap-y-1">
                  <span>Rev: {Number(verifiedCalculations.income_statement.totals.revenue).toLocaleString()}</span>
                  <span>Cost: {Number(verifiedCalculations.income_statement.totals.total_costs).toLocaleString()}</span>
                  <span>Net: {Number(verifiedCalculations.income_statement.totals.net_profit).toLocaleString()}</span>
                  <span>Margin: {verifiedCalculations.income_statement.totals.net_margin_pct}%</span>
                  <span className="col-span-2 text-txtsecondary">Top Profit: {verifiedCalculations.income_statement.top_branch_by_profit}</span>
                  <span className="col-span-2 text-txtsecondary">Top Margin: {verifiedCalculations.income_statement.top_branch_by_margin}</span>
                </div>
              )}
              {verifiedCalculations.vat_invoices && (
                <div className="pt-1 border-t border-[#10B981]/20 flex flex-wrap gap-3 text-txtsecondary">
                  <span>VAT Invoices ({verifiedCalculations.vat_invoices.count}):</span>
                  <span>Sub: {Number(verifiedCalculations.vat_invoices.totals.net_amount).toLocaleString()}</span>
                  <span>VAT 15%: {Number(verifiedCalculations.vat_invoices.totals.vat_amount).toLocaleString()}</span>
                  <span>Gross: {Number(verifiedCalculations.vat_invoices.totals.gross_total).toLocaleString()}</span>
                </div>
              )}
              {verifiedCalculations.executive_payroll && (
                <div className="pt-1 border-t border-[#10B981]/20 flex flex-wrap gap-3 text-txtsecondary">
                  <span>Payroll ({verifiedCalculations.executive_payroll.count}):</span>
                  <span>Monthly: {Number(verifiedCalculations.executive_payroll.monthly_total).toLocaleString()}</span>
                  <span>Bonus: {Number(verifiedCalculations.executive_payroll.annual_bonus_total).toLocaleString()}</span>
                  <span>Annual Total: {Number(verifiedCalculations.executive_payroll.annual_grand_total).toLocaleString()}</span>
                </div>
              )}
            </div>
          )}
          {hasRag && (
            <span className="px-1.5 py-0.2 rounded border border-[#3B82F6]/30 bg-[rgba(59,130,246,0.10)] text-[#3B82F6] text-[10px]">
              RAG: {ragSources!.length}
            </span>
          )}
          {(entries.length > 0 || routePath === "MASKED_CLOUD_PROXY") && (
            <span className="text-[#10B981] bg-[rgba(16,185,129,0.10)] border border-[#10B981]/30 px-1.5 py-0.2 rounded text-[10px]">
              {t("zeroRawLeaks")}
            </span>
          )}
          {showDebugPayload && (
            <span className="text-txtsecondary bg-elevated border border-subtle px-1.5 py-0.2 rounded text-[10px]">
              {t("debugBadge")}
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
          {verifiedCalculations && (
            <div className="rounded border border-[#10B981]/25 bg-[rgba(16,185,129,0.06)] p-2.5 space-y-1.5 font-mono text-[11px] text-txtprimary">
              <div className="text-[10px] text-[#10B981] font-medium">VERIFIED PYTHON CALCULATIONS (DECIMAL)</div>
              {verifiedCalculations.income_statement && (
                <div className="grid grid-cols-2 md:grid-cols-4 gap-x-3 gap-y-1">
                  <span>Rev: {Number(verifiedCalculations.income_statement.totals.revenue).toLocaleString()}</span>
                  <span>Cost: {Number(verifiedCalculations.income_statement.totals.total_costs).toLocaleString()}</span>
                  <span>Net: {Number(verifiedCalculations.income_statement.totals.net_profit).toLocaleString()}</span>
                  <span>Margin: {verifiedCalculations.income_statement.totals.net_margin_pct}%</span>
                  <span className="col-span-2 text-txtsecondary">Top Profit: {verifiedCalculations.income_statement.top_branch_by_profit}</span>
                  <span className="col-span-2 text-txtsecondary">Top Margin: {verifiedCalculations.income_statement.top_branch_by_margin}</span>
                </div>
              )}
              {verifiedCalculations.vat_invoices && (
                <div className="pt-1 border-t border-[#10B981]/20 flex flex-wrap gap-3 text-txtsecondary">
                  <span>VAT Invoices ({verifiedCalculations.vat_invoices.count}):</span>
                  <span>Sub: {Number(verifiedCalculations.vat_invoices.totals.net_amount).toLocaleString()}</span>
                  <span>VAT 15%: {Number(verifiedCalculations.vat_invoices.totals.vat_amount).toLocaleString()}</span>
                  <span>Gross: {Number(verifiedCalculations.vat_invoices.totals.gross_total).toLocaleString()}</span>
                </div>
              )}
              {verifiedCalculations.executive_payroll && (
                <div className="pt-1 border-t border-[#10B981]/20 flex flex-wrap gap-3 text-txtsecondary">
                  <span>Payroll ({verifiedCalculations.executive_payroll.count}):</span>
                  <span>Monthly: {Number(verifiedCalculations.executive_payroll.monthly_total).toLocaleString()}</span>
                  <span>Bonus: {Number(verifiedCalculations.executive_payroll.annual_bonus_total).toLocaleString()}</span>
                  <span>Annual Total: {Number(verifiedCalculations.executive_payroll.annual_grand_total).toLocaleString()}</span>
                </div>
              )}
            </div>
          )}
          {hasRag && (
            <div className="flex flex-wrap gap-1.5">
              <span className="text-txtmuted">RAG_SOURCES:</span>
              {ragSources!.map((src) => (
                <span key={src} className="px-2 py-0.5 rounded bg-inputbg border border-subtle text-[#3B82F6]">
                  {src}
                </span>
              ))}
            </div>
          )}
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
          {showDebugPayload && outboundMaskedPreview && (
            <div className="pt-1">
              <div className="rounded border border-subtle bg-inputbg overflow-hidden">
                <div className="flex items-center justify-between gap-2 px-2.5 py-1.5 bg-elevated/60">
                  <button
                    type="button"
                    onClick={() => setPayloadOpen((v) => !v)}
                    className="inline-flex items-center gap-1.5 text-[11px] font-mono text-txtprimary hover:opacity-90"
                  >
                    <Eye size={12} strokeWidth={1.5} className="text-txtsecondary" />
                    <span>{t("viewExactPayload")}</span>
                    {payloadOpen ? (
                      <ChevronDown size={12} strokeWidth={1.5} className="text-txtmuted" />
                    ) : (
                      <ChevronRight size={12} strokeWidth={1.5} className="text-txtmuted" />
                    )}
                  </button>
                  <button
                    type="button"
                    onClick={handleCopyPayload}
                    className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-subtle bg-surface text-[10px] font-mono text-txtsecondary hover:text-txtprimary hover:border-strong"
                  >
                    {copiedPayload ? <Check size={11} strokeWidth={1.5} /> : <Copy size={11} strokeWidth={1.5} />}
                    <span>{copiedPayload ? t("copied") : t("copyPayload")}</span>
                  </button>
                </div>
                {payloadOpen && (
                  <pre
                    dir="auto"
                    className="max-h-80 overflow-auto whitespace-pre-wrap break-words p-3 bg-inputbg border-t border-subtle font-mono text-[11px] leading-relaxed text-txtsecondary"
                  >
                    {outboundMaskedPreview}
                  </pre>
                )}
              </div>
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
    telemetry,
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
    unreadEmailReplies,
    pendingChatPrompt,
    setPendingChatPrompt,
    setupStatus,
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
  const [routingMode, setRoutingMode] = useState<RoutingMode>(
    () => (localStorage.getItem("sijaj_routing_mode") as RoutingMode) || "auto"
  );
  const [domainMode, setDomainMode] = useState<DomainMode>(
    () => (localStorage.getItem("sijaj_domain_mode") as DomainMode) || "general"
  );
  const [attachments, setAttachments] = useState<AttachmentMeta[]>([]);
  const [uploadingFiles, setUploadingFiles] = useState(false);
  const [previewRoute, setPreviewRoute] = useState<RouteDecision | null>(null);
  const [streaming, setStreaming] = useState(false);
  const [streamingMsgId, setStreamingMsgId] = useState<string | null>(null);
  const [streamStatus, setStreamStatus] = useState<string>("");
  const [activeRoute, setActiveRoute] = useState<string | undefined>(undefined);
  const [lastTtft, setLastTtft] = useState<number>(0);
  const [lastTps, setLastTps] = useState<number>(0);
  const [queuePos, setQueuePos] = useState<number>(0);
  const [dragActive, setDragActive] = useState(false);
  const [debugOutbound, setDebugOutbound] = useState(false);

  useEffect(() => {
    if (user?.role !== "admin") {
      setDebugOutbound(false);
      return;
    }
    apiRequest<{ debug_outbound_payload?: boolean }>("/api/v1/admin/policies")
      .then((pol) => setDebugOutbound(Boolean(pol.debug_outbound_payload)))
      .catch(() => {});
  }, [user?.role]);

  useEffect(() => {
    if (pendingChatPrompt) {
      setInput(pendingChatPrompt);
      setPendingChatPrompt("");
    }
  }, [pendingChatPrompt, setPendingChatPrompt]);

  const toggleDebugOutbound = async () => {
    if (user?.role !== "admin") return;
    const next = !debugOutbound;
    setDebugOutbound(next);
    try {
      await apiRequest("/api/v1/admin/policies", {
        method: "PUT",
        body: JSON.stringify({ debug_outbound_payload: next }),
      });
    } catch (err) {
      setDebugOutbound(!next);
      notify(err instanceof Error ? err.message : "Failed to update debug toggle", "error");
    }
  };

  const abortRef = useRef<AbortController | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);
  const dragCounterRef = useRef(0);
  // Prevent useEffect([activeConvId]) from wiping optimistic messages or aborting stream
  // when a brand-new conversation is created inside handleSend() or under StrictMode.
  const skipNextFetchConvIdRef = useRef<string | null>(null);
  const activeStreamConvIdRef = useRef<string | null>(null);
  const fetchSeqRef = useRef(0);
  const sendingRef = useRef(false);

  const cloudDisabledReason = telemetry?.global_airgap
    ? t("cloudBlockedAirgap")
    : telemetry && !telemetry.cloud_ready
    ? t("cloudBlockedNoProvider")
    : "";

  useEffect(() => {
    localStorage.setItem("sijaj_routing_mode", routingMode);
  }, [routingMode]);

  useEffect(() => {
    localStorage.setItem("sijaj_domain_mode", domainMode);
  }, [domainMode]);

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
        if (m.is_cached) opts.push({ value: m.filename, label: m.display_name });
      }
      for (const om of localSt.ollama_models || []) {
        opts.push({ value: om.slug, label: `Ollama · ${om.name}` });
      }
      setAvailableModels(opts);
      setHasLocalModel(opts.length > 0);
      setAvailableNodes(nodeList || []);
      if (selectedNodeId && !(nodeList || []).some((n) => n.id === selectedNodeId)) {
        setSelectedNodeId("");
      }
    } catch {
      // silent background refresh
    }
  }, [selectedNodeId, setSelectedNodeId]);

  useEffect(() => {
    void loadConversations();
    void loadLocalChoices();
    const id = window.setInterval(() => void loadLocalChoices(), 8000);
    return () => window.clearInterval(id);
  }, [loadConversations, loadLocalChoices]);

  useEffect(() => {
    if (!activeConvId) {
      if (!sendingRef.current) setMessages([]);
      return;
    }
    // Skip re-fetching history while a brand-new or active conversation is streaming
    if (
      sendingRef.current ||
      activeStreamConvIdRef.current === activeConvId ||
      skipNextFetchConvIdRef.current === activeConvId
    ) {
      if (!sendingRef.current && skipNextFetchConvIdRef.current === activeConvId) {
        skipNextFetchConvIdRef.current = null;
      }
      return;
    }
    const seq = ++fetchSeqRef.current;
    let cancelled = false;
    apiRequest<ChatMessage[]>(`/api/v1/chat/conversations/${activeConvId}/messages`)
      .then((rows) => {
        if (!cancelled && seq === fetchSeqRef.current && !sendingRef.current) {
          setMessages(rows);
        }
      })
      .catch((err) => {
        if (!cancelled && seq === fetchSeqRef.current) {
          notify(err instanceof Error ? err.message : "Failed to load messages", "error");
        }
      });
    return () => {
      cancelled = true;
    };
  }, [activeConvId, notify]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, streaming]);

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
          routing_mode: routingMode,
          force_local: routingMode === "local",
          force_cloud: routingMode === "cloud",
          attachment_ids: attachments.map((a) => a.id),
        }),
      })
        .then(setPreviewRoute)
        .catch(() => {});
    }, 240);
    return () => window.clearTimeout(timer);
  }, [input, routingMode, attachments]);

  const selectConversation = (id: string) => {
    if (streaming || sendingRef.current) {
      abortRef.current?.abort();
    }
    sendingRef.current = false;
    activeStreamConvIdRef.current = null;
    skipNextFetchConvIdRef.current = null;
    setStreaming(false);
    setStreamingMsgId(null);
    setStreamStatus("");
    setActiveConvId(id);
  };

  const handleNewChat = () => {
    if (streaming || sendingRef.current) abortRef.current?.abort();
    sendingRef.current = false;
    activeStreamConvIdRef.current = null;
    skipNextFetchConvIdRef.current = null;
    setStreaming(false);
    setStreamingMsgId(null);
    setStreamStatus("");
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

  const handleFileUpload = async (files: FileList | File[] | null) => {
    if (!files) return;
    const list = Array.from(files);
    if (list.length === 0) return;
    setUploadingFiles(true);
    try {
      for (const file of list) {
        const isImg = file.type.startsWith("image/") || /\.(png|jpe?g|webp|bmp|tiff?)$/i.test(file.name);
        const previewUrl = isImg ? URL.createObjectURL(file) : undefined;
        const form = new FormData();
        form.append("file", file);
        try {
          const res = await apiRequest<{
            attachment_id: string;
            filename: string;
            size_bytes: number;
            extracted_chars: number;
            estimated_tokens: number;
            is_sensitive: boolean;
            pii_counts: Record<string, number>;
            ocr_confidence?: number | null;
            ocr_engine?: string;
            ocr_warnings?: string[];
          }>("/api/v1/chat/upload", { method: "POST", body: form });
          setAttachments((prev) => [
            ...prev,
            {
              id: res.attachment_id,
              filename: res.filename,
              size_bytes: res.size_bytes,
              chars: res.extracted_chars,
              tokens: res.estimated_tokens,
              is_sensitive: res.is_sensitive,
              pii_counts: res.pii_counts,
              ocr_confidence: res.ocr_confidence,
              ocr_engine: res.ocr_engine,
              preview_url: previewUrl,
            },
          ]);
          const ocrNote = res.ocr_confidence != null ? ` · OCR ${res.ocr_confidence.toFixed(0)}%` : "";
          notify(`${res.filename} (${res.estimated_tokens} tok${ocrNote})`, "success");
          if (res.ocr_warnings && res.ocr_warnings.length > 0) {
            notify(res.ocr_warnings[0], "warn");
          }
        } catch (err) {
          if (previewUrl) URL.revokeObjectURL(previewUrl);
          notify(err instanceof Error ? err.message : "Upload failed", "error");
        }
      }
    } finally {
      setUploadingFiles(false);
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  };

  // Full-workspace drag-and-drop handlers with depth counter (zero flicker)
  const onDragEnter = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    dragCounterRef.current += 1;
    if (e.dataTransfer?.types?.includes("Files")) {
      setDragActive(true);
    }
  };

  const onDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
  };

  const onDragLeave = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    dragCounterRef.current = Math.max(0, dragCounterRef.current - 1);
    if (dragCounterRef.current === 0) {
      setDragActive(false);
    }
  };

  const onDrop = (e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    dragCounterRef.current = 0;
    setDragActive(false);
    if (e.dataTransfer?.files?.length) {
      void handleFileUpload(e.dataTransfer.files);
    }
  };

  const handleSend = async () => {
    const prompt = input.trim();
    if (!prompt || sendingRef.current) return;
    if (uploadingFiles) {
      notify(t("waitUploadFinish"), "warn");
      return;
    }

    if (routingMode === "cloud" && cloudDisabledReason) {
      notify(cloudDisabledReason, "warn");
      return;
    }

    sendingRef.current = true;
    setStreaming(true);
    setStreamStatus(t("analyzing"));
    setQueuePos(0);

    const usedAttachments = [...attachments];
    const tempUserId = `tmp-u-${Date.now()}`;
    const tempAsstId = `tmp-a-${Date.now()}`;
    setStreamingMsgId(tempAsstId);

    let convId = activeConvId;
    if (!convId) {
      try {
        const created = await apiRequest<Conversation>("/api/v1/chat/conversations", {
          method: "POST",
          body: JSON.stringify({ title: prompt.slice(0, 60) }),
        });
        convId = created.id;
        // Guard against StrictMode/effect history refetch wiping the first optimistic messages
        activeStreamConvIdRef.current = convId;
        skipNextFetchConvIdRef.current = convId;
        setActiveConvId(convId);
        setConversations((prev) => [created, ...prev]);
      } catch (err) {
        sendingRef.current = false;
        activeStreamConvIdRef.current = null;
        skipNextFetchConvIdRef.current = null;
        setStreaming(false);
        setStreamingMsgId(null);
        setStreamStatus("");
        notify(err instanceof Error ? err.message : "Failed to create conversation", "error");
        return;
      }
    } else {
      activeStreamConvIdRef.current = convId;
    }

    setInput("");
    setAttachments([]);
    setPreviewRoute(null);

    setMessages((prev) => [
      ...prev,
      {
        id: tempUserId,
        conversation_id: convId,
        role: "user",
        content: prompt,
        attachments: usedAttachments,
        created_at: new Date().toISOString(),
      },
      {
        id: tempAsstId,
        conversation_id: convId,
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
          routing_mode: routingMode,
          force_local: routingMode === "local",
          force_cloud: routingMode === "cloud",
          domain_mode: domainMode,
          attachment_ids: usedAttachments.map((a) => a.id),
          model_slug: selectedModel || null,
          preferred_node_id: selectedNodeId || null,
          debug_outbound_payload: user?.role === "admin" ? debugOutbound : false,
        },
        {
          onMeta: (meta) => {
            const rp = meta.route_path ? String(meta.route_path) : "";
            if (rp) setActiveRoute(rp);
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAsstId
                  ? {
                      ...m,
                      route_path: rp || m.route_path,
                      provider_name:
                        meta.provider_name !== undefined ? String(meta.provider_name || "") : m.provider_name,
                      model_used: meta.model_used !== undefined ? String(meta.model_used || "") : m.model_used,
                      scaling_applied:
                        meta.scaling_applied !== undefined ? Boolean(meta.scaling_applied) : m.scaling_applied,
                      redaction_summary: (meta.pii_counts as Record<string, number>) || m.redaction_summary,
                      extracted_chars:
                        meta.extracted_chars !== undefined ? Number(meta.extracted_chars || 0) : m.extracted_chars,
                      extracted_tokens:
                        meta.extracted_tokens !== undefined ? Number(meta.extracted_tokens || 0) : m.extracted_tokens,
                      attached_files:
                        meta.attached_files !== undefined ? Number(meta.attached_files || 0) : m.attached_files,
                      verified_tools: (meta.verified_tools as string[]) || m.verified_tools || [],
                      verified_calculations:
                        (meta.verified_calculations as ChatMessage["verified_calculations"]) ?? m.verified_calculations,
                      rag_sources: (meta.rag_sources as string[]) || m.rag_sources || [],
                      ocr_confidence:
                        meta.ocr_confidence != null ? Number(meta.ocr_confidence) : m.ocr_confidence,
                      prompt_tokens:
                        meta.estimated_tokens !== undefined ? Number(meta.estimated_tokens || 0) : m.prompt_tokens,
                    }
                  : m
              )
            );
          },
          onRedactionReceipt: (rcpt) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAsstId
                  ? {
                      ...m,
                      route_path: rcpt.route_path ? String(rcpt.route_path) : m.route_path,
                      provider_name:
                        rcpt.provider_name !== undefined ? String(rcpt.provider_name || "") : m.provider_name,
                      model_used: rcpt.model_used !== undefined ? String(rcpt.model_used || "") : m.model_used,
                      scaling_applied:
                        rcpt.scaling_applied !== undefined ? Boolean(rcpt.scaling_applied) : m.scaling_applied,
                      redaction_summary: (rcpt.pii_counts as Record<string, number>) || m.redaction_summary,
                      outbound_masked_preview:
                        typeof rcpt.outbound_masked_preview === "string"
                          ? rcpt.outbound_masked_preview
                          : m.outbound_masked_preview,
                    }
                  : m
              )
            );
          },
          onStatus: (st) => {
            if (st.message) setStreamStatus(st.message);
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
          onEmailDraftCreated: (ev) => {
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAsstId
                  ? { ...m, email_drafts: [...(m.email_drafts || []), ev.draft] }
                  : m
              )
            );
          },
          onDone: (done) => {
            const ttft = Number(done.ttft_ms || 0);
            const tps = Number(done.tokens_per_sec || 0);
            const doneId = String(done.message_id || tempAsstId);
            const cleanContent = typeof done.clean_content === "string" ? done.clean_content : null;
            const doneDrafts = Array.isArray(done.email_drafts)
              ? (done.email_drafts as EmailDraftItem[])
              : undefined;
            setLastTtft(ttft);
            setLastTps(tps);
            setQueuePos(0);
            setActiveRoute(String(done.route_path || ""));
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAsstId
                  ? {
                      ...m,
                      id: doneId,
                      content: cleanContent !== null ? cleanContent : m.content,
                      email_drafts: doneDrafts && doneDrafts.length > 0 ? doneDrafts : m.email_drafts,
                      route_path: String(done.route_path || m.route_path || ""),
                      node_name: String(done.node_name || m.node_name || ""),
                      provider_name: String(done.provider_name || m.provider_name || ""),
                      model_used: String(done.model_used || m.model_used || ""),
                      redaction_summary: (done.redaction_summary as Record<string, number>) || m.redaction_summary,
                      scaling_applied: Boolean(done.scaling_applied),
                      extracted_chars: Number(done.extracted_chars ?? m.extracted_chars ?? 0),
                      extracted_tokens: Number(done.extracted_tokens ?? m.extracted_tokens ?? 0),
                      attached_files: Number(done.attached_files ?? m.attached_files ?? 0),
                      verified_tools: (done.verified_tools as string[]) || m.verified_tools || [],
                      verified_calculations:
                        (done.verified_calculations as ChatMessage["verified_calculations"]) ?? m.verified_calculations,
                      rag_sources: (done.rag_sources as string[]) || m.rag_sources || [],
                      ocr_confidence: done.ocr_confidence != null ? Number(done.ocr_confidence) : m.ocr_confidence,
                      prompt_tokens: Number(done.prompt_tokens ?? m.prompt_tokens ?? 0),
                      ttft_ms: ttft,
                      tokens_per_sec: tps,
                    }
                  : m
              )
            );
            void loadConversations();
          },
          onError: (msg) => {
            notify(msg, "error");
            setMessages((prev) =>
              prev.map((m) =>
                m.id === tempAsstId
                  ? { ...m, error_message: msg, content: m.content || msg }
                  : m
              )
            );
          },
        },
        controller.signal
      );
    } catch (err) {
      if ((err as Error).name === "AbortError") {
        setMessages((prev) =>
          prev.map((m) =>
            m.id === tempAsstId && !m.content
              ? { ...m, error_message: t("stoppedByUser") }
              : m
          )
        );
      } else {
        const msg = err instanceof Error ? err.message : "Streaming error";
        notify(msg, "error");
        setMessages((prev) =>
          prev.map((m) =>
            m.id === tempAsstId
              ? { ...m, error_message: msg, content: m.content || msg }
              : m
          )
        );
      }
    } finally {
      sendingRef.current = false;
      activeStreamConvIdRef.current = null;
      skipNextFetchConvIdRef.current = null;
      setStreaming(false);
      setStreamingMsgId(null);
      setStreamStatus("");
      abortRef.current = null;
    }
  };

  const filteredConvs = conversations.filter((c) =>
    c.title.toLowerCase().includes(searchQuery.trim().toLowerCase())
  );

  const previewSig = previewRoute ? routeSignalStyle(previewRoute.route_path) : null;

  return (
    <div
      className="relative h-screen flex bg-canvas text-txtprimary overflow-hidden"
      onDragEnter={onDragEnter}
      onDragOver={onDragOver}
      onDragLeave={onDragLeave}
      onDrop={onDrop}
    >
      {/* Full-Workspace Obsidian Drag-and-Drop Overlay */}
      {dragActive && (
        <div className="fixed inset-0 z-50 bg-[#09090B]/90 flex items-center justify-center p-8 pointer-events-none">
          <div className="w-full max-w-lg rounded-lg border-2 border-dashed border-[#10B981] bg-surface p-10 text-center space-y-3">
            <div className="inline-flex items-center justify-center w-12 h-12 rounded-md border border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981]">
              <Upload size={22} strokeWidth={1.5} />
            </div>
            <div className="text-base font-medium text-txtprimary">{t("dropOverlayTitle")}</div>
            <div className="text-xs font-mono text-txtsecondary">{t("dropOverlaySub")}</div>
          </div>
        </div>
      )}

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
                onClick={() => selectConversation(conv.id)}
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
            <div className="px-1 pt-0.5 text-[10px] font-mono uppercase tracking-wider text-txtmuted">
              {t("navSuiteLabel")}
            </div>
            <button
              type="button"
              onClick={() => setMode("war_room")}
              className="w-full flex items-center gap-2 px-2.5 py-1.5 text-xs rounded-md border border-subtle bg-inputbg text-txtprimary hover:bg-elevated hover:border-strong"
            >
              <Layers size={13} strokeWidth={1.5} className="text-[#10B981]" />
              <span>{t("navWarRoom")}</span>
            </button>
            <button
              type="button"
              onClick={() => setMode("radar")}
              className="w-full flex items-center gap-2 px-2.5 py-1.5 text-xs rounded-md border border-subtle bg-inputbg text-txtprimary hover:bg-elevated hover:border-strong"
            >
              <GitCompare size={13} strokeWidth={1.5} className="text-[#F59E0B]" />
              <span>{t("navRadar")}</span>
            </button>
            <button
              type="button"
              onClick={() => setMode("audit_replay")}
              className="w-full flex items-center gap-2 px-2.5 py-1.5 text-xs rounded-md border border-subtle bg-inputbg text-txtprimary hover:bg-elevated hover:border-strong"
            >
              <History size={13} strokeWidth={1.5} className="text-txtsecondary" />
              <span>{t("navAuditReplay")}</span>
            </button>
            <div className="border-t border-subtle/60 my-1" />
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
            <button
              type="button"
              onClick={() => setMode("email")}
              className="w-full flex items-center justify-between gap-2 px-2.5 py-2 text-xs rounded-md border border-subtle bg-inputbg text-txtprimary hover:bg-elevated hover:border-strong"
            >
              <span className="inline-flex items-center gap-2">
                <Mail size={14} strokeWidth={1.5} className="text-[#F59E0B]" />
                <span>{t("myEmail")}</span>
              </span>
              {unreadEmailReplies > 0 && (
                <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full bg-[rgba(16,185,129,0.18)] text-[#10B981] text-[10px] font-mono">
                  <span className="w-1.5 h-1.5 rounded-full bg-[#10B981]" />
                  {unreadEmailReplies}
                </span>
              )}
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
                <div className="text-[10px] font-mono tabular-nums text-txtmuted uppercase">
                  {user?.role} · v{setupStatus?.version || "2.0.0"}
                </div>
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
        <header className="h-12 shrink-0 border-b border-subtle bg-canvas px-3 flex items-center justify-between gap-2">
          <div className="flex items-center gap-2.5 min-w-0">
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
                if (e.target.value === "__OPEN_MODELS__") setMode("models");
                else setSelectedModel(e.target.value);
              }}
              className="max-w-[175px] px-2 py-1 rounded-md border border-subtle bg-surface text-[11px] font-mono text-txtprimary focus:outline-none focus:border-strong"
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
              className="max-w-[155px] px-2 py-1 rounded-md border border-subtle bg-surface text-[11px] font-mono text-txtprimary focus:outline-none focus:border-strong"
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

        <TelemetryBar activeRoute={activeRoute} lastTtftMs={lastTtft} lastTps={lastTps} queuePos={queuePos} />

        {/* Centered 768px Chat Column */}
        <main className="flex-1 overflow-y-auto px-4 py-6">
          <div className="max-w-[768px] mx-auto space-y-6">
            {messages.length === 0 ? (
              <div className="pt-16 text-center space-y-3">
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
                  <div key={msg.id} className={`flex flex-col ${msg.role === "user" ? "items-end" : "items-start"}`}>
                    <div
                      className={`w-full rounded-lg border px-4 py-3 ${
                        msg.role === "user" ? "max-w-[85%] bg-elevated border-subtle" : "bg-surface border-subtle"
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
                              {att.preview_url ? (
                                <img src={att.preview_url} alt={att.filename} className="w-4 h-4 rounded-sm object-cover" />
                              ) : (
                                <FileText size={11} strokeWidth={1.5} />
                              )}
                              <span>{att.filename}</span>
                              <span className="text-txtmuted">({att.tokens} tok)</span>
                            </span>
                          ))}
                        </div>
                      )}

                      {msg.role === "assistant" ? (
                        msg.content ? (
                          <MarkdownContent content={msg.content} />
                        ) : streaming && msg.id === streamingMsgId ? (
                          <span className="text-xs font-mono text-txtmuted animate-pulse">
                            {streamStatus || t("analyzing")}
                          </span>
                        ) : (
                          <span className="text-xs font-mono text-[#EF4444]">
                            {msg.error_message || t("emptyResponseError")}
                          </span>
                        )
                      ) : (
                        <p className="text-sm whitespace-pre-wrap leading-relaxed text-txtprimary">{msg.content}</p>
                      )}

                      {msg.role === "assistant" && msg.email_drafts && msg.email_drafts.length > 0 && (
                        <div className="space-y-2">
                          {msg.email_drafts.map((dr) => (
                            <EmailDraftCard
                              key={dr.id}
                              draft={dr}
                              onUpdated={(updated) => {
                                setMessages((prev) =>
                                  prev.map((m) =>
                                    m.id === msg.id
                                      ? {
                                          ...m,
                                          email_drafts: (m.email_drafts || []).map((x) =>
                                            x.id === updated.id ? updated : x
                                          ),
                                        }
                                      : m
                                  )
                                );
                              }}
                            />
                          ))}
                        </div>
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
                          verifiedTools={msg.verified_tools}
                          verifiedCalculations={msg.verified_calculations}
                          ragSources={msg.rag_sources}
                          ocrConfidence={msg.ocr_confidence}
                          outboundMaskedPreview={msg.outbound_masked_preview}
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
                    {att.preview_url ? (
                      <img src={att.preview_url} alt={att.filename} className="w-5 h-5 rounded-sm object-cover" />
                    ) : (
                      <FileText size={12} strokeWidth={1.5} className="text-txtmuted" />
                    )}
                    <span className="max-w-[160px] truncate">{att.filename}</span>
                    <span className="text-txtmuted text-[10px]">{formatBytes(att.size_bytes)}</span>
                    {att.ocr_confidence != null && (
                      <span className={`text-[10px] ${att.ocr_confidence >= 75 ? "text-[#10B981]" : "text-[#F59E0B]"}`}>
                        OCR {att.ocr_confidence.toFixed(0)}%
                      </span>
                    )}
                    {att.is_sensitive && <span className="w-1.5 h-1.5 rounded-full bg-[#F59E0B]" title="Sensitive" />}
                    <button
                      type="button"
                      onClick={() => {
                        if (att.preview_url) URL.revokeObjectURL(att.preview_url);
                        setAttachments((prev) => prev.filter((a) => a.id !== att.id));
                      }}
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

              <div className="flex items-center justify-between gap-2 px-2.5 pb-2.5 pt-1 border-t border-subtle/60 flex-wrap">
                <div className="flex items-center gap-2 flex-wrap">
                  <input
                    ref={fileInputRef}
                    type="file"
                    multiple
                    accept=".txt,.md,.csv,.pdf,.docx,.xlsx,.png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff"
                    className="hidden"
                    onChange={(e) => void handleFileUpload(e.target.files)}
                  />
                  <button
                    type="button"
                    disabled={uploadingFiles}
                    onClick={() => fileInputRef.current?.click()}
                    className="inline-flex items-center gap-1 px-2 py-1 rounded-md text-xs text-txtsecondary hover:text-txtprimary hover:bg-elevated border border-transparent hover:border-subtle disabled:opacity-40"
                    title={t("attachFile")}
                  >
                    <Paperclip size={14} strokeWidth={1.5} />
                  </button>

                  {/* Explicit 3-way Auto | Local | Cloud Routing Mode Selector */}
                  <div className="inline-flex rounded-md border border-subtle bg-inputbg p-0.5 text-[11px] font-mono">
                    {(["auto", "local", "cloud"] as RoutingMode[]).map((rm) => {
                      const isCloudDisabled = rm === "cloud" && Boolean(cloudDisabledReason);
                      const active = routingMode === rm;
                      const label = rm === "auto" ? t("modeAuto") : rm === "local" ? t("modeLocal") : t("modeCloud");
                      return (
                        <button
                          key={rm}
                          type="button"
                          disabled={isCloudDisabled}
                          title={isCloudDisabled ? cloudDisabledReason : undefined}
                          onClick={() => setRoutingMode(rm)}
                          className={`px-2 py-0.5 rounded transition-colors disabled:opacity-35 disabled:cursor-not-allowed ${
                            active
                              ? rm === "local"
                                ? "bg-[rgba(16,185,129,0.16)] text-[#10B981]"
                                : rm === "cloud"
                                ? "bg-[rgba(245,158,11,0.16)] text-[#F59E0B]"
                                : "bg-elevated text-txtprimary"
                              : "text-txtsecondary hover:text-txtprimary"
                          }`}
                        >
                          {label}
                        </button>
                      );
                    })}
                  </div>

                  {/* Domain Mode Selector */}
                  <select
                    value={domainMode}
                    onChange={(e) => setDomainMode(e.target.value as DomainMode)}
                    className="px-2 py-1 rounded-md border border-subtle bg-inputbg text-[11px] text-txtsecondary focus:outline-none focus:border-strong"
                    title="Domain Specialist"
                  >
                    <option value="general">{t("domainGeneral")}</option>
                    <option value="finance">{t("domainFinance")}</option>
                    <option value="logistics">{t("domainLogistics")}</option>
                    <option value="contracts">{t("domainContracts")}</option>
                  </select>

                  {/* Admin-Only Debug Outbound Payload Toggle (OFF by default, never visible to employees) */}
                  {user?.role === "admin" && (
                    <button
                      type="button"
                      onClick={() => void toggleDebugOutbound()}
                      title={t("debugOutboundDesc")}
                      className={`inline-flex items-center gap-1 px-2 py-1 rounded-md border font-mono text-[10px] transition-colors ${
                        debugOutbound
                          ? "border-strong bg-elevated text-txtprimary"
                          : "border-subtle bg-inputbg text-txtmuted hover:text-txtprimary hover:border-strong"
                      }`}
                    >
                      <Eye size={11} strokeWidth={1.5} />
                      <span>{t("debugOutboundToggle")}</span>
                    </button>
                  )}

                  {previewRoute && previewSig && (
                    <span
                      className={`inline-flex items-center gap-1.5 px-2 py-0.5 rounded border font-mono text-[10px] tabular-nums ${previewSig.badge}`}
                    >
                      <span className={`w-1.5 h-1.5 rounded-full ${previewSig.dot}`} />
                      <span>{t(previewSig.labelKey)}</span>
                      <span className="opacity-75">· {previewRoute.estimated_tokens}t</span>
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
                    disabled={!input.trim() || uploadingFiles}
                    className="inline-flex items-center gap-1.5 px-3.5 py-1.5 rounded-md text-xs font-medium bg-ctabg text-ctatext hover:opacity-90 disabled:opacity-40"
                  >
                    <Send size={13} strokeWidth={1.5} />
                    <span>{t("send")}</span>
                  </button>
                )}
              </div>
            </div>
            {routingMode === "cloud" && cloudDisabledReason && (
              <div className="text-[11px] font-mono text-[#F59E0B]">{cloudDisabledReason}</div>
            )}
          </div>
        </footer>
      </div>
    </div>
  );
};
