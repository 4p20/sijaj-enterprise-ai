import React from "react";
import {
  Command,
  GitCompare,
  History,
  Languages,
  Layers,
  Mail,
  MessageSquare,
  Moon,
  Settings,
  Sun,
} from "lucide-react";
import { AppMode, useApp } from "../../store/appStore";
import { SiyajLogo } from "../ui/SiyajLogo";

export const WorkspaceNavHeader: React.FC<{
  rightSlot?: React.ReactNode;
}> = ({ rightSlot }) => {
  const {
    mode,
    setMode,
    user,
    lang,
    theme,
    toggleLang,
    toggleTheme,
    setCmdOpen,
    unreadEmailReplies,
    setupStatus,
    t,
  } = useApp();

  const items: Array<{ id: AppMode; label: string; icon: React.ReactNode }> = [
    { id: "chat", label: t("navChat"), icon: <MessageSquare size={13} strokeWidth={1.5} /> },
    { id: "war_room", label: t("navWarRoom"), icon: <Layers size={13} strokeWidth={1.5} /> },
    { id: "radar", label: t("navRadar"), icon: <GitCompare size={13} strokeWidth={1.5} /> },
    { id: "audit_replay", label: t("navAuditReplay"), icon: <History size={13} strokeWidth={1.5} /> },
  ];

  return (
    <header className="h-12 shrink-0 border-b border-subtle bg-canvas px-4 flex items-center justify-between gap-3">
      <div className="flex items-center gap-4 min-w-0">
        <button
          type="button"
          onClick={() => setMode("chat")}
          className="inline-flex items-center gap-2 shrink-0 hover:opacity-90"
        >
          <SiyajLogo size={20} label={t("brand")} />
          <span className="text-[10px] font-mono tabular-nums px-1.5 py-0.5 rounded border border-subtle bg-surface text-txtmuted">
            v{setupStatus?.version || "2.0.0"}
          </span>
        </button>

        <nav className="flex items-center gap-0.5 rounded-md border border-subtle bg-surface p-0.5 overflow-x-auto">
          {items.map((item) => {
            const active = mode === item.id;
            return (
              <button
                key={item.id}
                type="button"
                onClick={() => setMode(item.id)}
                className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded text-xs whitespace-nowrap transition-colors ${
                  active
                    ? "bg-elevated text-txtprimary font-medium border border-subtle"
                    : "text-txtsecondary hover:text-txtprimary border border-transparent"
                }`}
              >
                <span className={active ? "text-txtprimary" : "text-txtmuted"}>{item.icon}</span>
                <span>{item.label}</span>
              </button>
            );
          })}
        </nav>
      </div>

      <div className="flex items-center gap-1.5 shrink-0">
        {rightSlot}
        <button
          type="button"
          onClick={() => setMode("email")}
          className="inline-flex items-center gap-1.5 px-2 py-1 rounded-md border border-subtle bg-surface text-[11px] text-txtsecondary hover:text-txtprimary"
          title={t("myEmail")}
        >
          <Mail size={13} strokeWidth={1.5} />
          {unreadEmailReplies > 0 && (
            <span className="font-mono tabular-nums text-[10px] text-[#10B981]">{unreadEmailReplies}</span>
          )}
        </button>
        {user?.role === "admin" && (
          <button
            type="button"
            onClick={() => setMode("admin")}
            className="inline-flex items-center gap-1.5 px-2 py-1 rounded-md border border-subtle bg-surface text-[11px] text-txtsecondary hover:text-txtprimary"
            title={t("adminConsole")}
          >
            <Settings size={13} strokeWidth={1.5} />
          </button>
        )}
        <button
          type="button"
          onClick={toggleLang}
          className="inline-flex items-center gap-1 px-2 py-1 rounded-md border border-subtle bg-surface text-[11px] font-mono text-txtsecondary hover:text-txtprimary"
        >
          <Languages size={12} strokeWidth={1.5} />
          <span>{lang === "en" ? "AR" : "EN"}</span>
        </button>
        <button
          type="button"
          onClick={toggleTheme}
          className="p-1.5 rounded-md border border-subtle bg-surface text-txtsecondary hover:text-txtprimary"
          aria-label="Toggle theme"
        >
          {theme === "dark" ? <Sun size={13} strokeWidth={1.5} /> : <Moon size={13} strokeWidth={1.5} />}
        </button>
        <button
          type="button"
          onClick={() => setCmdOpen(true)}
          className="hidden sm:inline-flex items-center gap-1 px-2 py-1 rounded-md border border-subtle bg-surface text-[11px] font-mono text-txtmuted hover:text-txtprimary"
        >
          <Command size={11} strokeWidth={1.5} />
          <span>Ctrl+K</span>
        </button>
      </div>
    </header>
  );
};
