import { useEffect, useState, type FormEvent } from "react";
import { KeyRound, ShieldCheck, UserPlus, Users } from "lucide-react";
import { api } from "../services/api";
import type { RoleName, UserAccountSummary } from "../types";

const ROLES: RoleName[] = ["ADMIN", "REVIEWER", "ANALYST", "AUDITOR"];

export function UserManagement({
  currentUserId,
  refreshKey,
}: {
  currentUserId: string;
  refreshKey: number;
}) {
  const [users, setUsers] = useState<UserAccountSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [issuedSecret, setIssuedSecret] = useState<{ username: string; token: string; expiresAt: string } | null>(null);

  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [fullName, setFullName] = useState("");
  const [role, setRole] = useState<RoleName>("REVIEWER");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);

  const loadUsers = async () => {
    setLoading(true);
    setErrorMsg(null);
    try {
      setUsers(await api.listUsers());
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load users");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadUsers();
  }, [refreshKey]);

  const handleCreateUser = async (e: FormEvent) => {
    e.preventDefault();
    setSubmitting(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const created = await api.createUser({
        username: username.trim(),
        email: email.trim(),
        full_name: fullName.trim(),
        role,
        password,
      });
      setUsername("");
      setEmail("");
      setFullName("");
      setPassword("");
      setStatusMsg(`Created user ${created.username} (${created.role}).`);
      await loadUsers();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to create user");
    } finally {
      setSubmitting(false);
    }
  };

  const handleRoleChange = async (userId: string, nextRole: RoleName) => {
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const updated = await api.updateUserRole(userId, nextRole);
      setStatusMsg(`Updated ${updated.username} role to ${updated.role}.`);
      await loadUsers();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to update role");
    }
  };

  const handleToggleActive = async (user: UserAccountSummary) => {
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const updated = await api.updateUserStatus(user.id, !user.is_active);
      setStatusMsg(`${updated.username} is now ${updated.is_active ? "active" : "deactivated"}.`);
      await loadUsers();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to update user status");
    }
  };

  const handleIssueToken = async (user: UserAccountSummary) => {
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      const issued = await api.issueUserToken(user.id, { label: "operator-token", ttl_hours: 24 });
      setIssuedSecret({ username: issued.username, token: issued.token, expiresAt: issued.expires_at });
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to issue token");
    }
  };

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-white flex items-center gap-2">
          <Users className="w-5 h-5 text-sky-400" />
          User &amp; RBAC Access Management
        </h1>
        <p className="text-[13px] text-slate-400 mt-0.5">
          Administrator-only management of platform roles (ADMIN, REVIEWER, ANALYST, AUDITOR) and scoped API tokens.
        </p>
      </div>

      {errorMsg && (
        <div role="alert" className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/35 text-xs text-rose-300">
          {errorMsg}
        </div>
      )}
      {statusMsg && (
        <div role="status" className="p-3 rounded-lg bg-emerald-500/10 border border-emerald-500/35 text-xs text-emerald-300 flex items-center gap-2">
          <ShieldCheck className="w-4 h-4 shrink-0" />
          <span>{statusMsg}</span>
        </div>
      )}
      {issuedSecret && (
        <div className="p-4 rounded-lg bg-amber-500/10 border border-amber-500/35 text-xs text-amber-200 space-y-1.5">
          <div className="font-semibold flex items-center gap-1.5">
            <KeyRound className="w-4 h-4" /> One-Time Scoped API Token Issued for {issuedSecret.username}
          </div>
          <div className="font-mono bg-slate-950 p-2 rounded border border-slate-800 break-all select-all text-sky-300">
            {issuedSecret.token}
          </div>
          <div className="text-[11px] text-amber-100/80">
            Expires at {new Date(issuedSecret.expiresAt).toLocaleString()}. Copy now — this token is stored hashed and will not be shown again.
          </div>
        </div>
      )}

      <form onSubmit={handleCreateUser} className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-5 space-y-4">
        <h2 className="text-sm font-semibold text-slate-200 flex items-center gap-2">
          <UserPlus className="w-4 h-4 text-sky-400" /> Create User Account
        </h2>
        <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-5 gap-3">
          <input
            placeholder="Username (e.g. jane.reviewer)"
            value={username}
            onChange={(e) => setUsername(e.target.value)}
            required
            className="px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-white"
          />
          <input
            type="email"
            placeholder="Email address"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
            className="px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-white"
          />
          <input
            placeholder="Full name"
            value={fullName}
            onChange={(e) => setFullName(e.target.value)}
            required
            className="px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-white"
          />
          <select
            value={role}
            onChange={(e) => setRole(e.target.value as RoleName)}
            aria-label="New user role"
            className="px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-slate-200"
          >
            {ROLES.map((r) => (
              <option key={r} value={r}>
                {r}
              </option>
            ))}
          </select>
          <input
            type="password"
            placeholder="Password (min 8 chars)"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            minLength={8}
            required
            className="px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-white"
          />
        </div>
        <div className="flex justify-end">
          <button
            type="submit"
            disabled={submitting}
            className="px-4 py-2 rounded-md bg-sky-500 hover:bg-sky-400 disabled:opacity-50 text-slate-950 font-semibold text-xs cursor-pointer"
          >
            {submitting ? "Creating..." : "Create User"}
          </button>
        </div>
      </form>

      <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg overflow-hidden">
        {loading ? (
          <div className="p-6 text-xs text-slate-400">Loading user accounts...</div>
        ) : users.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-500">
            No additional RBAC user accounts created yet. Bootstrap API token operator is active.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-900/90 border-b border-slate-800 text-slate-400">
                <tr>
                  <th className="px-4 py-2.5 font-medium">Username</th>
                  <th className="px-4 py-2.5 font-medium">Full Name</th>
                  <th className="px-4 py-2.5 font-medium">Email</th>
                  <th className="px-4 py-2.5 font-medium">Role</th>
                  <th className="px-4 py-2.5 font-medium">Status</th>
                  <th className="px-4 py-2.5 font-medium">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {users.map((u) => {
                  const isSelf = u.id === currentUserId;
                  return (
                    <tr key={u.id} className="hover:bg-slate-800/35">
                      <td className="px-4 py-2.5 font-mono text-sky-300">{u.username}</td>
                      <td className="px-4 py-2.5 text-slate-200">{u.full_name}</td>
                      <td className="px-4 py-2.5 text-slate-400 font-mono">{u.email}</td>
                      <td className="px-4 py-2.5">
                        <select
                          aria-label={`Role for ${u.username}`}
                          value={u.role}
                          disabled={isSelf}
                          onChange={(e) => handleRoleChange(u.id, e.target.value as RoleName)}
                          className="px-2 py-1 rounded bg-slate-900 border border-slate-700 text-xs text-slate-200 disabled:opacity-50"
                        >
                          {ROLES.map((r) => (
                            <option key={r} value={r}>
                              {r}
                            </option>
                          ))}
                        </select>
                      </td>
                      <td className="px-4 py-2.5">
                        <span
                          className={`px-2 py-0.5 rounded text-[11px] font-medium border ${
                            u.is_active
                              ? "bg-emerald-500/10 text-emerald-300 border-emerald-500/30"
                              : "bg-rose-500/10 text-rose-300 border-rose-500/30"
                          }`}
                        >
                          {u.is_active ? "ACTIVE" : "DISABLED"}
                        </span>
                      </td>
                      <td className="px-4 py-2.5 flex gap-2">
                        <button
                          type="button"
                          disabled={isSelf}
                          onClick={() => handleToggleActive(u)}
                          className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-40 text-slate-200 border border-slate-700 cursor-pointer"
                        >
                          {u.is_active ? "Disable" : "Enable"}
                        </button>
                        <button
                          type="button"
                          disabled={!u.is_active}
                          onClick={() => handleIssueToken(u)}
                          className="px-2.5 py-1 rounded bg-sky-500/15 hover:bg-sky-500/25 disabled:opacity-40 text-sky-300 border border-sky-500/30 cursor-pointer"
                        >
                          Issue Token
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
