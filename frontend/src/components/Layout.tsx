import React, { useState } from "react";
import {
  Activity,
  Bot,
  FileBarChart2,
  FileCheck2,
  LayoutDashboard,
  LogOut,
  Menu,
  PhoneCall,
  Plus,
  ShieldAlert,
  ShieldCheck,
  SlidersHorizontal,
  Users,
  X,
} from "lucide-react";

export type NavKey =
  | "overview"
  | "calls"
  | "violations"
  | "reviews"
  | "agents"
  | "policies"
  | "audit"
  | "system"
  | "reports"
  | "users";

export const NAV_REQUIRED_PERMISSION: Record<NavKey, string> = {
  overview: "analytics:read",
  calls: "calls:read",
  violations: "violations:read",
  reviews: "reviews:read",
  agents: "analytics:read",
  policies: "policies:read",
  audit: "audit:read",
  system: "system:read",
  reports: "reports:read",
  users: "users:manage",
};

interface LayoutProps {
  activePage: NavKey;
  onNavigate: (page: NavKey) => void;
  onOpenIngest: () => void;
  pendingReviewCases?: number;
  isLocalDemoMode?: boolean;
  apiOnline?: boolean;
  lastRefreshedAt?: string | null;
  authRequired?: boolean;
  onSignOut?: () => void;
  permissions?: string[];
  role?: string;
  username?: string;
  children: React.ReactNode;
}

const NAV_ITEMS: Array<{ key: NavKey; label: string; icon: React.ComponentType<{ className?: string }> }> = [
  { key: "overview", label: "Overview", icon: LayoutDashboard },
  { key: "calls", label: "Call Explorer", icon: PhoneCall },
  { key: "violations", label: "Violation Center", icon: ShieldAlert },
  { key: "reviews", label: "Human Review", icon: FileCheck2 },
  { key: "agents", label: "Agent Performance", icon: Bot },
  { key: "policies", label: "Policies & Invariants", icon: SlidersHorizontal },
  { key: "audit", label: "Audit Logs", icon: ShieldCheck },
  { key: "system", label: "System Performance", icon: Activity },
  { key: "reports", label: "Reports", icon: FileBarChart2 },
  { key: "users", label: "Users & Access", icon: Users },
];

export function Layout({
  activePage,
  onNavigate,
  onOpenIngest,
  pendingReviewCases = 0,
  isLocalDemoMode = true,
  apiOnline = true,
  lastRefreshedAt,
  authRequired = false,
  onSignOut,
  permissions,
  role,
  username,
  children,
}: LayoutProps) {
  const [mobileMenuOpen, setMobileMenuOpen] = useState(false);
  const canIngest = !permissions || permissions.includes("calls:ingest");
  const visibleNavItems = permissions
    ? NAV_ITEMS.filter((item) => permissions.includes(NAV_REQUIRED_PERMISSION[item.key]))
    : NAV_ITEMS;

  const handleSelectNav = (key: NavKey) => {
    onNavigate(key);
    setMobileMenuOpen(false);
  };

  const sidebarContent = (
    <>
      <div className="p-4 border-b border-slate-800/90">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <div className="w-8 h-8 rounded-md bg-slate-800 border border-slate-700 flex items-center justify-center text-sky-400">
              <ShieldCheck className="w-4 h-4" />
            </div>
            <div>
              <div className="font-semibold tracking-tight text-slate-100 text-sm">VoiceGuard AI</div>
              <div className="text-[11px] text-slate-400">Safety &amp; Invariant Platform</div>
            </div>
          </div>
          <button
            type="button"
            onClick={() => setMobileMenuOpen(false)}
            aria-label="Close navigation menu"
            className="md:hidden p-1.5 rounded text-slate-400 hover:text-slate-100 hover:bg-slate-800 cursor-pointer"
          >
            <X className="w-4 h-4" />
          </button>
        </div>

        {canIngest && (
          <button
            type="button"
            onClick={() => {
              setMobileMenuOpen(false);
              onOpenIngest();
            }}
            data-testid="open-ingest-modal"
            className="mt-3.5 w-full flex items-center justify-center gap-1.5 px-3 py-2 rounded-md bg-sky-500 hover:bg-sky-400 text-slate-950 font-semibold text-xs transition-colors duration-150 cursor-pointer"
          >
            <Plus className="w-3.5 h-3.5" />
            Ingest &amp; Analyze Call
          </button>
        )}
      </div>

      <nav className="flex-1 p-2.5 space-y-0.5 overflow-y-auto" aria-label="Main navigation">
        {visibleNavItems.map(({ key, label, icon: Icon }) => {
          const active = activePage === key;
          return (
            <button
              key={key}
              type="button"
              onClick={() => handleSelectNav(key)}
              data-testid={`nav-${key}`}
              aria-current={active ? "page" : undefined}
              className={`w-full flex items-center justify-between px-3 py-2 rounded-md text-[13px] font-medium transition-colors duration-150 cursor-pointer ${
                active
                  ? "bg-slate-800 text-slate-100 border border-slate-700"
                  : "text-slate-400 hover:text-slate-100 hover:bg-slate-800/50 border border-transparent"
              }`}
            >
              <span className="flex items-center gap-2.5">
                <Icon className={`w-4 h-4 shrink-0 ${active ? "text-sky-400" : "text-slate-500"}`} />
                <span>{label}</span>
              </span>
              {key === "reviews" && pendingReviewCases > 0 && (
                <span
                  data-testid="sidebar-review-badge"
                  title="Active pending review cases in the Human Review priority queue"
                  className="px-1.5 py-0.5 text-[10px] font-mono rounded bg-rose-500/15 text-rose-300 border border-rose-500/35 tabular-nums"
                >
                  {pendingReviewCases}
                </span>
              )}
            </button>
          );
        })}
      </nav>

      <div className="p-3.5 border-t border-slate-800/90 text-[11px] text-slate-400 space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-slate-500">Environment</span>
          <span
            className={`px-1.5 py-0.5 rounded font-medium border ${
              isLocalDemoMode
                ? "bg-amber-500/10 text-amber-300 border-amber-500/30"
                : "bg-emerald-500/10 text-emerald-300 border-emerald-500/30"
            }`}
          >
            {isLocalDemoMode ? "Local Demo Mode" : "Worker Queue Mode"}
          </span>
        </div>
        <div className="flex items-center justify-between">
          <span className="text-slate-500">Invariant Gate</span>
          <span className="text-emerald-400 font-medium">8 checks enforced</span>
        </div>
        {role && (
          <div className="flex items-center justify-between">
            <span className="text-slate-500">Role</span>
            <span
              data-testid="sidebar-role-badge"
              className="px-1.5 py-0.5 rounded font-mono text-[10px] bg-sky-500/10 text-sky-300 border border-sky-500/30"
            >
              {role}{username ? ` · ${username}` : ""}
            </span>
          </div>
        )}
        {authRequired && onSignOut && (
          <button
            type="button"
            onClick={onSignOut}
            data-testid="sign-out-btn"
            className="mt-1 w-full flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded border border-slate-700 bg-slate-900 hover:bg-slate-800 text-slate-300 text-[11px] font-medium transition-colors duration-150 cursor-pointer"
          >
            <LogOut className="w-3.5 h-3.5" />
            Sign Out
          </button>
        )}
      </div>
    </>
  );

  return (
    <div className="min-h-screen flex flex-col md:flex-row bg-[#090D16] text-slate-100 overflow-x-hidden">
      {/* Mobile / Small-Tablet Header Bar */}
      <header className="md:hidden flex items-center justify-between px-4 py-3 border-b border-slate-800 bg-[#0B111E] sticky top-0 z-30">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setMobileMenuOpen(true)}
            aria-label="Open navigation menu"
            className="p-1.5 rounded-md border border-slate-700 bg-slate-800/80 text-slate-200 cursor-pointer"
          >
            <Menu className="w-4 h-4" />
          </button>
          <span className="font-semibold text-sm text-white">VoiceGuard AI</span>
        </div>
        <button
          type="button"
          onClick={onOpenIngest}
          className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded-md bg-sky-500 hover:bg-sky-400 text-slate-950 font-semibold text-xs cursor-pointer"
        >
          <Plus className="w-3.5 h-3.5" />
          Ingest Call
        </button>
      </header>

      {/* Mobile Slide-Over Drawer */}
      {mobileMenuOpen && (
        <div className="fixed inset-0 z-40 md:hidden flex">
          <div
            className="fixed inset-0 bg-black/70"
            onClick={() => setMobileMenuOpen(false)}
            aria-hidden="true"
          />
          <aside className="relative z-50 w-64 max-w-[80vw] bg-[#0B111E] border-r border-slate-800 flex flex-col h-full">
            {sidebarContent}
          </aside>
        </div>
      )}

      {/* Desktop Sidebar */}
      <aside className="hidden md:flex w-60 lg:w-64 shrink-0 border-r border-slate-800/90 bg-[#0B111E] flex-col sticky top-0 h-screen">
        {sidebarContent}
      </aside>

      {/* Main Content + Subtle Engineering Footer */}
      <div className="flex-1 min-w-0 flex flex-col min-h-screen">
        <main className="flex-1 min-w-0 overflow-x-hidden">
          <div className="max-w-7xl mx-auto p-4 sm:p-6 lg:p-8">{children}</div>
        </main>

        <footer className="border-t border-slate-800/80 bg-[#090D16] px-4 sm:px-6 lg:px-8 py-4">
          <div className="max-w-7xl mx-auto flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs text-slate-500">
            <div>
              <span className="text-slate-400 font-medium">
                VoiceGuard AI | Safety &amp; Invariant Verification Platform
              </span>
              <span className="mx-2 text-slate-700">·</span>
              <span>Version 1.0.0 · Built for reliable voice agent monitoring</span>
            </div>
            <div className="flex flex-wrap items-center gap-3 font-mono text-[11px]">
              <span className="inline-flex items-center gap-1.5">
                <span
                  className={`w-1.5 h-1.5 rounded-full ${apiOnline ? "bg-emerald-400" : "bg-rose-400"}`}
                />
                <span className={apiOnline ? "text-slate-400" : "text-rose-300"}>
                  API: {apiOnline ? "Online" : "Offline"}
                </span>
              </span>
              {lastRefreshedAt && (
                <span>Refreshed: {new Date(lastRefreshedAt).toLocaleTimeString()}</span>
              )}
              <a
                href="/docs"
                target="_blank"
                rel="noreferrer"
                className="text-slate-400 hover:text-sky-300 transition-colors duration-150"
              >
                API Docs
              </a>
            </div>
          </div>
        </footer>
      </div>
    </div>
  );
}
