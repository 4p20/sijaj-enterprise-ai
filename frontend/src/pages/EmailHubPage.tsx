import React, { useCallback, useEffect, useState } from "react";
import {
  ArrowLeft,
  Check,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  Copy,
  ExternalLink,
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

type TabPreset = "gmail" | "outlook" | "custom";

const PRESET_DEFAULTS: Record<
  TabPreset,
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

function stripProtoPrefix(msg: string, proto: string): string {
  return (msg || "")
    .replace(new RegExp(`^\\s*(?:${proto}|SMTP|IMAP|Graph)\\s*(?:error)?[:：]?\\s*`, "i"), "")
    .replace(/b(['"])(.*?)\1/g, "$2")
    .trim();
}

export const EmailHubPage: React.FC = () => {
  const { setMode, setPendingChatPrompt, refreshEmailSummary, notify, t } = useApp();

  const [tabPreset, setTabPreset] = useState<TabPreset>("gmail");
  const [savedPreset, setSavedPreset] = useState<EmailConfigItem["provider_preset"]>("gmail");
  const [authStatus, setAuthStatus] = useState<"unverified" | "verified" | "failed">("unverified");
  const [lastVerifiedAt, setLastVerifiedAt] = useState<string | null>(null);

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
  const [showLegacyOutlookSmtp, setShowLegacyOutlookSmtp] = useState(false);

  // Microsoft OAuth 2.0 state
  const [azureClientId, setAzureClientId] = useState("");
  const [azureTenantId, setAzureTenantId] = useState("common");
  const [redirectUri, setRedirectUri] = useState(
    `${window.location.origin}/api/v1/user/email/oauth/microsoft/callback`
  );
  const [oauthStarting, setOauthStarting] = useState(false);
  const [copiedUri, setCopiedUri] = useState(false);

  const [configured, setConfigured] = useState(false);
  const [hasSavedPassword, setHasSavedPassword] = useState(false);
  const [hasOauthToken, setHasOauthToken] = useState(false);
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
    transport?: string;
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
        const sp = res.config.provider_preset;
        setSavedPreset(sp);
        setTabPreset(sp === "outlook_oauth" ? "outlook" : sp);
        setAuthStatus(
          res.config.auth_status || (res.config.last_verified_at ? "verified" : "unverified")
        );
        setLastVerifiedAt(res.config.last_verified_at || null);
        setEmailAddress(res.config.email_address);
        setDisplayName(res.config.display_name || "");
        if (res.config.smtp_host) setSmtpHost(res.config.smtp_host);
        setSmtpPort(res.config.smtp_port || 587);
        setSmtpSec(res.config.smtp_security || "starttls");
        if (res.config.imap_host) setImapHost(res.config.imap_host);
        setImapPort(res.config.imap_port || 993);
        setImapSec(res.config.imap_security || "ssl");
        if (res.config.oauth_client_id) setAzureClientId(res.config.oauth_client_id);
        if (res.config.oauth_tenant_id) setAzureTenantId(res.config.oauth_tenant_id);
        setHasSavedPassword(res.config.has_password);
        setHasOauthToken(Boolean(res.config.has_oauth_token));
        if (sp === "custom") setShowAdvanced(true);
      } else {
        setAuthStatus("unverified");
        setLastVerifiedAt(null);
        setHasOauthToken(false);
      }
    } catch {
      // ignore
    }
  }, []);

  const loadOauthDefaults = useCallback(async () => {
    try {
      const d = await apiRequest<{
        default_client_id: string;
        default_tenant_id: string;
        default_redirect_uri: string;
      }>("/api/v1/user/email/oauth/microsoft/defaults");
      if (d.default_client_id) setAzureClientId((prev) => prev || d.default_client_id);
      if (d.default_tenant_id) setAzureTenantId((prev) => prev || d.default_tenant_id);
      if (d.default_redirect_uri) setRedirectUri(d.default_redirect_uri);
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
      notify(err instanceof Error ? err.message : "Inbox fetch failed", "error");
    } finally {
      setLoadingInbox(false);
    }
  }, [notify]);

  useEffect(() => {
    void loadConfig();
    void loadOauthDefaults();
    void loadTracked();
  }, [loadConfig, loadOauthDefaults, loadTracked]);

  // Listen for OAuth popup completion
  useEffect(() => {
    const onMessage = (ev: MessageEvent) => {
      if (ev.data?.type === "SIYAJ_OAUTH_OK") {
        notify(`Microsoft Graph connected (${ev.data.email || ""})`, "success");
        void loadConfig();
        void refreshEmailSummary();
      } else if (ev.data?.type === "SIYAJ_OAUTH_ERR") {
        notify(String(ev.data.error || "Microsoft OAuth failed"), "error");
      }
    };
    window.addEventListener("message", onMessage);
    return () => window.removeEventListener("message", onMessage);
  }, [loadConfig, refreshEmailSummary, notify]);

  const applyPreset = (key: TabPreset) => {
    setTabPreset(key);
    setTestResult(null);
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
          provider_preset: tabPreset,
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
      setSavedPreset(tabPreset);
      setHasSavedPassword(true);
      setAuthStatus("unverified");
      setLastVerifiedAt(null);
      await refreshEmailSummary();
      notify("Email settings saved (encrypted). Click Test to verify.", "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Save failed", "error");
    } finally {
      setSaving(false);
    }
  };

  const handleMicrosoftOAuth = async () => {
    setOauthStarting(true);
    try {
      const res = await apiRequest<{ authorize_url: string; redirect_uri: string }>(
        "/api/v1/user/email/oauth/microsoft/start",
        {
          method: "POST",
          body: JSON.stringify({
            client_id: azureClientId.trim(),
            tenant_id: azureTenantId.trim() || "common",
            redirect_uri: redirectUri.trim(),
          }),
        }
      );
      const popup = window.open(res.authorize_url, "sijaj_ms_oauth", "width=540,height=680");
      if (!popup) {
        window.location.href = res.authorize_url;
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : "Could not start Microsoft OAuth", "error");
    } finally {
      setOauthStarting(false);
    }
  };

  const handleTest = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const isGraphAccount = configured && savedPreset === "outlook_oauth" && tabPreset === "outlook";
      const bodyPayload =
        !isGraphAccount && emailAddress.trim() && (password || !configured)
          ? {
              provider_preset: tabPreset,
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
        transport?: string;
      }>("/api/v1/user/email/test", {
        method: "POST",
        body: bodyPayload ? JSON.stringify(bodyPayload) : undefined,
      });
      setTestResult(res);
      if (res.smtp_ok && res.imap_ok) {
        setAuthStatus("verified");
        setLastVerifiedAt(new Date().toISOString());
        notify(
          res.transport === "microsoft_graph"
            ? `Microsoft Graph OK (${res.inbox_message_count} messages)`
            : `SMTP & IMAP OK (${res.inbox_message_count} messages)`,
          "success"
        );
      } else {
        setAuthStatus("failed");
        const cleanErr = stripProtoPrefix(res.smtp_error || res.imap_error, "SMTP");
        notify(cleanErr || "Connection test failed", "warn");
      }
    } catch (err) {
      setAuthStatus("failed");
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
      setHasOauthToken(false);
      setAuthStatus("unverified");
      setLastVerifiedAt(null);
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

  // Accurate status badge (never green unless verified!)
  const isVerified = configured && authStatus === "verified" && Boolean(lastVerifiedAt);
  const isFailed = authStatus === "failed" || (testResult !== null && (!testResult.smtp_ok || !testResult.imap_ok));

  const statusBadge = !configured ? null : isVerified && !isFailed ? (
    <span className="px-1.5 py-0.5 rounded border border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981] text-[10px] font-mono">
      {t("emailStatusVerified")}
    </span>
  ) : isFailed ? (
    <span className="px-1.5 py-0.5 rounded border border-[#EF4444]/30 bg-[rgba(239,68,68,0.10)] text-[#EF4444] text-[10px] font-mono">
      {t("emailStatusAuthFailed")}
    </span>
  ) : (
    <span className="px-1.5 py-0.5 rounded border border-[#F59E0B]/30 bg-[rgba(245,158,11,0.10)] text-[#F59E0B] text-[10px] font-mono">
      {t("emailStatusUnverified")}
    </span>
  );

  const showSmtpForm = tabPreset !== "outlook" || showLegacyOutlookSmtp;

  return (
    <div className="min-h-screen bg-canvas text-txtprimary flex flex-col">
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
              {statusBadge}
              {configured && savedPreset === "outlook_oauth" && hasOauthToken && (
                <span className="px-1.5 py-0.5 rounded border border-[#3B82F6]/30 bg-[rgba(59,130,246,0.10)] text-[#3B82F6] text-[10px] font-mono">
                  OAuth 2.0 / Graph
                </span>
              )}
            </div>
            <div className="inline-flex rounded-md border border-subtle bg-inputbg p-0.5 text-xs">
              {(["gmail", "outlook", "custom"] as TabPreset[]).map((k) => (
                <button
                  key={k}
                  type="button"
                  onClick={() => applyPreset(k)}
                  className={`px-3 py-1 rounded transition-colors ${
                    tabPreset === k
                      ? "bg-elevated text-txtprimary border border-subtle"
                      : "text-txtmuted hover:text-txtprimary"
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

          {tabPreset === "gmail" && (
            <div className="rounded-md border border-subtle bg-inputbg px-3 py-2 text-[11px] text-txtsecondary leading-relaxed">
              {t("emailGmailHelp")}
            </div>
          )}

          {/* Outlook / M365 OAuth 2.0 Panel */}
          {tabPreset === "outlook" && (
            <div className="rounded-md border border-[#3B82F6]/30 bg-[rgba(59,130,246,0.06)] p-4 space-y-3">
              <p className="text-[11px] text-txtsecondary leading-relaxed">{t("emailOutlookOAuthNote")}</p>

              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                <label className="md:col-span-2 space-y-1 text-xs">
                  <span className="text-txtsecondary">{t("emailAzureClientId")}</span>
                  <input
                    value={azureClientId}
                    onChange={(e) => setAzureClientId(e.target.value)}
                    placeholder="xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
                    className="w-full h-9 px-3 rounded-md border border-subtle bg-inputbg text-xs font-mono focus:outline-none focus:border-strong"
                  />
                </label>
                <label className="space-y-1 text-xs">
                  <span className="text-txtsecondary">{t("emailTenantId")}</span>
                  <input
                    value={azureTenantId}
                    onChange={(e) => setAzureTenantId(e.target.value)}
                    placeholder="common"
                    className="w-full h-9 px-3 rounded-md border border-subtle bg-inputbg text-xs font-mono focus:outline-none focus:border-strong"
                  />
                </label>
              </div>

              <div className="flex items-center gap-2 text-[11px]">
                <span className="text-txtmuted shrink-0">{t("emailRedirectUri")}:</span>
                <code className="px-2 py-1 rounded bg-inputbg border border-subtle font-mono text-[11px] text-txtsecondary truncate flex-1">
                  {redirectUri}
                </code>
                <button
                  type="button"
                  onClick={() => {
                    void navigator.clipboard.writeText(redirectUri);
                    setCopiedUri(true);
                    window.setTimeout(() => setCopiedUri(false), 1500);
                  }}
                  className="inline-flex items-center gap-1 px-2 py-1 rounded border border-subtle bg-surface text-txtsecondary hover:text-txtprimary shrink-0"
                >
                  {copiedUri ? <Check size={12} strokeWidth={1.5} className="text-[#10B981]" /> : <Copy size={12} strokeWidth={1.5} />}
                  <span>{copiedUri ? t("copied") : t("copyPayload")}</span>
                </button>
              </div>

              <div className="flex flex-wrap items-center gap-2 pt-1">
                <button
                  type="button"
                  disabled={oauthStarting}
                  onClick={() => void handleMicrosoftOAuth()}
                  className="inline-flex items-center gap-1.5 px-4 py-2 rounded-md bg-ctabg text-ctatext text-xs font-medium disabled:opacity-50"
                >
                  <ExternalLink size={13} strokeWidth={1.5} />
                  <span>{oauthStarting ? "..." : t("emailConnectMicrosoft")}</span>
                </button>
                {configured && savedPreset === "outlook_oauth" && (
                  <button
                    type="button"
                    disabled={testing}
                    onClick={() => void handleTest()}
                    className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-md border border-subtle bg-canvas text-xs text-txtprimary hover:border-strong disabled:opacity-50"
                  >
                    <RefreshCw size={13} strokeWidth={1.5} className={testing ? "animate-spin" : ""} />
                    <span>{t("emailTestGraphBtn")}</span>
                  </button>
                )}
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

              <button
                type="button"
                onClick={() => setShowLegacyOutlookSmtp((v) => !v)}
                className="inline-flex items-center gap-1.5 text-[11px] font-mono text-txtmuted hover:text-txtprimary pt-1"
              >
                {showLegacyOutlookSmtp ? <ChevronDown size={13} strokeWidth={1.5} /> : <ChevronRight size={13} strokeWidth={1.5} />}
                <span>{t("emailLegacySmtpToggle")}</span>
              </button>
            </div>
          )}

          {showSmtpForm && (
            <>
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
                {configured && tabPreset !== "outlook" && (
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
            </>
          )}

          {testResult && (
            <div className="flex flex-wrap gap-2 pt-2 border-t border-subtle font-mono text-[11px]">
              {testResult.transport === "microsoft_graph" ? (
                <span
                  className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded border ${
                    testResult.smtp_ok
                      ? "border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981]"
                      : "border-[#EF4444]/30 bg-[rgba(239,68,68,0.10)] text-[#EF4444]"
                  }`}
                >
                  {testResult.smtp_ok ? <CheckCircle2 size={12} strokeWidth={1.5} /> : <XCircle size={12} strokeWidth={1.5} />}
                  Graph:{" "}
                  {testResult.smtp_ok
                    ? `OK (${testResult.smtp_ms}ms · ${testResult.inbox_message_count} msgs)`
                    : stripProtoPrefix(testResult.smtp_error, "Graph")}
                </span>
              ) : (
                <>
                  <span
                    className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded border ${
                      testResult.smtp_ok
                        ? "border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981]"
                        : "border-[#EF4444]/30 bg-[rgba(239,68,68,0.10)] text-[#EF4444]"
                    }`}
                  >
                    {testResult.smtp_ok ? <CheckCircle2 size={12} strokeWidth={1.5} /> : <XCircle size={12} strokeWidth={1.5} />}
                    SMTP:{" "}
                    {testResult.smtp_ok
                      ? `OK (${testResult.smtp_ms}ms)`
                      : stripProtoPrefix(testResult.smtp_error, "SMTP")}
                  </span>
                  <span
                    className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded border ${
                      testResult.imap_ok
                        ? "border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981]"
                        : "border-[#EF4444]/30 bg-[rgba(239,68,68,0.10)] text-[#EF4444]"
                    }`}
                  >
                    {testResult.imap_ok ? <CheckCircle2 size={12} strokeWidth={1.5} /> : <XCircle size={12} strokeWidth={1.5} />}
                    IMAP:{" "}
                    {testResult.imap_ok
                      ? `OK (${testResult.imap_ms}ms · ${testResult.inbox_message_count} msgs)`
                      : stripProtoPrefix(testResult.imap_error, "IMAP")}
                  </span>
                </>
              )}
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
