import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import {
  apiRequest,
  getStoredToken,
  setStoredToken,
  SetupStatus,
  TelemetrySnapshot,
  UserPublic,
} from "../lib/api";
import { Lang, TranslationKey, translations } from "../lib/i18n";

export type AdminSection = "overview" | "fleet" | "models" | "knowledge" | "privacy" | "providers" | "audit";
export type AppMode = "chat" | "war_room" | "radar" | "audit_replay" | "models" | "connect" | "email" | "admin";

export interface ToastItem {
  id: string;
  message: string;
  tone: "default" | "success" | "warn" | "error";
}

interface AppContextValue {
  loading: boolean;
  setupStatus: SetupStatus | null;
  user: UserPublic | null;
  lang: Lang;
  theme: "dark" | "light";
  mode: AppMode;
  adminSection: AdminSection;
  telemetry: TelemetrySnapshot | null;
  selectedModel: string;
  selectedNodeId: string;
  unreadEmailReplies: number;
  emailConfigured: boolean;
  pendingChatPrompt: string;
  setPendingChatPrompt: (p: string) => void;
  refreshEmailSummary: () => Promise<void>;
  setSelectedModel: (slug: string) => void;
  setSelectedNodeId: (nodeId: string) => void;
  toasts: ToastItem[];
  cmdOpen: boolean;
  setCmdOpen: (open: boolean) => void;
  setMode: (mode: AppMode) => void;
  setAdminSection: (sec: AdminSection) => void;
  toggleLang: () => void;
  toggleTheme: () => void;
  t: (key: TranslationKey) => string;
  notify: (message: string, tone?: ToastItem["tone"]) => void;
  dismissToast: (id: string) => void;
  onAuthSuccess: (token: string, user: UserPublic) => void;
  logout: () => void;
  refreshAuth: () => Promise<void>;
}

const AppContext = createContext<AppContextValue | null>(null);

export const AppProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [loading, setLoading] = useState(true);
  const [setupStatus, setSetupStatus] = useState<SetupStatus | null>(null);
  const [user, setUser] = useState<UserPublic | null>(null);
  const [lang, setLang] = useState<Lang>(() => (localStorage.getItem("sijaj_lang") as Lang) || "en");
  const [theme, setTheme] = useState<"dark" | "light">(
    () => (localStorage.getItem("sijaj_theme") as "dark" | "light") || "dark"
  );
  const [mode, setMode] = useState<AppMode>("chat");
  const [adminSection, setAdminSection] = useState<AdminSection>("overview");
  const [telemetry, setTelemetry] = useState<TelemetrySnapshot | null>(null);
  const [selectedModel, setSelectedModel] = useState<string>(() => localStorage.getItem("sijaj_model") || "");
  const [selectedNodeId, setSelectedNodeId] = useState<string>(() => localStorage.getItem("sijaj_node_id") || "");
  const [unreadEmailReplies, setUnreadEmailReplies] = useState<number>(0);
  const [emailConfigured, setEmailConfigured] = useState<boolean>(false);
  const [pendingChatPrompt, setPendingChatPrompt] = useState<string>("");
  const [toasts, setToasts] = useState<ToastItem[]>([]);

  const refreshEmailSummary = useCallback(async () => {
    if (!getStoredToken()) return;
    try {
      const cfg = await apiRequest<{ configured: boolean }>("/api/v1/user/email/config");
      setEmailConfigured(Boolean(cfg.configured));
      if (cfg.configured) {
        const tr = await apiRequest<{ unread_replies: number }>("/api/v1/user/email/tracked");
        setUnreadEmailReplies(Number(tr.unread_replies || 0));
      } else {
        setUnreadEmailReplies(0);
      }
    } catch {
      // ignore if offline
    }
  }, []);

  useEffect(() => {
    if (user) {
      void refreshEmailSummary();
    } else {
      setEmailConfigured(false);
      setUnreadEmailReplies(0);
    }
  }, [user, refreshEmailSummary]);

  useEffect(() => {
    localStorage.setItem("sijaj_model", selectedModel);
  }, [selectedModel]);

  useEffect(() => {
    localStorage.setItem("sijaj_node_id", selectedNodeId);
  }, [selectedNodeId]);
  const [cmdOpen, setCmdOpen] = useState(false);

  useEffect(() => {
    const root = document.documentElement;
    root.lang = lang;
    root.dir = lang === "ar" ? "rtl" : "ltr";
    localStorage.setItem("sijaj_lang", lang);
  }, [lang]);

  useEffect(() => {
    const root = document.documentElement;
    if (theme === "light") {
      root.classList.add("light");
      root.classList.remove("dark");
    } else {
      root.classList.add("dark");
      root.classList.remove("light");
    }
    localStorage.setItem("sijaj_theme", theme);
  }, [theme]);

  // Global Ctrl+K Command Palette shortcut
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setCmdOpen((v) => !v);
      } else if (e.key === "Escape") {
        setCmdOpen(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const notify = useCallback((message: string, tone: ToastItem["tone"] = "default") => {
    const id = `${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    setToasts((prev) => [...prev.slice(-3), { id, message, tone }]);
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((item) => item.id !== id));
    }, 3600);
  }, []);

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((item) => item.id !== id));
  }, []);

  const refreshAuth = useCallback(async () => {
    setLoading(true);
    try {
      const st = await apiRequest<SetupStatus>("/api/v1/auth/status");
      setSetupStatus(st);
      if (!st.needs_setup && getStoredToken()) {
        try {
          const me = await apiRequest<UserPublic>("/api/v1/auth/me");
          setUser(me);
        } catch {
          setStoredToken(null);
          setUser(null);
        }
      }
    } catch (err) {
      notify(err instanceof Error ? err.message : "Gateway unreachable", "error");
    } finally {
      setLoading(false);
    }
  }, [notify]);

  useEffect(() => {
    void refreshAuth();
  }, [refreshAuth]);

  // Live SSE Telemetry stream when authenticated
  useEffect(() => {
    if (!user) {
      setTelemetry(null);
      return;
    }
    const token = getStoredToken();
    if (!token) return;
    const es = new EventSource(`/api/v1/telemetry/stream?token=${encodeURIComponent(token)}`);
    const handleEvent = (ev: MessageEvent) => {
      try {
        setTelemetry(JSON.parse(ev.data) as TelemetrySnapshot);
      } catch {
        // ignore
      }
    };
    es.addEventListener("telemetry", handleEvent);
    return () => {
      es.removeEventListener("telemetry", handleEvent);
      es.close();
    };
  }, [user]);

  const onAuthSuccess = useCallback((token: string, u: UserPublic) => {
    setStoredToken(token);
    setUser(u);
    setSetupStatus((prev) => (prev ? { ...prev, needs_setup: false } : prev));
    setMode("chat");
  }, []);

  const logout = useCallback(() => {
    setStoredToken(null);
    setUser(null);
    setMode("chat");
  }, []);

  const toggleLang = useCallback(() => setLang((prev) => (prev === "en" ? "ar" : "en")), []);
  const toggleTheme = useCallback(() => setTheme((prev) => (prev === "dark" ? "light" : "dark")), []);
  const t = useCallback((key: TranslationKey) => translations[lang][key], [lang]);

  const value = useMemo<AppContextValue>(
    () => ({
      loading,
      setupStatus,
      user,
      lang,
      theme,
      mode,
      adminSection,
      telemetry,
      selectedModel,
      selectedNodeId,
      unreadEmailReplies,
      emailConfigured,
      pendingChatPrompt,
      setPendingChatPrompt,
      refreshEmailSummary,
      setSelectedModel,
      setSelectedNodeId,
      toasts,
      cmdOpen,
      setCmdOpen,
      setMode,
      setAdminSection,
      toggleLang,
      toggleTheme,
      t,
      notify,
      dismissToast,
      onAuthSuccess,
      logout,
      refreshAuth,
    }),
    [
      loading,
      setupStatus,
      user,
      lang,
      theme,
      mode,
      adminSection,
      telemetry,
      selectedModel,
      selectedNodeId,
      unreadEmailReplies,
      emailConfigured,
      pendingChatPrompt,
      refreshEmailSummary,
      toasts,
      cmdOpen,
      toggleLang,
      toggleTheme,
      t,
      notify,
      dismissToast,
      onAuthSuccess,
      logout,
      refreshAuth,
    ]
  );

  return <AppContext.Provider value={value}>{children}</AppContext.Provider>;
};

export function useApp(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error("useApp must be used within AppProvider");
  return ctx;
}
