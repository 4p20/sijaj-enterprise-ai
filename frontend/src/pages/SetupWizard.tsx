import React, { useState } from "react";
import { Languages, ShieldCheck } from "lucide-react";
import { apiRequest, UserPublic } from "../lib/api";
import { useApp } from "../store/appStore";
import { SiyajLogo } from "../components/ui/SiyajLogo";

export const SetupWizard: React.FC = () => {
  const { t, lang, toggleLang, onAuthSuccess, notify } = useApp();
  const [username, setUsername] = useState("admin");
  const [displayName, setDisplayName] = useState("SIYAJ Administrator");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError("");
    if (password.length < 8) {
      setError(lang === "ar" ? "كلمة المرور يجب أن تكون 8 أحرف على الأقل." : "Password must be at least 8 characters.");
      return;
    }
    setSubmitting(true);
    try {
      const res = await apiRequest<{ access_token: string; user: UserPublic }>("/api/v1/auth/setup", {
        method: "POST",
        body: JSON.stringify({ username, display_name: displayName, password }),
      });
      notify(lang === "ar" ? "تم إنشاء حساب المسؤول بنجاح" : "Root administrator initialized", "success");
      onAuthSuccess(res.access_token, res.user);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Setup failed");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-h-screen bg-canvas flex flex-col items-center justify-center p-4">
      <div className="w-full max-w-md bg-surface border border-subtle rounded-lg p-6 space-y-6">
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

        <div className="space-y-1.5">
          <div className="inline-flex items-center gap-1.5 text-[11px] font-mono text-[#10B981] bg-[rgba(16,185,129,0.10)] border border-[#10B981]/30 px-2 py-0.5 rounded">
            <ShieldCheck size={12} strokeWidth={1.5} />
            <span>FIRST-RUN CONTROL PLANE SETUP</span>
          </div>
          <h1 className="text-lg font-semibold tracking-[-0.02em] text-txtprimary">{t("setupTitle")}</h1>
          <p className="text-xs text-txtsecondary leading-relaxed">{t("setupDesc")}</p>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="space-y-1.5">
            <label className="block text-xs text-txtsecondary">{t("username")}</label>
            <input
              required
              value={username}
              onChange={(e) => setUsername(e.target.value)}
              className="w-full px-3 py-2 text-sm rounded-md bg-inputbg border border-subtle text-txtprimary focus:outline-none focus:border-strong font-mono"
            />
          </div>

          <div className="space-y-1.5">
            <label className="block text-xs text-txtsecondary">{t("displayName")}</label>
            <input
              required
              value={displayName}
              onChange={(e) => setDisplayName(e.target.value)}
              className="w-full px-3 py-2 text-sm rounded-md bg-inputbg border border-subtle text-txtprimary focus:outline-none focus:border-strong"
            />
          </div>

          <div className="space-y-1.5">
            <label className="block text-xs text-txtsecondary">{t("password")}</label>
            <input
              type="password"
              required
              minLength={8}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="••••••••••••"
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
            className="w-full py-2.5 text-sm font-medium rounded-md bg-ctabg text-ctatext hover:opacity-90 disabled:opacity-50 transition-opacity"
          >
            {submitting ? t("signingIn") : t("createAdmin")}
          </button>
        </form>
      </div>
    </div>
  );
};
