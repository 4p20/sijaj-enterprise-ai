import React, { useCallback, useEffect, useState } from "react";
import {
  ArrowLeft,
  Check,
  Copy,
  Download,
  Globe,
  Laptop,
  Link2,
  RefreshCw,
  Unplug,
  Wifi,
} from "lucide-react";
import { apiRequest } from "../lib/api";
import { useApp } from "../store/appStore";
import { SiyajLogo } from "../components/ui/SiyajLogo";
import { formatMbToGb, nodeStatusColor } from "../lib/utils";

interface PeerStatusPayload {
  lan_url: string;
  public_url: string;
  tunnel: { status: string; public_url: string; error: string; binary_ready: boolean };
  peer_client: {
    connected: boolean;
    state: string;
    gateway_url: string;
    node_id: string;
    display_name: string;
    jobs_served: number;
    last_error: string;
  };
  github_app_url: string;
  local_app_zip_url: string;
  connected_devices: Array<{
    id: string;
    display_name: string;
    gpu_name: string;
    backend: string;
    vram_total_mb: number;
    status: string;
    transport: string;
    loaded_model: string;
  }>;
}

interface InviteData {
  code: string;
  expires_at: string;
  lan_url: string;
  tunnel_url: string;
  active_url: string;
  invite: string;
  download_app_url: string;
  local_app_zip_url: string;
}

export const ConnectDevicesPage: React.FC = () => {
  const { setMode, notify, t } = useApp();
  const [status, setStatus] = useState<PeerStatusPayload | null>(null);
  const [invite, setInvite] = useState<InviteData | null>(null);
  const [tunnelBusy, setTunnelBusy] = useState(false);
  const [inviteInput, setInviteInput] = useState("");
  const [manualUrl, setManualUrl] = useState("");
  const [manualCode, setManualCode] = useState("");
  const [friendlyName, setFriendlyName] = useState("");
  const [connecting, setConnecting] = useState(false);
  const [copiedKey, setCopiedKey] = useState("");

  const loadStatus = useCallback(async () => {
    try {
      const data = await apiRequest<PeerStatusPayload>("/api/v1/peers/status");
      setStatus(data);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to fetch device link status", "error");
    }
  }, [notify]);

  useEffect(() => {
    void loadStatus();
    const id = window.setInterval(() => void loadStatus(), 3500);
    return () => window.clearInterval(id);
  }, [loadStatus]);

  const handleCopy = async (key: string, val: string) => {
    await navigator.clipboard.writeText(val);
    setCopiedKey(key);
    window.setTimeout(() => setCopiedKey(""), 1600);
  };

  const handleStartTunnel = async () => {
    setTunnelBusy(true);
    try {
      const res = await apiRequest<{ status: string; public_url: string; error: string }>("/api/v1/peers/tunnel/start", {
        method: "POST",
      });
      if (res.status === "running" && res.public_url) {
        notify("Free Internet Server is live!", "success");
      } else if (res.error) {
        notify(res.error, "error");
      }
      await loadStatus();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Tunnel failed", "error");
    } finally {
      setTunnelBusy(false);
    }
  };

  const handleStopTunnel = async () => {
    setTunnelBusy(true);
    try {
      await apiRequest("/api/v1/peers/tunnel/stop", { method: "POST" });
      await loadStatus();
    } finally {
      setTunnelBusy(false);
    }
  };

  const handleGenerateInvite = async () => {
    try {
      const res = await apiRequest<InviteData>("/api/v1/peers/invite", { method: "POST" });
      setInvite(res);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to create invite", "error");
    }
  };

  const handleConnect = async (e: React.FormEvent) => {
    e.preventDefault();
    setConnecting(true);
    try {
      await apiRequest("/api/v1/peers/connect", {
        method: "POST",
        body: JSON.stringify({
          invite: inviteInput.trim(),
          gateway_url: manualUrl.trim(),
          pair_code: manualCode.trim(),
          display_name: friendlyName.trim(),
        }),
      });
      notify("Connected to friend's SIYAJ device!", "success");
      setInviteInput("");
      setManualCode("");
      await loadStatus();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Connection failed", "error");
    } finally {
      setConnecting(false);
    }
  };

  const handleDisconnect = async () => {
    try {
      await apiRequest("/api/v1/peers/disconnect", { method: "POST" });
      notify("Disconnected", "success");
      await loadStatus();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Disconnect failed", "error");
    }
  };

  const tunnel = status?.tunnel;
  const pc = status?.peer_client;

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
          <span className="text-xs font-mono text-txtmuted">/ {t("connectDevices")}</span>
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
            <h1 className="text-lg font-semibold tracking-[-0.02em] text-txtprimary">{t("connectTitle")}</h1>
            <p className="text-xs text-txtsecondary">{t("connectDesc")}</p>
          </div>

          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {/* Column 1: Host / Share This PC */}
            <div className="bg-surface border border-subtle rounded-lg p-5 space-y-4">
              <div className="flex items-center gap-2 border-b border-subtle pb-3">
                <Wifi size={16} strokeWidth={1.5} className="text-[#10B981]" />
                <h2 className="text-sm font-medium text-txtprimary">{t("hostSectionTitle")}</h2>
              </div>

              <div className="p-3 rounded-md bg-inputbg border border-subtle space-y-1">
                <div className="text-[10px] font-mono uppercase text-txtmuted">Same Wi-Fi / LAN URL</div>
                <div className="flex items-center justify-between text-xs font-mono text-txtprimary">
                  <span>{status?.lan_url || "..."}</span>
                  {status?.lan_url && (
                    <button
                      type="button"
                      onClick={() => void handleCopy("lan", status.lan_url)}
                      className="text-txtsecondary hover:text-txtprimary"
                    >
                      {copiedKey === "lan" ? <Check size={13} className="text-[#10B981]" /> : <Copy size={13} />}
                    </button>
                  )}
                </div>
              </div>

              <div className="p-3 rounded-md bg-inputbg border border-subtle space-y-2.5">
                <div className="flex items-center justify-between">
                  <div className="flex items-center gap-1.5 text-[11px] font-mono uppercase text-txtsecondary">
                    <Globe size={13} strokeWidth={1.5} />
                    <span>Free Internet Tunnel (Cloudflare)</span>
                  </div>
                  <span
                    className={`text-[10px] font-mono px-1.5 py-0.5 rounded border ${
                      tunnel?.status === "running"
                        ? "text-[#10B981] border-[#10B981]/30 bg-[rgba(16,185,129,0.10)]"
                        : "text-txtmuted border-subtle bg-elevated"
                    }`}
                  >
                    {tunnel?.status || "stopped"}
                  </span>
                </div>

                {tunnel?.status === "running" && tunnel.public_url ? (
                  <div className="space-y-2">
                    <div className="text-xs font-mono text-[#10B981] break-all">{tunnel.public_url}</div>
                    <button
                      type="button"
                      disabled={tunnelBusy}
                      onClick={() => void handleStopTunnel()}
                      className="w-full py-1.5 text-xs rounded-md border border-subtle bg-elevated text-txtsecondary hover:text-[#EF4444]"
                    >
                      {t("stopFreeTunnel")}
                    </button>
                  </div>
                ) : (
                  <button
                    type="button"
                    disabled={tunnelBusy}
                    onClick={() => void handleStartTunnel()}
                    className="w-full py-2 text-xs font-medium rounded-md border border-subtle bg-elevated text-txtprimary hover:border-strong disabled:opacity-50"
                  >
                    {tunnelBusy ? "Starting tunnel..." : t("startFreeTunnel")}
                  </button>
                )}
                {tunnel?.error && <div className="text-[11px] text-[#EF4444] font-mono">{tunnel.error}</div>}
              </div>

              <button
                type="button"
                onClick={() => void handleGenerateInvite()}
                className="w-full py-2.5 text-xs font-medium rounded-md bg-ctabg text-ctatext hover:opacity-90"
              >
                {t("generateInvite")}
              </button>

              {invite && (
                <div className="p-3.5 rounded-md bg-inputbg border border-[#10B981]/30 space-y-2.5">
                  <div className="flex items-center justify-between">
                    <span className="text-[11px] text-txtmuted">6-Digit Code</span>
                    <span className="text-2xl font-mono font-semibold tracking-[0.2em] tabular-nums text-txtprimary">
                      {invite.code}
                    </span>
                  </div>
                  <div className="space-y-1">
                    <div className="text-[10px] font-mono text-txtmuted">1-Line Invite (Send to Friend)</div>
                    <div className="flex items-center gap-2 p-2 rounded bg-surface border border-subtle text-[11px] font-mono break-all">
                      <span className="flex-1 text-txtprimary">{invite.invite}</span>
                      <button
                        type="button"
                        onClick={() => void handleCopy("invite", invite.invite)}
                        className="shrink-0 inline-flex items-center gap-1 px-2 py-1 rounded bg-elevated border border-subtle text-txtprimary"
                      >
                        {copiedKey === "invite" ? <Check size={12} className="text-[#10B981]" /> : <Copy size={12} />}
                        <span>{copiedKey === "invite" ? t("copied") : t("copyInvite")}</span>
                      </button>
                    </div>
                  </div>
                </div>
              )}
            </div>

            {/* Column 2: Join a Friend's Device */}
            <div className="bg-surface border border-subtle rounded-lg p-5 space-y-4">
              <div className="flex items-center gap-2 border-b border-subtle pb-3">
                <Link2 size={16} strokeWidth={1.5} className="text-[#3B82F6]" />
                <h2 className="text-sm font-medium text-txtprimary">{t("joinSectionTitle")}</h2>
              </div>

              {pc?.connected ? (
                <div className="p-4 rounded-md border border-[#10B981]/30 bg-[rgba(16,185,129,0.08)] space-y-3">
                  <div className="flex items-center justify-between">
                    <span className="inline-flex items-center gap-2 text-xs font-medium text-[#10B981]">
                      <span className="w-2 h-2 rounded-full bg-[#10B981]" />
                      Connected to Host
                    </span>
                    <span className="text-[11px] font-mono text-txtsecondary">Jobs served: {pc.jobs_served}</span>
                  </div>
                  <div className="text-xs font-mono text-txtprimary break-all">{pc.gateway_url}</div>
                  <button
                    type="button"
                    onClick={() => void handleDisconnect()}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-md border border-[#EF4444]/40 text-[#EF4444]"
                  >
                    <Unplug size={13} strokeWidth={1.5} />
                    <span>{t("disconnectDevice")}</span>
                  </button>
                </div>
              ) : (
                <form onSubmit={handleConnect} className="space-y-3">
                  <div className="space-y-1">
                    <label className="text-xs text-txtsecondary">Quick Invite (Recommended)</label>
                    <input
                      value={inviteInput}
                      onChange={(e) => setInviteInput(e.target.value)}
                      placeholder={t("pasteInvitePlaceholder")}
                      className="w-full px-3 py-2 text-xs font-mono rounded-md bg-inputbg border border-subtle"
                    />
                  </div>
                  <div className="text-center text-[10px] font-mono text-txtmuted uppercase">— OR MANUAL —</div>
                  <div className="grid grid-cols-3 gap-2">
                    <input
                      value={manualUrl}
                      onChange={(e) => setManualUrl(e.target.value)}
                      placeholder="http://192.168.1.x:7700"
                      className="col-span-2 px-3 py-2 text-xs font-mono rounded-md bg-inputbg border border-subtle"
                    />
                    <input
                      value={manualCode}
                      onChange={(e) => setManualCode(e.target.value)}
                      placeholder="123456"
                      maxLength={6}
                      className="px-3 py-2 text-xs font-mono rounded-md bg-inputbg border border-subtle text-center tracking-widest"
                    />
                  </div>
                  <input
                    value={friendlyName}
                    onChange={(e) => setFriendlyName(e.target.value)}
                    placeholder="My Device Name (optional)"
                    className="w-full px-3 py-2 text-xs rounded-md bg-inputbg border border-subtle"
                  />
                  {pc?.last_error && (
                    <div className="text-[11px] font-mono text-[#EF4444]">{pc.last_error}</div>
                  )}
                  <button
                    type="submit"
                    disabled={connecting || (!inviteInput.trim() && (!manualUrl.trim() || !manualCode.trim()))}
                    className="w-full py-2.5 text-xs font-medium rounded-md bg-ctabg text-ctatext disabled:opacity-40"
                  >
                    {connecting ? "Connecting..." : t("connectMyDevice")}
                  </button>
                </form>
              )}

              {/* Connected Devices List */}
              <div className="pt-3 border-t border-subtle space-y-2">
                <div className="text-[11px] font-mono uppercase text-txtmuted">Active Pool Devices</div>
                {(status?.connected_devices || []).length === 0 ? (
                  <div className="text-xs text-txtmuted font-mono">No active devices yet.</div>
                ) : (
                  (status?.connected_devices || []).map((dev) => (
                    <div
                      key={dev.id}
                      className="p-2.5 rounded-md bg-inputbg border border-subtle flex items-center justify-between gap-2 text-xs"
                    >
                      <div className="flex items-center gap-2 min-w-0">
                        <span className={`w-2 h-2 rounded-full shrink-0 ${nodeStatusColor(dev.status)}`} />
                        <Laptop size={13} strokeWidth={1.5} className="text-txtmuted shrink-0" />
                        <div className="min-w-0">
                          <div className="font-medium text-txtprimary truncate">{dev.display_name}</div>
                          <div className="text-[10px] font-mono text-txtmuted truncate">
                            {dev.gpu_name} · {formatMbToGb(dev.vram_total_mb)} · {dev.transport.toUpperCase()}
                          </div>
                        </div>
                      </div>
                      <span className="text-[10px] font-mono text-txtsecondary uppercase shrink-0">{dev.backend}</span>
                    </div>
                  ))
                )}
              </div>
            </div>
          </div>

          {/* Send App to Friend Card */}
          <div className="bg-surface border border-subtle rounded-lg p-5 flex flex-col md:flex-row items-start md:items-center justify-between gap-4">
            <div className="space-y-1 max-w-2xl">
              <h3 className="text-sm font-medium text-txtprimary">{t("friendDownloadTitle")}</h3>
              <p className="text-xs text-txtsecondary leading-relaxed">{t("friendDownloadDesc")}</p>
            </div>
            <div className="flex flex-wrap gap-2 shrink-0">
              <a
                href={status?.github_app_url || "https://github.com/4p20/sijaj-enterprise-ai/releases/latest/download/SIYAJ-Windows.zip"}
                target="_blank"
                rel="noreferrer"
                className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium rounded-md bg-ctabg text-ctatext"
              >
                <Download size={13} strokeWidth={1.5} />
                <span>{t("downloadFullAppGithub")}</span>
              </a>
              <a
                href="/download/app.zip"
                className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs rounded-md border border-subtle bg-elevated text-txtprimary hover:border-strong"
              >
                <Download size={13} strokeWidth={1.5} />
                <span>{t("downloadFullAppLocal")}</span>
              </a>
            </div>
          </div>
        </div>
      </main>
    </div>
  );
};
