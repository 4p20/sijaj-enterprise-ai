import React, { useState } from "react";
import { Check, Edit3, Mail, Send, X } from "lucide-react";
import { apiRequest, EmailDraftItem } from "../../lib/api";
import { useApp } from "../../store/appStore";

export const EmailDraftCard: React.FC<{
  draft: EmailDraftItem;
  onUpdated: (updated: EmailDraftItem) => void;
}> = ({ draft, onUpdated }) => {
  const { emailConfigured, setMode, refreshEmailSummary, notify, t } = useApp();
  const [editing, setEditing] = useState(false);
  const [toText, setToText] = useState(draft.to_addresses.join(", "));
  const [ccText, setCcText] = useState(draft.cc_addresses.join(", "));
  const [subject, setSubject] = useState(draft.subject);
  const [bodyText, setBodyText] = useState(draft.body_text);
  const [busy, setBusy] = useState(false);

  const isPending = draft.status === "pending_approval";
  const isSent = draft.status === "approved_sent";
  const isRejected = draft.status === "rejected";
  const isFailed = draft.status === "failed";

  const parseAddrs = (raw: string) =>
    raw
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);

  const handleApprove = async () => {
    setBusy(true);
    try {
      const updated = await apiRequest<EmailDraftItem>(`/api/v1/user/email/drafts/${draft.id}/approve`, {
        method: "POST",
        body: JSON.stringify({
          to_addresses: parseAddrs(toText),
          cc_addresses: parseAddrs(ccText),
          subject,
          body_text: bodyText,
        }),
      });
      onUpdated(updated);
      setEditing(false);
      await refreshEmailSummary();
      notify(`${t("emailSentLocked")} ✓`, "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Send failed", "error");
    } finally {
      setBusy(false);
    }
  };

  const handleSaveEdit = async () => {
    setBusy(true);
    try {
      const updated = await apiRequest<EmailDraftItem>(`/api/v1/user/email/drafts/${draft.id}/edit`, {
        method: "POST",
        body: JSON.stringify({
          to_addresses: parseAddrs(toText),
          cc_addresses: parseAddrs(ccText),
          subject,
          body_text: bodyText,
        }),
      });
      onUpdated(updated);
      setEditing(false);
      notify("Draft updated & logged", "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Save failed", "error");
    } finally {
      setBusy(false);
    }
  };

  const handleReject = async () => {
    setBusy(true);
    try {
      const updated = await apiRequest<EmailDraftItem>(`/api/v1/user/email/drafts/${draft.id}/reject`, {
        method: "POST",
      });
      onUpdated(updated);
      notify(t("emailRejectedLocked"), "default");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Reject failed", "error");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-3 rounded-lg border border-subtle bg-inputbg overflow-hidden">
      <div className="px-3 py-2 bg-elevated/70 border-b border-subtle flex items-center justify-between gap-2 flex-wrap">
        <span className="inline-flex items-center gap-1.5 text-[11px] font-mono text-txtprimary">
          <Mail size={13} strokeWidth={1.5} className="text-txtsecondary" />
          <span>{t("emailDraftHeader")}</span>
        </span>
        {isSent && (
          <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded border border-[#10B981]/30 bg-[rgba(16,185,129,0.10)] text-[#10B981] text-[10px] font-mono">
            <Check size={11} strokeWidth={1.5} />
            {t("emailSentLocked")} · {t("emailTrackingReplies")}
          </span>
        )}
        {isRejected && (
          <span className="px-2 py-0.5 rounded border border-subtle bg-surface text-txtmuted text-[10px] font-mono">
            {t("emailRejectedLocked")}
          </span>
        )}
        {isFailed && (
          <span className="px-2 py-0.5 rounded border border-[#EF4444]/30 bg-[rgba(239,68,68,0.10)] text-[#EF4444] text-[10px] font-mono">
            FAILED
          </span>
        )}
      </div>

      <div className="p-3 space-y-2 text-xs">
        <div className="grid grid-cols-1 gap-1.5">
          <div className="flex items-center gap-2">
            <span className="w-14 shrink-0 text-[11px] font-mono text-txtmuted">To:</span>
            {editing && isPending ? (
              <input
                value={toText}
                onChange={(e) => setToText(e.target.value)}
                className="flex-1 h-7 px-2 rounded border border-subtle bg-surface font-mono text-xs"
              />
            ) : (
              <span className="font-mono text-txtprimary">{toText}</span>
            )}
          </div>
          {(ccText || editing) && (
            <div className="flex items-center gap-2">
              <span className="w-14 shrink-0 text-[11px] font-mono text-txtmuted">CC:</span>
              {editing && isPending ? (
                <input
                  value={ccText}
                  onChange={(e) => setCcText(e.target.value)}
                  className="flex-1 h-7 px-2 rounded border border-subtle bg-surface font-mono text-xs"
                />
              ) : (
                <span className="font-mono text-txtsecondary">{ccText}</span>
              )}
            </div>
          )}
          <div className="flex items-center gap-2">
            <span className="w-14 shrink-0 text-[11px] font-mono text-txtmuted">Subject:</span>
            {editing && isPending ? (
              <input
                dir="auto"
                value={subject}
                onChange={(e) => setSubject(e.target.value)}
                className="flex-1 h-7 px-2 rounded border border-subtle bg-surface text-xs"
              />
            ) : (
              <span dir="auto" className="font-medium text-txtprimary">
                {subject}
              </span>
            )}
          </div>
        </div>

        <div className="pt-2 border-t border-subtle/60">
          {editing && isPending ? (
            <textarea
              dir="auto"
              rows={6}
              value={bodyText}
              onChange={(e) => setBodyText(e.target.value)}
              className="w-full p-2.5 rounded border border-subtle bg-surface text-xs leading-relaxed focus:outline-none focus:border-strong"
            />
          ) : (
            <pre dir="auto" className="whitespace-pre-wrap font-sans text-xs leading-relaxed text-txtsecondary">
              {bodyText}
            </pre>
          )}
        </div>

        {draft.error_message && (
          <div className="text-[11px] font-mono text-[#EF4444]">{draft.error_message}</div>
        )}

        {isPending && (
          <div className="pt-2 border-t border-subtle/60 flex items-center justify-between gap-2 flex-wrap">
            <div className="flex items-center gap-2 flex-wrap">
              {emailConfigured && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleApprove()}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-ctabg text-ctatext text-xs font-medium disabled:opacity-50"
                >
                  <Send size={12} strokeWidth={1.5} />
                  <span>{busy ? t("emailSending") : t("emailApproveSend")}</span>
                </button>
              )}
              {editing && (
                <button
                  type="button"
                  disabled={busy}
                  onClick={() => void handleSaveEdit()}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md border border-[#F59E0B]/40 bg-[rgba(245,158,11,0.12)] text-[#F59E0B] text-xs font-medium disabled:opacity-50"
                >
                  <Check size={12} strokeWidth={1.5} />
                  <span>Save Edit</span>
                </button>
              )}
              <button
                type="button"
                disabled={busy}
                onClick={() => setEditing((v) => !v)}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-md border border-subtle bg-surface text-xs text-txtsecondary hover:text-txtprimary"
              >
                <Edit3 size={12} strokeWidth={1.5} />
                <span>{editing ? t("emailCancelEdit") : t("emailEditDraft")}</span>
              </button>
              <button
                type="button"
                disabled={busy}
                onClick={() => void handleReject()}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-md border border-subtle text-xs text-txtmuted hover:text-[#EF4444]"
              >
                <X size={12} strokeWidth={1.5} />
                <span>{t("emailRejectDraft")}</span>
              </button>
            </div>
            {!emailConfigured && (
              <div className="flex items-center gap-2 flex-wrap">
                <span className="text-[11px] text-txtmuted">{t("emailConnectHint")}</span>
                <button
                  type="button"
                  onClick={() => setMode("email")}
                  className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-ctabg text-ctatext text-xs font-medium"
                >
                  <Mail size={12} strokeWidth={1.5} />
                  <span>{t("emailConnectFirst")}</span>
                </button>
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
};
