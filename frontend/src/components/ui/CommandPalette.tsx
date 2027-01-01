import React, { useMemo, useState } from "react";
import {
  Activity,
  Cloud,
  Cpu,
  FileText,
  GitCompare,
  History,
  Languages,
  Layers,
  MessageSquare,
  Moon,
  Search,
  Server,
  Shield,
  Sun,
  Wifi,
} from "lucide-react";
import { AdminSection, useApp } from "../../store/appStore";

export const CommandPalette: React.FC = () => {
  const { cmdOpen, setCmdOpen, user, setMode, setAdminSection, toggleLang, toggleTheme, theme, t } = useApp();
  const [query, setQuery] = useState("");

  const actions = useMemo(() => {
    const items: Array<{ id: string; label: string; icon: React.ReactNode; run: () => void }> = [
      {
        id: "chat",
        label: t("backToChat"),
        icon: <MessageSquare size={15} strokeWidth={1.5} />,
        run: () => setMode("chat"),
      },
      {
        id: "war_room",
        label: t("navWarRoom"),
        icon: <Layers size={15} strokeWidth={1.5} />,
        run: () => setMode("war_room"),
      },
      {
        id: "radar",
        label: t("navRadar"),
        icon: <GitCompare size={15} strokeWidth={1.5} />,
        run: () => setMode("radar"),
      },
      {
        id: "audit_replay",
        label: t("navAuditReplay"),
        icon: <History size={15} strokeWidth={1.5} />,
        run: () => setMode("audit_replay"),
      },
      {
        id: "models",
        label: t("localModels"),
        icon: <Cpu size={15} strokeWidth={1.5} />,
        run: () => setMode("models"),
      },
      {
        id: "connect",
        label: t("connectDevices"),
        icon: <Wifi size={15} strokeWidth={1.5} />,
        run: () => setMode("connect"),
      },
      {
        id: "lang",
        label: "Toggle Arabic / English",
        icon: <Languages size={15} strokeWidth={1.5} />,
        run: () => toggleLang(),
      },
      {
        id: "theme",
        label: theme === "dark" ? t("lightMode") : t("darkMode"),
        icon: theme === "dark" ? <Sun size={15} strokeWidth={1.5} /> : <Moon size={15} strokeWidth={1.5} />,
        run: () => toggleTheme(),
      },
    ];

    if (user?.role === "admin") {
      const adminItems: Array<{ sec: AdminSection; label: string; icon: React.ReactNode }> = [
        { sec: "overview", label: `${t("adminConsole")} — ${t("navOverview")}`, icon: <Activity size={15} strokeWidth={1.5} /> },
        { sec: "fleet", label: `${t("adminConsole")} — ${t("navFleet")}`, icon: <Server size={15} strokeWidth={1.5} /> },
        { sec: "models", label: `${t("adminConsole")} — ${t("navModels")}`, icon: <Cpu size={15} strokeWidth={1.5} /> },
        { sec: "knowledge", label: `${t("adminConsole")} — ${t("navKnowledge")}`, icon: <FileText size={15} strokeWidth={1.5} /> },
        { sec: "privacy", label: `${t("adminConsole")} — ${t("navPrivacy")}`, icon: <Shield size={15} strokeWidth={1.5} /> },
        { sec: "providers", label: `${t("adminConsole")} — ${t("navProviders")}`, icon: <Cloud size={15} strokeWidth={1.5} /> },
        { sec: "audit", label: `${t("adminConsole")} — ${t("navAudit")}`, icon: <FileText size={15} strokeWidth={1.5} /> },
      ];
      for (const ai of adminItems) {
        items.push({
          id: `admin-${ai.sec}`,
          label: ai.label,
          icon: ai.icon,
          run: () => {
            setAdminSection(ai.sec);
            setMode("admin");
          },
        });
      }
    }
    return items;
  }, [user, t, setMode, setAdminSection, toggleLang, toggleTheme, theme]);

  if (!cmdOpen) return null;

  const filtered = actions.filter((a) => a.label.toLowerCase().includes(query.trim().toLowerCase()));

  return (
    <div
      className="fixed inset-0 z-50 bg-black/60 flex items-start justify-center pt-24 px-4"
      onClick={() => setCmdOpen(false)}
    >
      <div
        className="w-full max-w-lg bg-surface border border-strong rounded-lg overflow-hidden"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-2.5 px-3.5 py-3 border-b border-subtle">
          <Search size={15} strokeWidth={1.5} className="text-txtmuted shrink-0" />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder={t("commandPalettePlaceholder")}
            className="w-full bg-transparent text-sm text-txtprimary placeholder:text-txtmuted focus:outline-none"
          />
          <kbd className="text-[10px] font-mono text-txtmuted border border-subtle rounded px-1.5 py-0.5">ESC</kbd>
        </div>
        <div className="max-h-72 overflow-y-auto p-1.5">
          {filtered.map((item) => (
            <button
              key={item.id}
              onClick={() => {
                item.run();
                setCmdOpen(false);
                setQuery("");
              }}
              className="w-full flex items-center gap-3 px-3 py-2 rounded-md text-xs text-txtsecondary hover:text-txtprimary hover:bg-elevated text-start"
            >
              <span className="text-txtmuted">{item.icon}</span>
              <span>{item.label}</span>
            </button>
          ))}
        </div>
      </div>
    </div>
  );
};
