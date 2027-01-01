import React, { useCallback, useEffect, useState } from "react";
import { Download, History, Plus, Trash2, UserCheck, Users } from "lucide-react";
import { apiRequest, AuditLogRow, getStoredToken, UserPublic } from "../../lib/api";
import { useApp } from "../../store/appStore";
import { formatRelativeTime, routeSignalStyle } from "../../lib/utils";

export const AdminAuditLogs: React.FC = () => {
  const { setMode, t, notify } = useApp();
  const [tab, setTab] = useState<"audit" | "users">("audit");
  const [logs, setLogs] = useState<AuditLogRow[]>([]);
  const [users, setUsers] = useState<UserPublic[]>([]);
  const [routeFilter, setRouteFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [userSearch, setUserSearch] = useState("");

  // Add user state
  const [showAddUser, setShowAddUser] = useState(false);
  const [uName, setUName] = useState("");
  const [uDisplay, setUDisplay] = useState("");
  const [uPass, setUPass] = useState("");
  const [uRole, setURole] = useState<"employee" | "admin">("employee");

  const loadLogs = useCallback(async () => {
    const params = new URLSearchParams();
    if (routeFilter) params.set("route_path", routeFilter);
    if (statusFilter) params.set("status", statusFilter);
    if (userSearch) params.set("username", userSearch);
    try {
      const data = await apiRequest<AuditLogRow[]>(`/api/v1/admin/audit?${params.toString()}`);
      setLogs(data);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to load audit logs", "error");
    }
  }, [routeFilter, statusFilter, userSearch, notify]);

  const loadUsers = useCallback(async () => {
    try {
      const data = await apiRequest<UserPublic[]>("/api/v1/admin/users");
      setUsers(data);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Failed to load users", "error");
    }
  }, [notify]);

  useEffect(() => {
    if (tab === "audit") void loadLogs();
    else void loadUsers();
  }, [tab, loadLogs, loadUsers]);

  const handleExport = async (fmt: "csv" | "json") => {
    try {
      const token = getStoredToken();
      const resp = await fetch(`/api/v1/admin/audit/export?format=${fmt}`, {
        headers: token ? { Authorization: `Bearer ${token}` } : {},
      });
      if (!resp.ok) throw new Error(`Export failed (${resp.status})`);
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `sijaj-audit-logs.${fmt}`;
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      notify(err instanceof Error ? err.message : "Export failed", "error");
    }
  };

  const handleCreateUser = async (e: React.FormEvent) => {
    e.preventDefault();
    try {
      await apiRequest("/api/v1/admin/users", {
        method: "POST",
        body: JSON.stringify({ username: uName, display_name: uDisplay, password: uPass, role: uRole }),
      });
      setShowAddUser(false);
      setUName("");
      setUDisplay("");
      setUPass("");
      notify("User account created", "success");
      await loadUsers();
    } catch (err) {
      notify(err instanceof Error ? err.message : "Create user failed", "error");
    }
  };

  const handleDeleteUser = async (id: string) => {
    try {
      await apiRequest(`/api/v1/admin/users/${id}`, { method: "DELETE" });
      await loadUsers();
      notify("User removed", "success");
    } catch (err) {
      notify(err instanceof Error ? err.message : "Delete failed", "error");
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div>
          <h1 className="text-lg font-semibold tracking-[-0.02em] text-txtprimary">{t("auditTitle")}</h1>
          <p className="text-xs text-txtsecondary">{t("auditDesc")}</p>
        </div>

        <div className="flex items-center gap-2 flex-wrap">
          <button
            type="button"
            onClick={() => setMode("audit_replay")}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-md border border-subtle bg-surface text-txtprimary hover:border-strong"
          >
            <History size={12} strokeWidth={1.5} />
            <span>{t("openAuditReplay")}</span>
          </button>
          <div className="inline-flex rounded-md border border-subtle bg-surface p-0.5 text-xs">
            <button
              type="button"
              onClick={() => setTab("audit")}
              className={`px-3 py-1 rounded ${tab === "audit" ? "bg-elevated text-txtprimary" : "text-txtsecondary"}`}
            >
              {t("auditTab")}
            </button>
            <button
              type="button"
              onClick={() => setTab("users")}
              className={`px-3 py-1 rounded inline-flex items-center gap-1.5 ${
                tab === "users" ? "bg-elevated text-txtprimary" : "text-txtsecondary"
              }`}
            >
              <Users size={12} strokeWidth={1.5} />
              <span>{t("usersTab")}</span>
            </button>
          </div>

          {tab === "audit" ? (
            <>
              <button
                type="button"
                onClick={() => void handleExport("csv")}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-md border border-subtle bg-surface text-txtsecondary hover:text-txtprimary"
              >
                <Download size={12} strokeWidth={1.5} />
                <span>{t("exportCsv")}</span>
              </button>
              <button
                type="button"
                onClick={() => void handleExport("json")}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs rounded-md border border-subtle bg-surface text-txtsecondary hover:text-txtprimary"
              >
                <Download size={12} strokeWidth={1.5} />
                <span>{t("exportJson")}</span>
              </button>
            </>
          ) : (
            <button
              type="button"
              onClick={() => setShowAddUser((v) => !v)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 text-xs font-medium rounded-md bg-ctabg text-ctatext"
            >
              <Plus size={13} strokeWidth={1.5} />
              <span>{t("addUser")}</span>
            </button>
          )}
        </div>
      </div>

      {tab === "audit" ? (
        <>
          <div className="flex flex-wrap gap-2">
            <select
              value={routeFilter}
              onChange={(e) => setRouteFilter(e.target.value)}
              className="px-2.5 py-1.5 text-xs rounded-md bg-surface border border-subtle"
            >
              <option value="">All Routes</option>
              <option value="LOCAL_LAN">LOCAL_LAN</option>
              <option value="MASKED_CLOUD_PROXY">MASKED_CLOUD_PROXY</option>
              <option value="DIRECT_CLOUD">DIRECT_CLOUD</option>
              <option value="BLOCKED">BLOCKED</option>
            </select>
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              className="px-2.5 py-1.5 text-xs rounded-md bg-surface border border-subtle"
            >
              <option value="">All Statuses</option>
              <option value="ok">ok</option>
              <option value="blocked">blocked</option>
              <option value="error">error</option>
            </select>
            <input
              value={userSearch}
              onChange={(e) => setUserSearch(e.target.value)}
              placeholder="Filter username..."
              className="px-2.5 py-1.5 text-xs font-mono rounded-md bg-surface border border-subtle"
            />
          </div>

          <div className="bg-surface border border-subtle rounded-lg overflow-x-auto">
            <table className="w-full text-xs text-start border-collapse font-mono tabular-nums">
              <thead>
                <tr className="border-b border-subtle text-[10px] text-txtmuted uppercase">
                  <th className="py-2.5 px-3 text-start">Event ID / Time</th>
                  <th className="py-2.5 px-3 text-start">User / Action</th>
                  <th className="py-2.5 px-3 text-start">Route</th>
                  <th className="py-2.5 px-3 text-start">PII Counts / Scale</th>
                  <th className="py-2.5 px-3 text-start">Tokens / Latency</th>
                  <th className="py-2.5 px-3 text-end">Status</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-subtle">
                {logs.length === 0 ? (
                  <tr>
                    <td colSpan={6} className="py-10 text-center font-sans text-txtsecondary">
                      No audit events match current filter.
                    </td>
                  </tr>
                ) : (
                  logs.map((row) => {
                    const sig = row.route_path ? routeSignalStyle(row.route_path) : null;
                    const piiPairs = Object.entries(row.pii_counts || {});
                    return (
                      <tr key={row.id} className="hover:bg-elevated/40">
                        <td className="py-2.5 px-3">
                          <div className="text-txtprimary">{row.event_id}</div>
                          <div className="text-[10px] text-txtmuted">{formatRelativeTime(row.timestamp)}</div>
                        </td>
                        <td className="py-2.5 px-3">
                          <div className="text-txtprimary">{row.username || "system"}</div>
                          <div className="text-[10px] text-txtmuted">{row.action}</div>
                        </td>
                        <td className="py-2.5 px-3">
                          {sig ? (
                            <span className={`inline-flex px-1.5 py-0.5 rounded border text-[10px] ${sig.badge}`}>
                              {row.route_path}
                            </span>
                          ) : (
                            <span className="text-txtmuted">--</span>
                          )}
                        </td>
                        <td className="py-2.5 px-3">
                          <div className="flex flex-wrap gap-1">
                            {piiPairs.map(([k, v]) => (
                              <span key={k} className="px-1.5 py-0.2 rounded bg-elevated text-[10px]">
                                {k}:{v}
                              </span>
                            ))}
                            {row.scaling_applied && (
                              <span className="px-1.5 py-0.2 rounded bg-[rgba(245,158,11,0.10)] text-[#F59E0B] text-[10px]">
                                SCALED
                              </span>
                            )}
                            {piiPairs.length === 0 && !row.scaling_applied && <span className="text-txtmuted">0</span>}
                          </div>
                        </td>
                        <td className="py-2.5 px-3">
                          <div>{row.payload_tokens} tok</div>
                          <div className="text-[10px] text-txtmuted">
                            {row.latency_ms}ms · {row.tokens_per_sec} tok/s
                          </div>
                        </td>
                        <td className="py-2.5 px-3 text-end">
                          <span
                            className={`text-[10px] uppercase px-1.5 py-0.5 rounded ${
                              row.status === "ok"
                                ? "text-[#10B981] bg-[rgba(16,185,129,0.10)]"
                                : "text-[#EF4444] bg-[rgba(239,68,68,0.10)]"
                            }`}
                          >
                            {row.status}
                          </span>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </>
      ) : (
        <div className="space-y-4">
          {showAddUser && (
            <form onSubmit={handleCreateUser} className="bg-surface border border-subtle rounded-lg p-4 grid grid-cols-1 md:grid-cols-5 gap-3">
              <input
                required
                placeholder="username"
                value={uName}
                onChange={(e) => setUName(e.target.value)}
                className="px-3 py-2 text-xs font-mono rounded bg-inputbg border border-subtle"
              />
              <input
                required
                placeholder="Display Name"
                value={uDisplay}
                onChange={(e) => setUDisplay(e.target.value)}
                className="px-3 py-2 text-xs rounded bg-inputbg border border-subtle"
              />
              <input
                required
                minLength={8}
                type="password"
                placeholder="Password (8+ chars)"
                value={uPass}
                onChange={(e) => setUPass(e.target.value)}
                className="px-3 py-2 text-xs rounded bg-inputbg border border-subtle"
              />
              <select
                value={uRole}
                onChange={(e) => setURole(e.target.value as "employee" | "admin")}
                className="px-3 py-2 text-xs rounded bg-inputbg border border-subtle"
              >
                <option value="employee">employee</option>
                <option value="admin">admin</option>
              </select>
              <button type="submit" className="px-3 py-2 text-xs font-medium rounded bg-ctabg text-ctatext">
                Create Account
              </button>
            </form>
          )}

          <div className="bg-surface border border-subtle rounded-lg divide-y divide-subtle">
            {users.map((u) => (
              <div key={u.id} className="p-3.5 flex items-center justify-between text-xs">
                <div className="flex items-center gap-3">
                  <UserCheck size={14} strokeWidth={1.5} className="text-txtmuted" />
                  <div>
                    <div className="font-medium text-txtprimary">{u.display_name}</div>
                    <div className="font-mono text-[11px] text-txtmuted">@{u.username}</div>
                  </div>
                </div>
                <div className="flex items-center gap-3">
                  <span className="font-mono text-[10px] uppercase px-2 py-0.5 rounded border border-subtle bg-elevated">
                    {u.role}
                  </span>
                  <button
                    type="button"
                    onClick={() => void handleDeleteUser(u.id)}
                    className="p-1.5 rounded border border-subtle text-txtmuted hover:text-[#EF4444]"
                  >
                    <Trash2 size={13} strokeWidth={1.5} />
                  </button>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
};
