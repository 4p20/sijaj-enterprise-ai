import React from "react";
import {
  Activity,
  ArrowLeft,
  BookOpen,
  Cloud,
  Command,
  Cpu,
  FileText,
  Languages,
  LogOut,
  Moon,
  Server,
  Shield,
  Sun,
} from "lucide-react";
import { AdminSection, useApp } from "../../store/appStore";
import { SiyajLogo } from "../ui/SiyajLogo";
import { AdminOverview } from "../../pages/admin/Overview";
import { AdminFleet } from "../../pages/admin/Fleet";
import { AdminModels } from "../../pages/admin/Models";
import { AdminKnowledgeBase } from "../../pages/admin/KnowledgeBase";
import { AdminPrivacy } from "../../pages/admin/Privacy";
import { AdminProviders } from "../../pages/admin/Providers";
import { AdminAuditLogs } from "../../pages/admin/AuditLogs";

export const AdminLayout: React.FC = () => {
  const {
    adminSection,
    setAdminSection,
    setMode,
    toggleLang,
    toggleTheme,
    setCmdOpen,
    lang,
    theme,
    logout,
    user,
    t,
  } = useApp();

  const navItems: Array<{ id: AdminSection; label: string; icon: React.ReactNode }> = [
    { id: "overview", label: t("navOverview"), icon: <Activity size={15} strokeWidth={1.5} /> },
    { id: "fleet", label: t("navFleet"), icon: <Server size={15} strokeWidth={1.5} /> },
    { id: "models", label: t("navModels"), icon: <Cpu size={15} strokeWidth={1.5} /> },
    { id: "knowledge", label: t("navKnowledge"), icon: <BookOpen size={15} strokeWidth={1.5} /> },
    { id: "privacy", label: t("navPrivacy"), icon: <Shield size={15} strokeWidth={1.5} /> },
    { id: "providers", label: t("navProviders"), icon: <Cloud size={15} strokeWidth={1.5} /> },
    { id: "audit", label: t("navAudit"), icon: <FileText size={15} strokeWidth={1.5} /> },
  ];

  const renderSection = () => {
    switch (adminSection) {
      case "overview":
        return <AdminOverview />;
      case "fleet":
        return <AdminFleet />;
      case "models":
        return <AdminModels />;
      case "knowledge":
        return <AdminKnowledgeBase />;
      case "privacy":
        return <AdminPrivacy />;
      case "providers":
        return <AdminProviders />;
      case "audit":
        return <AdminAuditLogs />;
    }
  };

  return (
    <div className="h-screen flex bg-canvas text-txtprimary overflow-hidden">
      <aside className="w-[240px] shrink-0 bg-surface border-e border-subtle flex flex-col">
        <div className="h-12 px-3 flex items-center justify-between border-b border-subtle">
          <SiyajLogo size={22} label={t("brand")} />
          <span className="text-[10px] font-mono uppercase px-1.5 py-0.5 rounded border border-subtle bg-elevated text-txtsecondary">
            ADMIN
          </span>
        </div>

        <div className="p-2.5 border-b border-subtle">
          <button
            type="button"
            onClick={() => setMode("chat")}
            className="w-full inline-flex items-center gap-2 px-2.5 py-1.5 text-xs rounded-md border border-subtle bg-inputbg text-txtsecondary hover:text-txtprimary hover:border-strong"
          >
            <ArrowLeft size={13} strokeWidth={1.5} />
            <span>{t("backToChat")}</span>
          </button>
        </div>

        <nav className="flex-1 overflow-y-auto p-2 space-y-0.5">
          {navItems.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => setAdminSection(item.id)}
              className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-md text-xs transition-colors ${
                adminSection === item.id
                  ? "bg-elevated text-txtprimary border border-subtle font-medium"
                  : "text-txtsecondary hover:text-txtprimary hover:bg-elevated/50 border border-transparent"
              }`}
            >
              <span className={adminSection === item.id ? "text-txtprimary" : "text-txtmuted"}>{item.icon}</span>
              <span>{item.label}</span>
            </button>
          ))}
        </nav>

        <div className="p-2.5 border-t border-subtle space-y-2">
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={toggleLang}
              className="flex-1 inline-flex items-center justify-center gap-1.5 py-1.5 text-[11px] rounded-md border border-subtle text-txtsecondary hover:text-txtprimary hover:bg-elevated"
            >
              <Languages size={13} strokeWidth={1.5} />
              <span>{lang === "en" ? "العربية" : "EN"}</span>
            </button>
            <button
              type="button"
              onClick={toggleTheme}
              className="flex-1 inline-flex items-center justify-center gap-1.5 py-1.5 text-[11px] rounded-md border border-subtle text-txtsecondary hover:text-txtprimary hover:bg-elevated"
            >
              {theme === "dark" ? <Sun size={13} strokeWidth={1.5} /> : <Moon size={13} strokeWidth={1.5} />}
              <span>{theme === "dark" ? t("lightMode") : t("darkMode")}</span>
            </button>
          </div>
          <div className="flex items-center justify-between px-1 text-xs">
            <span className="truncate text-txtsecondary">{user?.display_name}</span>
            <button
              type="button"
              onClick={logout}
              className="p-1.5 rounded text-txtmuted hover:text-[#EF4444]"
              title={t("logout")}
            >
              <LogOut size={14} strokeWidth={1.5} />
            </button>
          </div>
        </div>
      </aside>

      <div className="flex-1 flex flex-col min-w-0">
        <header className="h-12 shrink-0 border-b border-subtle bg-canvas px-5 flex items-center justify-between">
          <div className="text-xs font-mono text-txtmuted uppercase tracking-wider">
            SIYAJ CONTROL PLANE / {adminSection}
          </div>
          <button
            type="button"
            onClick={() => setCmdOpen(true)}
            className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-md border border-subtle bg-surface text-[11px] font-mono text-txtmuted hover:text-txtprimary"
          >
            <Command size={11} strokeWidth={1.5} />
            <span>Ctrl+K</span>
          </button>
        </header>

        <main className="flex-1 overflow-y-auto p-6">
          <div className="max-w-6xl mx-auto">{renderSection()}</div>
        </main>
      </div>
    </div>
  );
};
