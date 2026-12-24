import React, { useCallback, useEffect, useState } from "react";
import { CheckCircle2, Cloud, Pencil, Plus, Star, Trash2, Zap } from "lucide-react";
import { apiRequest, CloudProvider } from "../../lib/api";
import { useApp } from "../../store/appStore";

export const AdminProviders: React.FC = () => {
  const { t, notify } = useApp();
  const [providers, setProviders] = useState<CloudProvider[]>([]);
  const [showForm, setShowForm] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [testingId, setTestingId] = useState<string | null>(null);

  const [name, setName] = useState("");
  const [providerType, setProviderType] = useState<"openai_compatible" | "anthropic" | "gemini">("openai_compatible");
  const [baseUrl, setBaseUrl] = useState("https://api.openai.com/v1");
  const [modelName, setModelName] = useState("gpt-4o-mini");
  const [apiKey, setApiKey] = useState("");
  const [isDefault, setIsDefault] = useState(true);

  const loadProviders = useCallback(async () => {
    try {
      const list = await apiRequest<CloudProvider[]>("/api/v1/admin/providers");
      setProviders(list);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to load providers", "error");
    }
  }, [notify]);

  useEffect(() => {
    void loadProviders();
  }, [loadProviders]);

  const handleTypeChange = (pt: "openai_compatible" | "anthropic" | "gemini") => {
    setProviderType(pt);
    if (pt === "openai_compatible") {
      setBaseUrl("https://api.openai.com/v1");
      setModelName("gpt-4o-mini");
    } else if (pt === "anthropic") {
      setBaseUrl("https://api.anthropic.com");
      setModelName("claude-3-5-sonnet-20241022");
    } else {
      setBaseUrl("https://generativelanguage.googleapis.com/v1beta");
      setModelName("gemini-3.5-flash-lite");
    }
  };

  const resetForm = () => {
    setEditingId(null);
    setName("");
    setProviderType("openai_compatible");
    setBaseUrl("https://api.openai.com/v1");
    setModelName("gpt-4o-mini");
    setApiKey("");
    setIsDefault(true);
  };

  const startEdit = (p: CloudProvider) => {
    setEditingId(p.id);
    setName(p.name);
    setProviderType(p.provider_type);
    setBaseUrl(p.base_url);
    setModelName(p.model_name);
    setApiKey("");
    setIsDefault(p.is_default);
    setShowForm(true);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      if (editingId) {
        const body: Record<string, unknown> = {
          name,
          provider_type: providerType,
          base_url: baseUrl,
          model_name: modelName,
          is_default: isDefault,
          is_enabled: true,
        };
        if (apiKey.trim()) body.api_key = apiKey.trim();
        await apiRequest(`/api/v1/admin/providers/${editingId}`, {
          method: "PUT",
          body: JSON.stringify(body),
        });
        notify("Provider updated", "success");
      } else {
        await apiRequest("/api/v1/admin/providers", {
          method: "POST",
          body: JSON.stringify({
            name,
            provider_type: providerType,
            base_url: baseUrl,
            model_name: modelName,
            api_key: apiKey,
            is_default: isDefault,
            is_enabled: true,
          }),
        });
        notify("Cloud provider encrypted and saved", "success");
      }
      setShowForm(false);
      resetForm();
      await loadProviders();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to save provider", "error");
    }
  };

  const handleSetDefault = async (id: string) => {
    try {
      await apiRequest(`/api/v1/admin/providers/${id}`, {
        method: "PUT",
        body: JSON.stringify({ is_default: true, is_enabled: true }),
      });
      notify("Default provider updated", "success");
      await loadProviders();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to set default", "error");
    }
  };

  const handleTest = async (id: string) => {
    setTestingId(id);
    try {
      const res = await apiRequest<{ ok: boolean; latency_ms: number; detail: string }>(
        `/api/v1/admin/providers/${id}/test`,
        { method: "POST" }
      );
      notify(res.ok ? `Connected (${res.latency_ms}ms)` : `Test failed: ${res.detail}`, res.ok ? "success" : "error");
      await loadProviders();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Test error", "error");
    } finally {
      setTestingId(null);
    }
  };

  const handleDelete = async (id: string) => {
    try {
      await apiRequest(`/api/v1/admin/providers/${id}`, { method: "DELETE" });
      await loadProviders();
      notify("Provider deleted", "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Delete failed", "error");
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-lg font-semibold tracking-[-0.02em] text-txtprimary">{t("providersTitle")}</h1>
          <p className="text-xs text-txtsecondary">{t("providersDesc")}</p>
        </div>
        <button
          type="button"
          onClick={() => {
            if (showForm && editingId) {
              resetForm();
            } else {
              if (!showForm) resetForm();
              setShowForm((v) => !v);
            }
          }}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium rounded-md bg-ctabg text-ctatext"
        >
          <Plus size={14} strokeWidth={1.5} />
          <span>{t("addProvider")}</span>
        </button>
      </div>

      {showForm && (
        <form onSubmit={handleSubmit} className="bg-surface border border-subtle rounded-lg p-4 space-y-3">
          <div className="flex flex-wrap items-center gap-2 pb-2 border-b border-subtle text-[11px]">
            <span className="text-txtmuted font-mono uppercase">Quick Presets:</span>
            {[
              { label: "OpenAI", type: "openai_compatible" as const, url: "https://api.openai.com/v1", model: "gpt-4o-mini" },
              { label: "Anthropic", type: "anthropic" as const, url: "https://api.anthropic.com", model: "claude-3-5-sonnet-20241022" },
              { label: "Gemini 3.5 Flash-Lite", type: "openai_compatible" as const, url: "https://generativelanguage.googleapis.com/v1beta/openai/", model: "gemini-3.5-flash-lite" },
              { label: "Gemini 4 Hydrogen", type: "openai_compatible" as const, url: "https://generativelanguage.googleapis.com/v1beta/openai/", model: "gemini-4-hydrogen" },
              { label: t("kimiPreset"), type: "openai_compatible" as const, url: "https://api.moonshot.ai/v1", model: "moonshot-v1-auto" },
              { label: "DeepSeek API", type: "openai_compatible" as const, url: "https://api.deepseek.com/v1", model: "deepseek-chat" },
            ].map((pr) => (
              <button
                key={pr.label}
                type="button"
                onClick={() => {
                  setName(pr.label);
                  setProviderType(pr.type);
                  setBaseUrl(pr.url);
                  setModelName(pr.model);
                }}
                className="px-2 py-1 rounded border border-subtle bg-elevated text-txtsecondary hover:text-txtprimary hover:border-strong"
              >
                {pr.label}
              </button>
            ))}
          </div>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-3">
            <input
              required
              placeholder="Provider Label (e.g. OpenAI Prod)"
              value={name}
              onChange={(e) => setName(e.target.value)}
              className="px-3 py-2 text-xs rounded-md bg-inputbg border border-subtle"
            />
            <select
              value={providerType}
              onChange={(e) => handleTypeChange(e.target.value as "openai_compatible" | "anthropic" | "gemini")}
              className="px-3 py-2 text-xs rounded-md bg-inputbg border border-subtle"
            >
              <option value="openai_compatible">OpenAI-Compatible (OpenAI / Groq / DeepSeek / OpenRouter)</option>
              <option value="anthropic">Anthropic Claude</option>
              <option value="gemini">Google Gemini</option>
            </select>
            <input
              required
              placeholder="Base URL"
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              className="px-3 py-2 text-xs font-mono rounded-md bg-inputbg border border-subtle"
            />
            <input
              required
              placeholder="Model Name"
              value={modelName}
              onChange={(e) => setModelName(e.target.value)}
              className="px-3 py-2 text-xs font-mono rounded-md bg-inputbg border border-subtle"
            />
            <input
              required={!editingId}
              type="password"
              placeholder={editingId ? "API Key (leave blank to keep existing encrypted key)" : "API Key (Encrypted with Fernet on save)"}
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              className="md:col-span-2 px-3 py-2 text-xs font-mono rounded-md bg-inputbg border border-subtle"
            />
          </div>
          <div className="flex items-center justify-between pt-2">
            <label className="inline-flex items-center gap-2 text-xs text-txtsecondary">
              <input type="checkbox" checked={isDefault} onChange={(e) => setIsDefault(e.target.checked)} />
              <span>Set as default Cloud provider</span>
            </label>
            <div className="flex items-center gap-2">
              {editingId && (
                <button
                  type="button"
                  onClick={() => {
                    setShowForm(false);
                    resetForm();
                  }}
                  className="px-3 py-2 text-xs rounded-md border border-subtle bg-elevated text-txtsecondary"
                >
                  Cancel
                </button>
              )}
              <button type="submit" className="px-4 py-2 text-xs font-medium rounded-md bg-ctabg text-ctatext">
                {editingId ? t("saveChanges") : "Encrypt & Save"}
              </button>
            </div>
          </div>
        </form>
      )}

      <div className="space-y-2.5">
        {providers.length === 0 ? (
          <div className="bg-surface border border-dashed border-subtle rounded-lg py-10 text-center text-xs text-txtsecondary">
            No cloud providers configured. SIYAJ will run 100% locally until a provider is added.
          </div>
        ) : (
          providers.map((p) => (
            <div key={p.id} className="bg-surface border border-subtle rounded-lg p-4 flex items-center justify-between gap-4 flex-wrap">
              <div className="space-y-1">
                <div className="flex items-center gap-2">
                  <Cloud size={14} strokeWidth={1.5} className="text-[#3B82F6]" />
                  <span className="text-sm font-medium text-txtprimary">{p.name}</span>
                  <span className="text-[10px] font-mono uppercase px-1.5 py-0.5 rounded border border-subtle bg-elevated text-txtsecondary">
                    {p.provider_type}
                  </span>
                  {p.is_default && (
                    <span className="text-[10px] font-mono px-1.5 py-0.5 rounded border border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981]">
                      DEFAULT
                    </span>
                  )}
                </div>
                <div className="text-[11px] font-mono text-txtmuted">
                  {p.model_name} · Key: {p.api_key_hint} · {p.base_url}
                </div>
                {p.last_test_status !== "untested" && (
                  <div className="inline-flex items-center gap-1.5 text-[11px] font-mono tabular-nums">
                    <CheckCircle2
                      size={12}
                      className={p.last_test_status === "ok" ? "text-[#10B981]" : "text-[#EF4444]"}
                    />
                    <span className={p.last_test_status === "ok" ? "text-[#10B981]" : "text-[#EF4444]"}>
                      {p.last_test_status.toUpperCase()} ({p.last_test_latency_ms}ms)
                    </span>
                  </div>
                )}
              </div>

              <div className="flex items-center gap-2">
                {!p.is_default && (
                  <button
                    type="button"
                    onClick={() => void handleSetDefault(p.id)}
                    className="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs rounded-md border border-subtle bg-inputbg text-txtsecondary hover:text-txtprimary hover:border-strong"
                    title={t("setDefaultProvider")}
                  >
                    <Star size={12} strokeWidth={1.5} />
                    <span>{t("setDefault")}</span>
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => startEdit(p)}
                  className="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs rounded-md border border-subtle bg-inputbg text-txtsecondary hover:text-txtprimary hover:border-strong"
                  title={t("editProvider")}
                >
                  <Pencil size={12} strokeWidth={1.5} />
                  <span>{t("editProvider")}</span>
                </button>
                <button
                  type="button"
                  disabled={testingId === p.id}
                  onClick={() => void handleTest(p.id)}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-md border border-subtle bg-elevated text-txtprimary hover:border-strong disabled:opacity-50"
                >
                  <Zap size={13} strokeWidth={1.5} />
                  <span>{testingId === p.id ? "Testing..." : t("testConnection")}</span>
                </button>
                <button
                  type="button"
                  onClick={() => void handleDelete(p.id)}
                  className="p-1.5 rounded border border-subtle text-txtmuted hover:text-[#EF4444]"
                >
                  <Trash2 size={13} strokeWidth={1.5} />
                </button>
              </div>
            </div>
          ))
        )}
      </div>
    </div>
  );
};
