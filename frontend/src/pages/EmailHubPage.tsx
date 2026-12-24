import React, { useCallback, useEffect, useState } from "react";
import {
  ArrowLeft,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Inbox,
  Mail,
  RefreshCw,
  Send,
  Shield,
  Sparkles,
  Trash2,
  XCircle,
} from "lucide-react";
import {
  apiRequest,
  EmailConfigItem,
  InboxEmailMessage,
  TrackedEmailThread,
} from "../lib/api";
import { useApp } from "../store/appStore";
import { SiyajLogo } from "../components/ui/SiyajLogo";

type PresetKey = "gmail" | "outlook" | "custom";

const PRESET_DEFAULTS: Record<
  PresetKey,
  {
    smtp_host: string;
    smtp_port: number;
    smtp_security: "starttls" | "ssl";
    imap_host: string;
    imap_port: number;
    imap_security: "ssl" | "starttls";
  }
> = {
  gmail: {
    smtp_host: "smtp.gmail.com",
    smtp_port: 587,
    smtp_security: "starttls",
    imap_host: "imap.gmail.com",
    imap_port: 993,
    imap_security: "ssl",
  },
  outlook: {
    smtp_host: "smtp.office365.com",
    smtp_port: 587,
    smtp_security: "starttls",
    imap_host: "outlook.office365.com",
    imap_port: 993,
    imap_security: "ssl",
  },
  custom: {
    smtp_host: "",
    smtp_port: 587,
    smtp_security: "starttls",
    imap_host: "",
    imap_port: 993,
    imap_security: "ssl",
  },
};

export const EmailHubPage: React.FC = () => {
  const { setMode, setPendingChatPrompt, refreshEmailSummary, notify, t } = useApp();

  const [preset, setPreset] = useState<PresetKey>("gmail");
  const [emailAddress, setEmailAddress] = useState("");
  const [displayName, setDisplayName] = useState("");
  const [password, setPassword] = useState("");
  const [smtpHost, setSmtpHost] = useState("smtp.gmail.com");
  const [smtpPort, setSmtpPort] = useState(587);
  const [smtpSec, setSmtpSec] = useState<"starttls" | "ssl">("starttls");
  const [imapHost, setImapHost] = useState("imap.gmail.com");
  const [imapPort, setImapPort] = useState(993);
  const [imapSec, setImapSec] = useState<"ssl" | "starttls">("ssl");
  const [showAdvanced, setShowAdvanced] = useState(false);

  const [configured, setConfigured] = useState(false);
  const [hasSavedPassword, setHasSavedPassword] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState<{
    smtp_ok: boolean;
    smtp_ms: number;
    smtp_error: string;
    imap_ok: boolean;
    imap_ms: number;
    imap_error: string;
    inbox_message_count: number;
  } | null>(null);

  const [activeTab, setActiveTab] = useState<"tracked" | "inbox">("tracked");
  const [tracked, setTracked] = useState<TrackedEmailThread[]>([]);
  const [inbox, setInbox] = useState<InboxEmailMessage[]>([]);
  const [syncing, setSyncing] = useState(false);
  const [loadingInbox, setLoadingInbox] = useState(false);
  const [expandedThreadId, setExpandedThreadId] = useState<string | null>(null);

  const loadConfig = useCallback(async () => {
    try {
      const res = await apiRequest<{ configured: boolean; config: EmailConfigItem | null }>(
        "/api/v1/user/email/config"
      );
      setConfigured(Boolean(res.configured));
      if (res.config) {
        setPreset(res.config.provider_preset);
        setEmailAddress(res.config.email_address);
        setDisplayName(res.config.display_name || "");
        setSmtpHost(res.config.smtp_host);
        setSmtpPort(res.config.smtp_port);
        setSmtpSec(res.config.smtp_security);
        setImapHost(res.config.imap_host);
        setImapPort(res.config.imap_port);
        setImapSec(res.config.imap_security);
        setHasSavedPassword(res.config.has_password);
        if (res.config.provider_preset === "custom") {
          setShowAdvanced(true);
        }
      }
    } catch {
      // ignore
    }
  }, []);

  const loadTracked = useCallback(async () => {
    try {
      const res = await apiRequest<{ threads: TrackedEmailThread[]; unread_replies: number }>(
        "/api/v1/user/email/tracked"
      );
      setTracked(res.threads || []);
    } catch {
      // ignore
    }
  }, []);

  const loadInbox = useCallback(async () => {
    setLoadingInbox(true);
    try {
      const res = await apiRequest<{ messages: InboxEmailMessage[] }>("/api/v1/user/email/inbox?limit=15");
      setInbox(res.messages || []);
    } catch (err) {
      notify(err instanceof Error ? err.message : "IMAP fetch failed", "error");
    } finally {
      setLoadingInbox(false);
    }
  }, [notify]);

  useEffect(() => {
    void loadConfig();
    void loadTracked();
  }, [loadConfig, loadTracked]);

  const applyPreset = (key: PresetKey) => {
    setPreset(key);
    if (key !== "custom") {
      const d = PRESET_DEFAULTS[key];
      setSmtpHost(d.smtp_host);
      setSmtpPort(d.smtp_port);
      setSmtpSec(d.smtp_security);
      setImapHost(d.imap_host);
      setImapPort(d.imap_port);
      setImapSec(d.imap_security);
    } else {
      setShowAdvanced(true);
    }
  };

  const handleSave = async () => {
    if (!emailAddress.trim()) {
      notify("Email address is required", "warn");
      return;
    }
    setSaving(true);
    try {
      await apiRequest("/api/v1/user/email/config", {
        method: "PUT",
        body: JSON.stringify({
          provider_preset: preset,
          email_address: emailAddress.trim(),
          display_name: displayName.trim(),
          password,
          smtp_host: smtpHost.trim(),
          smtp_port: Number(smtpPort),
          smtp_security: smtpSec,
          imap_host: imapHost.trim(),
          imap_port: Number(imapPort),
          imap_security: imapSec,
          is_active: true,
        }),
      });
      setPassword("");
      setConfigured(true);
      setHasSavedPassword(true);
      await refreshEmailSummary();
      notify("Email connection saved securely (Fernet encrypted).", "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Save failed", "error");
    } finally {
      setSaving(false);
    }
  };

  const handleTest = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const bodyPayload =
        emailAddress.trim() && (password || !configured)
          ? {
              provider_preset: preset,
              email_address: emailAddress.trim(),
              password,
              smtp_host: smtpHost.trim(),
              smtp_port: Number(smtpPort),
              smtp_security: smtpSec,
              imap_host: imapHost.trim(),
              imap_port: Number(imapPort),
              imap_security: imapSec,
            }
          : undefined;
      const res = await apiRequest<{
        smtp_ok: boolean;
        smtp_ms: number;
        smtp_error: string;
        imap_ok: boolean;
        imap_ms: number;
        imap_error: string;
        inbox_message_count: number;
      }>("/api/v1/user/email/test", {
        method: "POST",
        body: bodyPayload ? JSON.stringify(bodyPayload) : undefined,
      });
      setTestResult(res);
      if (res.smtp_ok && res.imap_ok) {
        notify(`SMTP & IMAP OK (${res.inbox_message_count} messages)`, "success");
      } else {
        notify(res.smtp_error || res.imap_error || "Connection test failed", "warn");
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : "Connection test failed", "error");
    } finally {
      setTesting(false);
    }
  };

  const handleDisconnect = async () => {
    try {
      await apiRequest("/api/v1/user/email/config", { method: "DELETE" });
      setConfigured(false);
      setHasSavedPassword(false);
      setEmailAddress("");
      setDisplayName("");
      setPassword("");
      setTestResult(null);
      setInbox([]);
      await refreshEmailSummary();
      notify("Email account disconnected.", "default");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Disconnect failed", "error");
    }
  };

  const handleSyncReplies = async () => {
    setSyncing(true);
    try {
      const res = await apiRequest<{
        scanned_messages: number;
        matched_threads: number;
        threads: TrackedEmailThread[];
      }>("/api/v1/user/email/tracked/sync", { method: "POST" });
      setTracked(res.threads || []);
      await refreshEmailSummary();
      notify(`Scanned ${res.scanned_messages} messages · ${res.matched_threads} thread(s) with replies`, "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Sync failed", "error");
    } finally {
      setSyncing(false);
    }
  };

  const openChatWithPrompt = (prompt: string) => {
    setPendingChatPrompt(prompt);
    setMode("chat");
  };

  return (
    <div className="min-h-screen bg-canvas text-txtprimary flex flex-col">
      {/* Header */}
      <header className="h-14 border-b border-subtle bg-surface px-4 flex items-center justify-between gap-3">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => setMode("chat")}
            className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded-md border border-subtle bg-canvas text-xs text-txtsecondary hover:text-txtprimary hover:border-strong"
          >
            <ArrowLeft size={14} strokeWidth={1.5} />
            <span>{t("backToChat")}</span>
          </button>
          <SiyajLogo size={20} />
          <span className="text-sm font-medium">{t("emailHubTitle")}</span>
        </div>
        <div className="inline-flex items-center gap-1.5 text-[11px] font-mono text-[#10B981]">
          <Shield size={12} strokeWidth={1.5} />
          <span>Fernet Encrypted · HITL Approval</span>
        </div>
      </header>

      <main className="flex-1 max-w-5xl w-full mx-auto px-4 py-6 space-y-6">
        <p className="text-xs text-txtsecondary leading-relaxed">{t("emailHubDesc")}</p>

        {/* Connection Card */}
        <section className="rounded-lg border border-subtle bg-surface p-5 space-y-4">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <Mail size={16} strokeWidth={1.5} className="text-txtsecondary" />
              <h2 className="text-sm font-medium">{configured ? emailAddress : t("myEmail")}</h2>
              {configured && (
                <span className="px-1.5 py-0.5 rounded border border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981] text-[10px] font-mono">
                  CONNECTED
                </span>
              )}
            </div>
            <div className="inline-flex rounded-md border border-subtle bg-inputbg p-0.5 text-xs">
              {(["gmail", "outlook", "custom"] as PresetKey[]).map((k) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => applyPreset(k)}
                  className={`px-3 py-1 rounded transition-colors ${
                    preset === k ? "bg-elevated text-txtprimary border border-subtle" : "text-txtmuted hover:text-txtprimary"
                  }`}
                >
                  {k === "gmail"
                    ? t("emailPresetGmail")
                    : k === "outlook"
                    ? t("emailPresetOutlook")
                    : t("emailPresetCustom")}
                </button>
              ))}
            </div>
          </div>

          {preset === "gmail" && (
            <div className="rounded-md border border-subtle bg-inputbg px-3 py-2 text-[11px] text-txtsecondary leading-relaxed">
              {t("emailGmailHelp")}
            </div>
          )}

          <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
            <label className="space-y-1 text-xs">
              <span className="text-txtsecondary">{t("emailAddress")}</span>
              <input
                type="email"
                value={emailAddress}
                onChange={(e) => setEmailAddress(e.target.value)}
                placeholder="you@company.com"
                className="w-full h-9 px-3 rounded-md border border-subtle bg-inputbg text-xs font-mono focus:outline-none focus:border-strong"
              />
            </label>
            <label className="space-y-1 text-xs">
              <span className="text-txtsecondary">{t("displayName")}</span>
              <input
                type="text"
                value={displayName}
                onChange={(e) => setDisplayName(e.target.value)}
                placeholder="Khalid Mansour"
                className="w-full h-9 px-3 rounded-md border border-subtle bg-inputbg text-xs focus:outline-none focus:border-strong"
              />
            </label>
            <label className="space-y-1 text-xs">
              <span className="text-txtsecondary">{t("emailAppPassword")}</span>
              <input
                type="password"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder={hasSavedPassword ? t("emailAppPasswordKeep") : "xxxx xxxx xxxx xxxx"}
                className="w-full h-9 px-3 rounded-md border border-subtle bg-inputbg text-xs font-mono focus:outline-none focus:border-strong"
              />
            </label>
          </div>

          <div>
            <button
              type="button"
              onClick={() => setShowAdvanced((v) => !v)}
              className="inline-flex items-center gap-1.5 text-[11px] font-mono text-txtmuted hover:text-txtprimary"
            >
              {showAdvanced ? <ChevronDown size={13} strokeWidth={1.5} /> : <ChevronRight size={13} strokeWidth={1.5} />}
              <span>{t("emailAdvancedSettings")}</span>
            </button>
            {showAdvanced && (
              <div className="mt-3 grid grid-cols-1 md:grid-cols-6 gap-2.5 pt-3 border-t border-subtle">
                <label className="md:col-span-2 space-y-1 text-[11px]">
                  <span className="text-txtmuted font-mono">SMTP Host</span>
                  <input
                    value={smtpHost}
                    onChange={(e) => setSmtpHost(e.target.value)}
                    className="w-full h-8 px-2.5 rounded border border-subtle bg-inputbg font-mono text-xs"
                  />
                </label>
                <label className="space-y-1 text-[11px]">
                  <span className="text-txtmuted font-mono">SMTP Port</span>
                  <input
                    type="number"
                    value={smtpPort}
                    onChange={(e) => setSmtpPort(Number(e.target.value))}
                    className="w-full h-8 px-2.5 rounded border border-subtle bg-inputbg font-mono text-xs"
                  />
                </label>
                <label className="md:col-span-2 space-y-1 text-[11px]">
                  <span className="text-txtmuted font-mono">IMAP Host</span>
                  <input
                    value={imapHost}
                    onChange={(e) => setImapHost(e.target.value)}
                    className="w-full h-8 px-2.5 rounded border border-subtle bg-inputbg font-mono text-xs"
                  />
                </label>
                <label className="space-y-1 text-[11px]">
                  <span className="text-txtmuted font-mono">IMAP Port</span>
                  <input
                    type="number"
                    value={imapPort}
                    onChange={(e) => setImapPort(Number(e.target.value))}
                    className="w-full h-8 px-2.5 rounded border border-subtle bg-inputbg font-mono text-xs"
                  />
                </label>
              </div>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2 pt-1">
            <button
              type="button"
              disabled={saving}
              onClick={() => void handleSave()}
              className="inline-flex items-center gap-1.5 px-4 py-2 rounded-md bg-ctabg text-ctatext text-xs font-medium disabled:opacity-50"
            >
              <span>{saving ? "..." : t("emailSaveBtn")}</span>
            </button>
            <button
              type="button"
              disabled={testing}
              onClick={() => void handleTest()}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-md border border-subtle bg-canvas text-xs text-txtprimary hover:border-strong disabled:opacity-50"
            >
              <RefreshCw size={13} strokeWidth={1.5} className={testing ? "animate-spin" : ""} />
              <span>{t("emailTestBtn")}</span>
            </button>
            {configured && (
              <button
                type="button"
                onClick={() => void handleDisconnect()}
                className="inline-flex items-center gap-1.5 px-3 py-2 rounded-md border border-subtle text-xs text-[#EF4444] hover:bg-[rgba(239,68,68,0.08)] ms-auto"
              >
                <Trash2 size={13} strokeWidth={1.5} />
                <span>{t("emailDisconnectBtn")}</span>
              </button>
            )}
          </div>

          {testResult && (
            <div className="flex flex-wrap gap-2 pt-2 border-t border-subtle font-mono text-[11px]">
              <span
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded border ${
                  testResult.smtp_ok
                    ? "border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981]"
                    : "border-[#EF4444]/30 bg-[rgba(239,68,68,0.10)] text-[#EF4444]"
                }`}
              >
                {testResult.smtp_ok ? <CheckCircle2 size={12} strokeWidth={1.5} /> : <XCircle size={12} strokeWidth={1.5} />}
                SMTP {testResult.smtp_ok ? `OK (${testResult.smtp_ms}ms)` : testResult.smtp_error}
              </span>
              <span
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded border ${
                  testResult.imap_ok
                    ? "border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981]"
                    : "border-[#EF4444]/30 bg-[rgba(239,68,68,0.10)] text-[#EF4444]"
                }`}
              >
                {testResult.imap_ok ? <CheckCircle2 size={12} strokeWidth={1.5} /> : <XCircle size={12} strokeWidth={1.5} />}
                IMAP {testResult.imap_ok ? `OK (${testResult.imap_ms}ms · ${testResult.inbox_message_count} msgs)` : testResult.imap_error}
              </span>
            </div>
          )}
        </section>

        {/* Tracked Replies & Inbox Panel */}
        <section className="rounded-lg border border-subtle bg-surface overflow-hidden">
          <div className="flex items-center justify-between gap-2 px-4 py-2.5 border-b border-subtle flex-wrap">
            <div className="inline-flex rounded-md border border-subtle bg-inputbg p-0.5 text-xs">
              <button
                type="button"
                onClick={() => setActiveTab("tracked")}
                className={`inline-flex items-center gap-1.5 px-3 py-1 rounded ${
                  activeTab === "tracked" ? "bg-elevated text-txtprimary border border-subtle" : "text-txtmuted"
                }`}
              >
                <Send size={12} strokeWidth={1.5} />
                <span>{t("emailTabTracked")}</span>
              </button>
              <button
                type="button"
                onClick={() => {
                  setActiveTab("inbox");
                  if (configured && inbox.length === 0) void loadInbox();
                }}
                className={`inline-flex items-center gap-1.5 px-3 py-1 rounded ${
                  activeTab === "inbox" ? "bg-elevated text-txtprimary border border-subtle" : "text-txtmuted"
                }`}
              >
                <Inbox size={12} strokeWidth={1.5} />
                <span>{t("emailTabInbox")}</span>
              </button>
            </div>

            {activeTab === "tracked" ? (
              <button
                type="button"
                disabled={!configured || syncing}
                onClick={() => void handleSyncReplies()}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-subtle bg-canvas text-xs text-txtprimary hover:border-strong disabled:opacity-40"
              >
                <RefreshCw size={12} strokeWidth={1.5} className={syncing ? "animate-spin" : ""} />
                <span>{t("emailSyncReplies")}</span>
              </button>
            ) : (
              <button
                type="button"
                disabled={!configured || loadingInbox}
                onClick={() => void loadInbox()}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-subtle bg-canvas text-xs text-txtprimary hover:border-strong disabled:opacity-40"
              >
                <RefreshCw size={12} strokeWidth={1.5} className={loadingInbox ? "animate-spin" : ""} />
                <span>Refresh</span>
              </button>
            )}
          </div>

          <div className="p-4">
            {activeTab === "tracked" ? (
              tracked.length === 0 ? (
                <div className="text-center py-8 text-xs text-txtmuted">{t("emailNoTracked")}</div>
              ) : (
                <div className="space-y-2">
                  {tracked.map((th) => {
                    const isOpen = expandedThreadId === th.id;
                    const replied = th.status === "replied";
                    return (
                      <div key={th.id} className="rounded-md border border-subtle bg-canvas overflow-hidden">
                        <div className="px-3.5 py-2.5 flex items-center justify-between gap-3 flex-wrap">
                          <button
                            type="button"
                            onClick={() => setExpandedThreadId(isOpen ? null : th.id)}
                            className="flex items-center gap-2 text-start flex-1 min-w-[200px]"
                          >
                            {isOpen ? (
                              <ChevronDown size={13} strokeWidth={1.5} className="text-txtmuted" />
                            ) : (
                              <ChevronRight size={13} strokeWidth={1.5} className="text-txtmuted" />
                            )}
                            <div className="min-w-0">
                              <div dir="auto" className="text-xs font-medium text-txtprimary truncate">
                                {th.subject}
                              </div>
                              <div className="text-[11px] font-mono text-txtmuted truncate">
                                → {th.recipient_email}
                              </div>
                            </div>
                          </button>

                          <div className="flex items-center gap-2">
                            <span
                              className={`px-2 py-0.5 rounded border text-[10px] font-mono ${
                                replied
                                  ? "border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981]"
                                  : "border-[#F59E0B]/30 bg-[rgba(245,158,11,0.10)] text-[#F59E0B]"
                              }`}
                            >
                              {replied ? `${t("emailReplyReceived")} (${th.reply_count})` : t("emailAwaitingReply")}
                            </span>
                            <button
                              type="button"
                              onClick={() =>
                                openChatWithPrompt(
                                  replied
                                    ? `لخّص الرد اللي وصلني من ${th.recipient_email} بخصوص "${th.subject}" وجهّز لي مسودة رد.`
                                    : `جهّز لي مسودة إيميل متابعة لطيف إلى ${th.recipient_email} بخصوص "${th.subject}".`
                                )
                              }
                              className="inline-flex items-center gap-1 px-2 py-1 rounded border border-subtle bg-surface text-[11px] text-txtsecondary hover:text-txtprimary"
                            >
                              <Sparkles size={11} strokeWidth={1.5} />
                              <span>{t("emailDraftFollowup")}</span>
                            </button>
                          </div>
                        </div>

                        {isOpen && replied && (
                          <div className="px-4 py-3 border-t border-subtle bg-surface/60 text-xs space-y-1">
                            <div className="font-mono text-[10px] text-txtmuted">
                              {th.latest_reply_from} · {th.latest_reply_date}
                            </div>
                            <p dir="auto" className="text-txtsecondary whitespace-pre-wrap leading-relaxed">
                              {th.latest_reply_preview}
                            </p>
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              )
            ) : inbox.length === 0 ? (
              <div className="text-center py-8 text-xs text-txtmuted">{t("emailNoInbox")}</div>
            ) : (
              <div className="space-y-2">
                {inbox.map((m) => (
                  <div key={m.uid + m.message_id} className="rounded-md border border-subtle bg-canvas p-3 space-y-1.5">
                    <div className="flex items-start justify-between gap-2 flex-wrap">
                      <div className="min-w-0">
                        <div dir="auto" className="text-xs font-medium text-txtprimary">
                          {m.subject || "(No subject)"}
                        </div>
                        <div className="text-[11px] font-mono text-txtmuted">
                          {m.from} · {m.date}
                        </div>
                      </div>
                      <button
                        type="button"
                        onClick={() =>
                          openChatWithPrompt(
                            `لخّص هذا الإيميل من ${m.from_address} بعنوان "${m.subject}" وجهّز لي مسودة رد مناسب.`
                          )
                        }
                        className="inline-flex items-center gap-1 px-2 py-1 rounded border border-subtle bg-surface text-[11px] text-txtsecondary hover:text-txtprimary shrink-0"
                      >
                        <Sparkles size={11} strokeWidth={1.5} />
                        <span>{t("emailAskAiReply")}</span>
                      </button>
                    </div>
                    <p dir="auto" className="text-xs text-txtsecondary line-clamp-2">
                      {m.preview}
                    </p>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>
      </main>
    </div>
  );
};
