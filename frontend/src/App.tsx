import { useEffect, useState, type FormEvent } from "react";
import { KeyRound, Lock, ShieldAlert, User } from "lucide-react";
import { Layout, NAV_REQUIRED_PERMISSION, type NavKey } from "./components/Layout";
import { IngestCallModal } from "./components/IngestCallModal";
import { OverviewDashboard } from "./pages/OverviewDashboard";
import { CallExplorer } from "./pages/CallExplorer";
import { ViolationCenter } from "./pages/ViolationCenter";
import { HumanReviewCenter } from "./pages/HumanReviewCenter";
import { AgentPerformance } from "./pages/AgentPerformance";
import { PolicyManagement } from "./pages/PolicyManagement";
import { AuditLogs } from "./pages/AuditLogs";
import { SystemPerformance } from "./pages/SystemPerformance";
import { Reports } from "./pages/Reports";
import { UserManagement } from "./pages/UserManagement";
import { ApiError, api } from "./services/api";
import type { AuthIdentity } from "./types";

const HASH_PAGES = new Set<NavKey>([
  "overview",
  "calls",
  "violations",
  "reviews",
  "agents",
  "policies",
  "audit",
  "system",
  "reports",
  "users",
]);

function readPageFromHash(): NavKey | null {
  const cleaned = window.location.hash.replace(/^#\/?/, "").trim().toLowerCase() as NavKey;
  return HASH_PAGES.has(cleaned) ? cleaned : null;
}

function firstPermittedPage(permissions: string[]): NavKey {
  const preferred: NavKey[] = [
    "overview",
    "audit",
    "reports",
    "reviews",
    "calls",
    "violations",
    "agents",
    "policies",
    "system",
    "users",
  ];
  return preferred.find((p) => permissions.includes(NAV_REQUIRED_PERMISSION[p])) || "overview";
}

export function App() {
  const [activePage, setActivePage] = useState<NavKey>(() => readPageFromHash() || "overview");
  const [selectedCallId, setSelectedCallId] = useState<string | null>(null);
  const [selectedReviewCallId, setSelectedReviewCallId] = useState<string | null>(null);
  const [ingestOpen, setIngestOpen] = useState(false);
  const [refreshKey, setRefreshKey] = useState(0);
  const [pendingReviewCases, setPendingReviewCases] = useState(0);
  const [isLocalDemoMode, setIsLocalDemoMode] = useState(true);
  const [apiOnline, setApiOnline] = useState(true);
  const [lastRefreshedAt, setLastRefreshedAt] = useState<string | null>(null);

  const [authChecked, setAuthChecked] = useState(false);
  const [authRequired, setAuthRequired] = useState(false);
  const [authenticated, setAuthenticated] = useState(false);
  const [tokenConfigured, setTokenConfigured] = useState(true);
  const [identity, setIdentity] = useState<AuthIdentity | null>(null);

  const [loginMode, setLoginMode] = useState<"token" | "credentials">("token");
  const [tokenInput, setTokenInput] = useState("");
  const [usernameInput, setUsernameInput] = useState("");
  const [passwordInput, setPasswordInput] = useState("");
  const [authError, setAuthError] = useState<string | null>(null);
  const [authSubmitting, setAuthSubmitting] = useState(false);

  const triggerRefresh = () => setRefreshKey((k) => k + 1);

  useEffect(() => {
    const onHashChange = () => {
      const next = readPageFromHash();
      if (next) setActivePage(next);
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  const loadIdentity = async () => {
    try {
      const me = await api.getAuthMe();
      setIdentity(me);
      const hashPage = readPageFromHash();
      if (!hashPage) {
        setActivePage(firstPermittedPage(me.permissions));
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        setAuthenticated(false);
        setIdentity(null);
      }
    }
  };

  useEffect(() => {
    api
      .health()
      .then(() => setApiOnline(true))
      .catch(() => setApiOnline(false));

    api
      .getAuthStatus()
      .then(async (status) => {
        setAuthRequired(status.auth_required);
        setAuthenticated(status.authenticated);
        setTokenConfigured(status.token_configured);
        if (status.authenticated || !status.auth_required) {
          await loadIdentity();
        }
      })
      .catch(() => {
        setAuthRequired(true);
        setAuthenticated(false);
      })
      .finally(() => setAuthChecked(true));
  }, []);

  const permissions = identity?.permissions;
  const hasPerm = (perm: string) => (permissions ? permissions.includes(perm) : true);

  useEffect(() => {
    if (!authChecked || (authRequired && !authenticated) || !identity) {
      return;
    }
    api
      .health()
      .then(() => setApiOnline(true))
      .catch(() => setApiOnline(false));

    if (identity.permissions.includes("analytics:read")) {
      api
        .getOverview("all")
        .then((m) => {
          setPendingReviewCases(m.sidebar_pending_review_cases);
          setLastRefreshedAt(m.last_updated_at);
        })
        .catch((err) => {
          if (err instanceof ApiError && err.status === 401) {
            setAuthenticated(false);
            setIdentity(null);
          }
        });
    }

    if (identity.permissions.includes("system:read")) {
      api
        .getSystemPerformance()
        .then((s) => setIsLocalDemoMode(s.is_local_demo_mode))
        .catch((err) => {
          if (err instanceof ApiError && err.status === 401) {
            setAuthenticated(false);
            setIdentity(null);
          }
        });
    }
  }, [refreshKey, authChecked, authRequired, authenticated, identity]);

  const handleLoginSubmit = async (e: FormEvent) => {
    e.preventDefault();
    setAuthError(null);
    setAuthSubmitting(true);
    try {
      if (loginMode === "credentials") {
        const me = await api.loginCredentials(usernameInput.trim(), passwordInput);
        setAuthRequired(me.auth_required);
        setAuthenticated(true);
        setIdentity(me);
        setPasswordInput("");
        const hashPage = readPageFromHash();
        setActivePage(hashPage || firstPermittedPage(me.permissions));
      } else {
        const status = await api.loginSession(tokenInput.trim());
        setAuthRequired(status.auth_required);
        setAuthenticated(status.authenticated);
        setTokenConfigured(status.token_configured);
        setTokenInput("");
        await loadIdentity();
      }
      triggerRefresh();
    } catch (err) {
      setAuthError(err instanceof Error ? err.message : "Authentication failed");
    } finally {
      setAuthSubmitting(false);
    }
  };

  const handleSignOut = async () => {
    await api.logoutSession().catch(() => {});
    setAuthenticated(false);
    setIdentity(null);
    setLoginMode("token");
    setPendingReviewCases(0);
    setActivePage("overview");
    setSelectedCallId(null);
    setSelectedReviewCallId(null);
  };

  if (!authChecked) {
    return (
      <div className="min-h-screen bg-[#090D16] text-slate-300 flex items-center justify-center text-sm">
        Verifying VoiceGuard AI session...
      </div>
    );
  }

  if (authRequired && !authenticated) {
    return (
      <div className="min-h-screen bg-[#090D16] text-slate-100 flex items-center justify-center p-4">
        <div className="w-full max-w-md rounded-lg border border-slate-800 bg-[#0B111E] p-6 space-y-5">
          <div className="flex items-center gap-3 border-b border-slate-800 pb-4">
            <div className="w-9 h-9 rounded-md bg-slate-800 border border-slate-700 flex items-center justify-center text-sky-400">
              <Lock className="w-4 h-4" />
            </div>
            <div>
              <h1 className="text-base font-semibold text-white">VoiceGuard AI Access</h1>
              <p className="text-xs text-slate-400">
                Sign in with an API access token or RBAC operator account.
              </p>
            </div>
          </div>

          {!tokenConfigured && (
            <div className="rounded border border-amber-500/40 bg-amber-500/10 p-3 text-xs text-amber-200">
              Backend authentication is enabled, but <code className="font-mono">API_ACCESS_TOKEN</code>{" "}
              is not configured on the server. Set <code className="font-mono">API_ACCESS_TOKEN</code>{" "}
              in <code className="font-mono">.env</code> and restart the backend, or sign in with an RBAC user account.
            </div>
          )}

          <div className="grid grid-cols-2 gap-1 p-1 rounded-md bg-slate-900 border border-slate-800 text-xs">
            <button
              type="button"
              data-testid="auth-mode-token"
              onClick={() => {
                setLoginMode("token");
                setAuthError(null);
              }}
              className={`py-1.5 rounded font-medium cursor-pointer ${
                loginMode === "token" ? "bg-slate-800 text-white" : "text-slate-400 hover:text-slate-200"
              }`}
            >
              API Access Token
            </button>
            <button
              type="button"
              onClick={() => {
                setLoginMode("credentials");
                setAuthError(null);
              }}
              data-testid="auth-mode-credentials"
              className={`py-1.5 rounded font-medium cursor-pointer ${
                loginMode === "credentials" ? "bg-slate-800 text-white" : "text-slate-400 hover:text-slate-200"
              }`}
            >
              User Account
            </button>
          </div>

          <form onSubmit={handleLoginSubmit} className="space-y-4">
            {loginMode === "token" ? (
              <div>
                <label htmlFor="auth-token-input" className="block text-xs font-medium text-slate-300 mb-1.5">
                  API Access Token
                </label>
                <div className="relative">
                  <KeyRound className="w-4 h-4 text-slate-500 absolute left-3 top-2.5" />
                  <input
                    id="auth-token-input"
                    data-testid="auth-token-input"
                    type="password"
                    required
                    value={tokenInput}
                    onChange={(e) => setTokenInput(e.target.value)}
                    placeholder="Paste API_ACCESS_TOKEN or scoped user token"
                    className="w-full pl-9 pr-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-sky-500"
                  />
                </div>
              </div>
            ) : (
              <div className="space-y-3">
                <div>
                  <label htmlFor="auth-username-input" className="block text-xs font-medium text-slate-300 mb-1.5">
                    Username
                  </label>
                  <div className="relative">
                    <User className="w-4 h-4 text-slate-500 absolute left-3 top-2.5" />
                    <input
                      id="auth-username-input"
                      data-testid="auth-username-input"
                      type="text"
                      required
                      value={usernameInput}
                      onChange={(e) => setUsernameInput(e.target.value)}
                      placeholder="e.g. jane.reviewer"
                      className="w-full pl-9 pr-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-sky-500"
                    />
                  </div>
                </div>
                <div>
                  <label htmlFor="auth-password-input" className="block text-xs font-medium text-slate-300 mb-1.5">
                    Password
                  </label>
                  <input
                    id="auth-password-input"
                    data-testid="auth-password-input"
                    type="password"
                    required
                    value={passwordInput}
                    onChange={(e) => setPasswordInput(e.target.value)}
                    placeholder="Enter account password"
                    className="w-full px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-sm text-slate-100 placeholder:text-slate-500 focus:outline-none focus:border-sky-500"
                  />
                </div>
              </div>
            )}

            {authError && (
              <div
                data-testid="auth-error-banner"
                className="rounded border border-rose-500/40 bg-rose-500/10 px-3 py-2 text-xs text-rose-300"
              >
                {authError}
              </div>
            )}

            <button
              type="submit"
              data-testid="auth-submit-btn"
              disabled={
                authSubmitting ||
                (loginMode === "token" ? !tokenInput.trim() : !usernameInput.trim() || !passwordInput)
              }
              className="w-full py-2 px-4 rounded-md bg-sky-500 hover:bg-sky-400 disabled:opacity-50 text-slate-950 font-semibold text-xs transition-colors duration-150 cursor-pointer"
            >
              {authSubmitting ? "Signing In..." : "Sign In"}
            </button>
          </form>

          <p className="text-[11px] text-slate-500 border-t border-slate-800/80 pt-3">
            Session credentials are stored strictly in an HttpOnly cookie on the backend, never in
            browser local storage.
          </p>
        </div>
      </div>
    );
  }

  const navigateTo = (page: NavKey) => {
    setActivePage(page);
    if (window.location.hash !== `#${page}`) {
      window.history.replaceState(null, "", `#${page}`);
    }
  };

  const navigateToCall = (callId: string) => {
    setSelectedCallId(callId);
    navigateTo("calls");
  };

  const navigateToReview = (callId: string) => {
    setSelectedReviewCallId(callId);
    navigateTo("reviews");
  };

  const requiredPermForPage = NAV_REQUIRED_PERMISSION[activePage];
  const pageAuthorized = hasPerm(requiredPermForPage);

  return (
    <>
      <Layout
        activePage={activePage}
        onNavigate={navigateTo}
        onOpenIngest={() => setIngestOpen(true)}
        pendingReviewCases={pendingReviewCases}
        isLocalDemoMode={isLocalDemoMode}
        apiOnline={apiOnline}
        lastRefreshedAt={lastRefreshedAt}
        authRequired={authRequired}
        onSignOut={handleSignOut}
        permissions={identity?.permissions}
        role={identity?.role}
        username={identity?.username}
      >
        {!pageAuthorized ? (
          <div
            data-testid="rbac-access-denied"
            className="bg-[#0F1623] border border-rose-500/40 rounded-lg p-6 max-w-xl mx-auto mt-10 space-y-3"
          >
            <div className="flex items-center gap-2 text-rose-300 font-semibold text-sm">
              <ShieldAlert className="w-5 h-5" /> 403 Forbidden — Insufficient Permissions
            </div>
            <p className="text-xs text-slate-300">
              Your role (<code className="font-mono text-white">{identity?.role}</code>) does not grant{" "}
              <code className="font-mono text-sky-300">{requiredPermForPage}</code>. Direct navigation to
              restricted views is blocked by backend and route authorization.
            </p>
            <button
              type="button"
              onClick={() => navigateTo(firstPermittedPage(identity?.permissions || []))}
              className="px-3 py-1.5 rounded bg-slate-800 hover:bg-slate-700 text-xs text-slate-200 border border-slate-700 cursor-pointer"
            >
              Return to Permitted View
            </button>
          </div>
        ) : (
          <>
            {activePage === "overview" && (
              <OverviewDashboard
                onSelectCall={navigateToCall}
                onSelectReview={navigateToReview}
                refreshKey={refreshKey}
                onRefresh={triggerRefresh}
              />
            )}
            {activePage === "calls" && (
              <CallExplorer initialCallId={selectedCallId} refreshKey={refreshKey} />
            )}
            {activePage === "violations" && (
              <ViolationCenter onSelectCall={navigateToCall} refreshKey={refreshKey} />
            )}
            {activePage === "reviews" && (
              <HumanReviewCenter
                initialCallId={selectedReviewCallId}
                refreshKey={refreshKey}
                onReviewUpdated={triggerRefresh}
              />
            )}
            {activePage === "agents" && <AgentPerformance refreshKey={refreshKey} />}
            {activePage === "policies" && (
              <PolicyManagement
                refreshKey={refreshKey}
                onPolicyPublished={triggerRefresh}
                canManagePolicies={hasPerm("policies:write")}
              />
            )}
            {activePage === "audit" && <AuditLogs refreshKey={refreshKey} />}
            {activePage === "system" && <SystemPerformance refreshKey={refreshKey} />}
            {activePage === "reports" && (
              <Reports refreshKey={refreshKey} canExportReports={hasPerm("reports:export")} />
            )}
            {activePage === "users" && (
              <UserManagement currentUserId={identity?.user_id || ""} refreshKey={refreshKey} />
            )}
          </>
        )}
      </Layout>

      {hasPerm("calls:ingest") && (
        <IngestCallModal
          open={ingestOpen}
          onClose={() => setIngestOpen(false)}
          onSuccess={(callId) => {
            triggerRefresh();
            if (callId) {
              setSelectedCallId(callId);
            }
          }}
        />
      )}
    </>
  );
}

export default App;
