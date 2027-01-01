import React from "react";
import { AppProvider, useApp } from "./store/appStore";
import { ErrorBoundary } from "./components/ui/ErrorBoundary";
import { ToastContainer } from "./components/ui/ToastContainer";
import { CommandPalette } from "./components/ui/CommandPalette";
import { SetupWizard } from "./pages/SetupWizard";
import { LoginPage } from "./pages/LoginPage";
import { EmployeeChat } from "./pages/EmployeeChat";
import { LocalModelsPage } from "./pages/LocalModelsPage";
import { ConnectDevicesPage } from "./pages/ConnectDevicesPage";
import { EmailHubPage } from "./pages/EmailHubPage";
import { WarRoomView } from "./pages/WarRoomView";
import { RedFlagRadarView } from "./pages/RedFlagRadarView";
import { AuditReplayView } from "./pages/AuditReplayView";
import { AdminLayout } from "./components/layout/AdminLayout";
import { SiyajLogo } from "./components/ui/SiyajLogo";

const AppShell: React.FC = () => {
  const { loading, setupStatus, user, mode } = useApp();

  if (loading) {
    return (
      <div className="min-h-screen bg-canvas flex flex-col items-center justify-center gap-3">
        <SiyajLogo size={30} />
        <span className="text-xs font-mono text-txtmuted">Connecting to SIYAJ Control Plane...</span>
      </div>
    );
  }

  if (setupStatus?.needs_setup) {
    return <SetupWizard />;
  }

  if (!user) {
    return <LoginPage />;
  }

  return (
    <>
      {mode === "admin" && user.role === "admin" ? (
        <AdminLayout />
      ) : mode === "war_room" ? (
        <WarRoomView />
      ) : mode === "radar" ? (
        <RedFlagRadarView />
      ) : mode === "audit_replay" ? (
        <AuditReplayView />
      ) : mode === "models" ? (
        <LocalModelsPage />
      ) : mode === "connect" ? (
        <ConnectDevicesPage />
      ) : mode === "email" ? (
        <EmailHubPage />
      ) : (
        <EmployeeChat />
      )}
      <CommandPalette />
      <ToastContainer />
    </>
  );
};

export const App: React.FC = () => (
  <ErrorBoundary>
    <AppProvider>
      <AppShell />
    </AppProvider>
  </ErrorBoundary>
);

export default App;
