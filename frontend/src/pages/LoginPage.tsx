import React, { useState } from "react";
import { Languages, Lock } from "lucide-react";
import { apiRequest, UserPublic } from "../lib/api";
import { useApp } from "../store/appStore";
import { SiyajLogo } from "../components/ui/SiyajLogo";

export const LoginPage: React.FC = () => {
  const { t, lang, toggleLang, onAuthSuccess, setupStatus } = useApp();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    setSubmitting(true);
    try {
      const res = await apiRequest<{ access_token: string; user: UserPublic }>("/api/v1/auth/login", {
        method: "POST",
        body: JSON.stringify({ username, password }),
      });
      onAuthSuccess(res.access_token, res.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen bg-canvas flex flex-col items-center justify-center p-4 gap-3">
      <div className="w-full max-w-sm bg-surface border border-subtle rounded-lg p-6 space-y-6">
        <div className="flex items-center justify-between">
          <SiyajLogo size={28} label={t("brand")} />
          <button
            type="button"
            onClick={toggleLang}
            className="inline-flex items-center gap-1.5 px-2.5 py-1 text-xs rounded-md border border-subtle text-txtsecondary hover:text-txtprimary hover:bg-elevated"
          >
            <Languages size={13} strokeWidth={1.5} />
            <span>{lang === "en" ? "العربية" : "EN"}</span>
          </button>
        </div>

        <div className="space-y-1">
          <h1 className="text-lg font-semibold tracking-[-0.02em] text-txtprimary">{t("loginTitle")}</h1>
          <p className="text-xs text-txtsecondary">{t("loginDesc")}</p>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <label className="block text-xs text-txtsecondary">{t("username")}</label>
            <input
              required
              autoFocus
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="w-full px-3 py-2 text-sm rounded-md bg-inputbg border border-subtle text-txtprimary focus:outline-none focus:border-strong font-mono"
            />
          </div>

          <div className="space-y-1.5">
            <label className="block text-xs text-txtsecondary">{t("password")}</label>
            <input
              type="password"
              required
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full px-3 py-2 text-sm rounded-md bg-inputbg border border-subtle text-txtprimary focus:outline-none focus:border-strong"
            />
          </div>

          {error && (
            <div className="text-xs text-[#EF4444] bg-[rgba(239,68,68,0.10)] border border-[#EF4444]/30 rounded-md px-3 py-2">
              {error}
            </div>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="w-full inline-flex items-center justify-center gap-2 py-2.5 text-sm font-medium rounded-md bg-ctabg text-ctatext hover:opacity-90 disabled:opacity-50"
          >
            <Lock size={14} strokeWidth={1.5} />
            <span>{submitting ? t("signingIn") : t("signIn")}</span>
          </button>
        </form>
      </div>
      <div className="text-[10px] font-mono tabular-nums text-txtmuted">
        SIYAJ v{setupStatus?.version || "2.0.0"} · Zero-Trust Enterprise AI
      </div>
    </div>
  );
};
