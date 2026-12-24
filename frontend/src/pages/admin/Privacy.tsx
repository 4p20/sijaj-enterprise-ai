import React, { useEffect, useState } from "react";
import { Eye, Play, Plus, Save, Shield, ShieldAlert, X } from "lucide-react";
import { apiRequest, Policies, RouteDecision } from "../../lib/api";
import { useApp } from "../../store/appStore";
import { routeSignalStyle } from "../../lib/utils";

interface DryRunResponse {
  route_decision: RouteDecision;
  masked_outbound: string;
  rehydrated_output: string;
  pii_counts: Record<string, number>;
  scaling_applied: boolean;
  scaled_count: number;
  leaks_detected: number;
}

const DEFAULT_SAMPLE = `عقد توريد مع شركة النخبة للتقنية (سجل تجاري: 1010456789)
الهوية الوطنية للمفوض: 1098765432 | الجوال: +966 55 123 4567
الآيبان: SA03 8000 0000 6080 1016 7519 | الرقم الضريبي: 310123456700003
قيمة العقد السري لعام 2025 تبلغ 1,250,000 ريال سعودي بنسبة هامش ربح 18.5%.

Quarter,Year,Units,Revenue_SAR,Cost_SAR
Q1,2025,120,450000,280000
Q2,2025,145,520000,310000`;

export const AdminPrivacy: React.FC = () => {
  const { t, notify } = useApp();
  const [policies, setPolicies] = useState<Policies | null>(null);
  const [newKw, setNewKw] = useState("");
  const [saving, setSaving] = useState(false);

  // Sandbox state
  const [sampleText, setSampleText] = useState(DEFAULT_SAMPLE);
  const [dryRunResult, setDryRunResult] = useState<DryRunResponse | null>(null);
  const [runningDry, setRunningDry] = useState(false);

  useEffect(() => {
    apiRequest<Policies>("/api/v1/admin/policies")
      .then(setPolicies)
      .catch((err) => notify(err instanceof Error ? err.message : "Failed to load policies", "error"));
  }, [notify]);

  const handleSave = async () => {
    if (!policies) return;
    setSaving(true);
    try {
      const updated = await apiRequest<Policies>("/api/v1/admin/policies", {
        method: "PUT",
        body: JSON.stringify(policies),
      });
      setPolicies(updated);
      notify("Privacy policies saved", "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Save failed", "error");
    } finally {
      setSaving(false);
    }
  };

  const handleDryRun = async () => {
    setRunningDry(true);
    try {
      const res = await apiRequest<DryRunResponse>("/api/v1/admin/privacy/dry-run", {
        method: "POST",
        body: JSON.stringify({ text: sampleText, force_local: false }),
      });
      setDryRunResult(res);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Dry-run failed", "error");
    } finally {
      setRunningDry(false);
    }
  };

  const addKeyword = () => {
    if (!policies || !newKw.trim()) return;
    const kw = newKw.trim();
    if (!policies.custom_keywords.includes(kw)) {
      setPolicies({ ...policies, custom_keywords: [...policies.custom_keywords, kw] });
    }
    setNewKw("");
  };

  if (!policies) {
    return <div className="text-xs font-mono text-txtmuted p-4">Loading privacy engine policies...</div>;
  }

  const piiLabels: Array<[string, string]> = [
    ["sa_id", "Saudi National ID / Iqama ([ID_n])"],
    ["iban", "Saudi IBAN SA.. ([IBAN_n])"],
    ["vat", "Saudi VAT 15-Digit ([VAT_n])"],
    ["cr", "Saudi Commercial Reg ([CR_n])"],
    ["phone", "Saudi Phones +966/05 ([PHONE_n])"],
    ["email", "Email Addresses ([EMAIL_n])"],
    ["org", "Arabic & EN Companies ([ORG_n])"],
    ["person", "Labeled Person Names ([PERSON_n])"],
    ["custom_terms", "Custom Confidential Terms ([TERM_n])"],
    ["financial_scaling", "Financial Linear Scaling ([AMT:...])"],
  ];

  const sig = dryRunResult ? routeSignalStyle(dryRunResult.route_decision.route_path) : null;

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-lg font-semibold tracking-[-0.02em] text-txtprimary">{t("privacyPolicies")}</h1>
          <p className="text-xs text-txtsecondary">Zero-trust 3-path routing, Saudi PII tokenization, and reversible linear scaling</p>
        </div>
        <button
          type="button"
          disabled={saving}
          onClick={() => void handleSave()}
          className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium rounded-md bg-ctabg text-ctatext hover:opacity-90 disabled:opacity-50"
        >
          <Save size={13} strokeWidth={1.5} />
          <span>{t("savePolicies")}</span>
        </button>
      </div>

      {/* Air-Gap Killswitch */}
      <div
        className={`p-4 rounded-lg border flex items-center justify-between gap-4 ${
          policies.global_airgap
            ? "border-[#10B981]/50 bg-[rgba(16,185,129,0.08)]"
            : "border-subtle bg-surface"
        }`}
      >
        <div className="space-y-1">
          <div className="flex items-center gap-2 text-sm font-medium text-txtprimary">
            <ShieldAlert size={16} strokeWidth={1.5} className={policies.global_airgap ? "text-[#10B981]" : "text-txtmuted"} />
            <span>{t("globalAirgap")}</span>
          </div>
          <p className="text-xs text-txtsecondary">{t("globalAirgapDesc")}</p>
        </div>
        <input
          type="checkbox"
          checked={policies.global_airgap}
          onChange={(e) => setPolicies({ ...policies, global_airgap: e.target.checked })}
          className="w-4 h-4 accent-[#10B981]"
        />
      </div>

      {/* Admin-only Debug Outbound Payload Toggle (OFF by default) */}
      <div className="p-4 rounded-lg border border-subtle bg-surface flex items-center justify-between gap-4">
        <div className="space-y-1">
          <div className="flex items-center gap-2 text-sm font-medium text-txtprimary">
            <Eye size={16} strokeWidth={1.5} className={policies.debug_outbound_payload ? "text-txtprimary" : "text-txtmuted"} />
            <span>{t("debugOutboundTitle")}</span>
            <span className="px-1.5 py-0.5 rounded border border-subtle bg-elevated font-mono text-[10px] text-txtsecondary">
              ADMIN ONLY
            </span>
          </div>
          <p className="text-xs text-txtsecondary">{t("debugOutboundDesc")}</p>
        </div>
        <input
          type="checkbox"
          checked={Boolean(policies.debug_outbound_payload)}
          onChange={(e) => setPolicies({ ...policies, debug_outbound_payload: e.target.checked })}
          className="w-4 h-4 accent-[#FAFAFA]"
        />
      </div>

      {/* Routing & Thresholds */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="bg-surface border border-subtle rounded-lg p-4 space-y-4">
          <h2 className="text-xs font-mono uppercase text-txtmuted">Routing Thresholds</h2>
          <label className="flex items-center justify-between text-xs">
            <span>{t("allowDirectCloud")}</span>
            <input
              type="checkbox"
              checked={policies.allow_direct_cloud}
              onChange={(e) => setPolicies({ ...policies, allow_direct_cloud: e.target.checked })}
            />
          </label>
          <label className="flex items-center justify-between text-xs">
            <span>{t("allowMaskedCloud")}</span>
            <input
              type="checkbox"
              checked={policies.allow_masked_cloud_proxy}
              onChange={(e) => setPolicies({ ...policies, allow_masked_cloud_proxy: e.target.checked })}
            />
          </label>

          <div className="space-y-1.5">
            <div className="flex justify-between text-xs">
              <span>{t("localTokenThreshold")}</span>
              <span className="font-mono tabular-nums text-txtprimary">{policies.local_token_threshold} tok</span>
            </div>
            <input
              type="range"
              min={500}
              max={16000}
              step={250}
              value={policies.local_token_threshold}
              onChange={(e) => setPolicies({ ...policies, local_token_threshold: Number(e.target.value) })}
              className="w-full"
            />
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1">
              <label className="text-[11px] text-txtsecondary">{t("idleThreshold")}</label>
              <input
                type="number"
                min={5}
                max={3600}
                value={policies.idle_threshold_seconds}
                onChange={(e) => setPolicies({ ...policies, idle_threshold_seconds: Number(e.target.value) })}
                className="w-full px-2.5 py-1.5 text-xs font-mono rounded bg-inputbg border border-subtle"
              />
            </div>
            <div className="space-y-1">
              <label className="text-[11px] text-txtsecondary">{t("autoUnloadMinutes")}</label>
              <input
                type="number"
                min={1}
                max={240}
                value={policies.auto_unload_minutes}
                onChange={(e) => setPolicies({ ...policies, auto_unload_minutes: Number(e.target.value) })}
                className="w-full px-2.5 py-1.5 text-xs font-mono rounded bg-inputbg border border-subtle"
              />
            </div>
          </div>
        </div>

        {/* Saudi PII Rules & Custom Keywords */}
        <div className="bg-surface border border-subtle rounded-lg p-4 space-y-4">
          <h2 className="text-xs font-mono uppercase text-txtmuted">{t("saudiPiiRules")}</h2>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
            {piiLabels.map(([key, label]) => (
              <label key={key} className="flex items-center gap-2 text-xs text-txtsecondary cursor-pointer">
                <input
                  type="checkbox"
                  checked={policies.pii_rules[key] !== false}
                  onChange={(e) =>
                    setPolicies({
                      ...policies,
                      pii_rules: { ...policies.pii_rules, [key]: e.target.checked },
                    })
                  }
                />
                <span className="truncate">{label}</span>
              </label>
            ))}
          </div>

          <div className="pt-2 border-t border-subtle space-y-2">
            <div className="text-xs text-txtsecondary">{t("customKeywords")}</div>
            <div className="flex flex-wrap gap-1.5">
              {policies.custom_keywords.map((kw) => (
                <span
                  key={kw}
                  className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-subtle bg-elevated text-xs"
                >
                  <span>{kw}</span>
                  <button
                    type="button"
                    onClick={() =>
                      setPolicies({
                        ...policies,
                        custom_keywords: policies.custom_keywords.filter((k) => k !== kw),
                      })
                    }
                    className="text-txtmuted hover:text-[#EF4444]"
                  >
                    <X size={11} />
                  </button>
                </span>
              ))}
            </div>
            <div className="flex gap-2">
              <input
                value={newKw}
                onChange={(e) => setNewKw(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    addKeyword();
                  }
                }}
                placeholder={t("addKeyword")}
                className="flex-1 px-2.5 py-1.5 text-xs rounded bg-inputbg border border-subtle"
              />
              <button
                type="button"
                onClick={addKeyword}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs rounded border border-subtle bg-elevated"
              >
                <Plus size={12} />
                Add
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* 3-Panel Live Dry-Run Sandbox */}
      <div className="bg-surface border border-subtle rounded-lg p-4 space-y-4">
        <div className="flex items-center justify-between flex-wrap gap-3">
          <div>
            <div className="flex items-center gap-2 text-sm font-medium text-txtprimary">
              <Shield size={15} strokeWidth={1.5} className="text-[#F59E0B]" />
              <span>{t("dryRunTitle")}</span>
            </div>
            <p className="text-xs text-txtsecondary">{t("dryRunDesc")}</p>
          </div>
          <button
            type="button"
            disabled={runningDry}
            onClick={() => void handleDryRun()}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 text-xs font-medium rounded-md bg-ctabg text-ctatext"
          >
            <Play size={13} strokeWidth={1.5} />
            <span>{runningDry ? "Running..." : t("runDryRun")}</span>
          </button>
        </div>

        {dryRunResult && sig && (
          <div className="flex flex-wrap items-center gap-2 text-[11px] font-mono tabular-nums">
            <span className={`px-2 py-0.5 rounded border ${sig.badge}`}>{t(sig.labelKey)}</span>
            <span
              className={`px-2 py-0.5 rounded border ${
                dryRunResult.leaks_detected === 0
                  ? "text-[#10B981] border-[#10B981]/30 bg-[rgba(16,185,129,0.10)]"
                  : "text-[#EF4444] border-[#EF4444]/30 bg-[rgba(239,68,68,0.10)]"
              }`}
            >
              {dryRunResult.leaks_detected === 0 ? "0 Raw Leaks Verified" : "LEAK DETECTED — ABORTED"}
            </span>
            {Object.entries(dryRunResult.pii_counts).map(([k, v]) => (
              <span key={k} className="px-2 py-0.5 rounded border border-subtle bg-elevated text-txtsecondary">
                {k}: {v}
              </span>
            ))}
          </div>
        )}

        <div className="grid grid-cols-1 lg:grid-cols-3 gap-3">
          <div className="space-y-1.5">
            <div className="text-[11px] font-mono text-txtmuted">{t("panelOriginal")}</div>
            <textarea
              rows={10}
              value={sampleText}
              onChange={(e) => setSampleText(e.target.value)}
              className="w-full p-3 text-xs font-mono rounded-md bg-inputbg border border-subtle text-txtprimary focus:outline-none focus:border-strong"
            />
          </div>
          <div className="space-y-1.5">
            <div className="text-[11px] font-mono text-[#F59E0B]">{t("panelMasked")}</div>
            <pre className="h-[226px] overflow-auto p-3 text-xs font-mono rounded-md bg-inputbg border border-subtle text-txtsecondary whitespace-pre-wrap">
              {dryRunResult?.masked_outbound || "Click 'Run Privacy Dry-Run' to inspect masked & scaled outbound payload."}
            </pre>
          </div>
          <div className="space-y-1.5">
            <div className="text-[11px] font-mono text-[#10B981]">{t("panelRehydrated")}</div>
            <pre className="h-[226px] overflow-auto p-3 text-xs font-mono rounded-md bg-inputbg border border-subtle text-txtprimary whitespace-pre-wrap">
              {dryRunResult?.rehydrated_output || "Exact lossless re-hydrated output will render here."}
            </pre>
          </div>
        </div>
      </div>
    </div>
  );
};
