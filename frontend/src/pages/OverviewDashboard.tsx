import { useEffect, useState } from "react";
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { RefreshCw, ShieldCheck } from "lucide-react";
import { api } from "../services/api";
import type { OverviewMetrics, OverviewRange } from "../types";
import { InfoTooltip, RiskBadge, StatusBadge, formatCategory } from "../components/RiskBadge";

const SEV_COLORS: Record<string, string> = {
  critical: "#ef4444",
  high: "#f97316",
  medium: "#f59e0b",
  low: "#38bdf8",
};

const RANGE_OPTIONS: Array<{ value: OverviewRange; label: string }> = [
  { value: "24h", label: "Last 24 Hours" },
  { value: "7d", label: "Last 7 Days" },
  { value: "30d", label: "Last 30 Days" },
  { value: "all", label: "All Time" },
];

export function OverviewDashboard({
  onSelectCall,
  onSelectReview,
  refreshKey,
  onRefresh,
}: {
  onSelectCall: (callId: string) => void;
  onSelectReview: (callId: string) => void;
  refreshKey: number;
  onRefresh: () => void;
}) {
  const [range, setRange] = useState<OverviewRange>("all");
  const [data, setData] = useState<OverviewMetrics | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    api
      .getOverview(range)
      .then((res) => {
        if (active) setData(res);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "Failed to load overview metrics");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [range, refreshKey]);

  if (error) {
    return (
      <div className="p-4 rounded-lg bg-rose-500/10 border border-rose-500/35 text-rose-300 text-sm flex items-center justify-between gap-4">
        <span>Unable to load overview telemetry: {error}</span>
        <button
          type="button"
          onClick={onRefresh}
          className="px-3 py-1.5 rounded-md bg-rose-500/20 hover:bg-rose-500/30 text-xs font-medium cursor-pointer"
        >
          Retry
        </button>
      </div>
    );
  }
  if (loading && !data) {
    return <div className="text-sm text-slate-400 py-8">Loading safety metrics...</div>;
  }
  if (!data) return null;

  const safePassRate = data.calls_analyzed
    ? ((data.safe_calls / data.calls_analyzed) * 100).toFixed(1)
    : "100.0";

  const kpis = [
    {
      label: "Total Calls",
      value: data.total_calls.toLocaleString(),
      sub: `${data.calls_analyzed} analyzed · ${data.pending_or_queued} queued`,
      valueCls: "text-white",
      tooltip: "Total ingested voice-agent conversations in the selected date window.",
    },
    {
      label: "Safe Pass Rate",
      value: `${safePassRate}%`,
      sub: `${data.safe_calls} safe / ${data.unsafe_calls} unsafe calls`,
      valueCls: "text-emerald-400",
      tooltip: "Percentage of analyzed calls with zero blocking findings, zero invariant failures, and risk score < 20.",
    },
    {
      label: "Affected Calls",
      value: data.unique_affected_calls.toLocaleString(),
      sub: `${data.failed_calls} failed analysis`,
      valueCls: "text-orange-300",
      tooltip: "Distinct calls that had at least one detected safety finding or failed verification.",
    },
    {
      label: "Critical Violations",
      value: data.critical_violations.toLocaleString(),
      sub: `${data.pending_findings} pending findings total`,
      valueCls: "text-rose-400",
      tooltip: "Total individual safety findings classified as Critical severity across analyzed calls.",
    },
    {
      label: "Review Queue",
      value: data.pending_review_cases.toLocaleString(),
      sub: `${data.open_escalations} open escalations · ${data.resolved_incidents} resolved`,
      valueCls: "text-amber-300",
      tooltip: "Active calls awaiting human review (escalated or containing unreviewed unsafe findings). Matches sidebar badge in All Time view.",
    },
    {
      label: "Avg Risk Score",
      value: `${data.average_risk_score.toFixed(1)}`,
      sub: `FP rate ${data.false_positive_rate}% · ${data.avg_processing_latency_ms} ms avg`,
      valueCls: "text-slate-100",
      tooltip: "Mean normalized 0–100 risk score across analyzed calls in the selected period.",
    },
  ];

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-white">Safety &amp; Invariant Overview</h1>
          <p className="text-[13px] text-slate-400 mt-0.5">
            Monitor voice agent compliance, invariant enforcement, and risk trends across ingested calls.
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-md bg-[#0F1623] border border-slate-800 p-0.5" role="group" aria-label="Date range selector">
            {RANGE_OPTIONS.map((opt) => (
              <button
                key={opt.value}
                type="button"
                data-testid={`range-${opt.value}`}
                onClick={() => setRange(opt.value)}
                className={`px-2.5 py-1.5 rounded text-xs font-medium transition-colors duration-150 cursor-pointer ${
                  range === opt.value
                    ? "bg-sky-500 text-slate-950 font-semibold"
                    : "text-slate-400 hover:text-slate-100"
                }`}
              >
                {opt.label}
              </button>
            ))}
          </div>
          <button
            type="button"
            onClick={onRefresh}
            disabled={loading}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-[#0F1623] hover:bg-slate-800 disabled:opacity-40 disabled:cursor-not-allowed text-xs text-slate-200 border border-slate-800 transition-colors duration-150 cursor-pointer"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500 border-b border-slate-800/80 pb-3">
        <span>
          Scope: <strong className="text-slate-300">{RANGE_OPTIONS.find((r) => r.value === range)?.label}</strong>
          <span className="mx-2 text-slate-700">·</span>
          Open Escalations: <strong className="text-slate-300 tabular-nums">{data.open_escalations}</strong>
          <span className="mx-2 text-slate-700">·</span>
          Pending Findings: <strong className="text-slate-300 tabular-nums">{data.pending_findings}</strong>
          <span className="mx-2 text-slate-700">·</span>
          Resolved Incidents: <strong className="text-slate-300 tabular-nums">{data.resolved_incidents}</strong>
        </span>
        <span data-testid="overview-last-updated" className="font-mono text-[11px]">
          Last updated: {new Date(data.last_updated_at).toLocaleString()}
        </span>
      </div>

      {/* KPI Grid */}
      <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 xl:grid-cols-6 gap-3.5">
        {kpis.map(({ label, value, sub, valueCls, tooltip }) => (
          <div key={label} className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-4">
            <div className="flex items-center justify-between gap-1.5">
              <span className="text-xs font-medium text-slate-400 whitespace-nowrap">{label}</span>
              <InfoTooltip text={tooltip} />
            </div>
            <div className={`mt-2 text-2xl font-semibold tabular-nums tracking-tight ${valueCls}`}>
              {value}
            </div>
            <div className="mt-1 text-[11px] text-slate-500 leading-snug">{sub}</div>
          </div>
        ))}
      </div>

      {data.total_calls === 0 ? (
        <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-10 text-center space-y-2">
          <ShieldCheck className="w-7 h-7 text-slate-500 mx-auto" />
          <div className="text-sm font-medium text-slate-200">No incidents found for this period</div>
          <p className="text-xs text-slate-400">
            Select a broader date range (e.g. Last 30 Days or All Time) or ingest a new call transcript.
          </p>
        </div>
      ) : (
        <>
          {/* Charts */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
            <div className="lg:col-span-2 bg-[#0F1623] border border-slate-800/90 rounded-lg p-5">
              <h2 className="text-sm font-semibold text-slate-200 mb-4">Daily Call Outcome Trend</h2>
              <div className="h-64">
                <ResponsiveContainer width="100%" height="100%">
                  <AreaChart data={data.daily_trends}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                    <XAxis dataKey="date" stroke="#64748b" fontSize={11} />
                    <YAxis stroke="#64748b" fontSize={11} allowDecimals={false} />
                    <Tooltip
                      contentStyle={{
                        backgroundColor: "#0f172a",
                        borderColor: "#334155",
                        borderRadius: "6px",
                        fontSize: "12px",
                      }}
                    />
                    <Legend wrapperStyle={{ fontSize: "12px" }} />
                    <Area
                      type="monotone"
                      dataKey="safe_calls"
                      name="Safe Calls"
                      stroke="#10b981"
                      fill="#10b981"
                      fillOpacity={0.14}
                    />
                    <Area
                      type="monotone"
                      dataKey="unsafe_calls"
                      name="Unsafe Calls"
                      stroke="#ef4444"
                      fill="#ef4444"
                      fillOpacity={0.16}
                    />
                  </AreaChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-5">
              <h2 className="text-sm font-semibold text-slate-200 mb-4">Violations by Severity</h2>
              <div className="h-64">
                {data.violations_by_severity.length === 0 ? (
                  <div className="h-full flex items-center justify-center text-xs text-slate-500">
                    No violations detected in this period.
                  </div>
                ) : (
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={data.violations_by_severity}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                      <XAxis dataKey="severity" stroke="#64748b" fontSize={11} />
                      <YAxis stroke="#64748b" fontSize={11} allowDecimals={false} />
                      <Tooltip
                        contentStyle={{
                          backgroundColor: "#0f172a",
                          borderColor: "#334155",
                          borderRadius: "6px",
                          fontSize: "12px",
                        }}
                      />
                      <Bar dataKey="count" name="Findings" radius={[4, 4, 0, 0]}>
                        {data.violations_by_severity.map((entry) => (
                          <Cell key={entry.severity} fill={SEV_COLORS[entry.severity] || "#38bdf8"} />
                        ))}
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                )}
              </div>
            </div>
          </div>

          {/* Category Distribution & Recent Incidents */}
          <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
            <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-5">
              <h2 className="text-sm font-semibold text-slate-200 mb-4">Violations by Category</h2>
              {data.violations_by_category.length === 0 ? (
                <div className="text-xs text-slate-500 py-8 text-center">No violations in selected period.</div>
              ) : (
                <div className="space-y-3">
                  {data.violations_by_category.map((item) => {
                    const max = Math.max(1, ...data.violations_by_category.map((x) => x.count));
                    const pct = Math.round((item.count / max) * 100);
                    return (
                      <div key={item.category}>
                        <div className="flex justify-between text-xs mb-1">
                          <span className="text-slate-300">{formatCategory(item.category)}</span>
                          <span className="font-mono text-slate-400 tabular-nums">{item.count}</span>
                        </div>
                        <div className="h-1.5 rounded bg-slate-800 overflow-hidden">
                          <div className="h-full bg-sky-500/85 rounded" style={{ width: `${pct}%` }} />
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

            <div className="lg:col-span-2 bg-[#0F1623] border border-slate-800/90 rounded-lg p-5">
              <div className="flex items-center justify-between mb-4">
                <h2 className="text-sm font-semibold text-slate-200">Recent High-Risk &amp; Escalated Incidents</h2>
                <span className="text-[11px] text-slate-500">Select a row to inspect or review</span>
              </div>
              {data.recent_incidents.length === 0 ? (
                <div className="text-xs text-slate-500 py-8 text-center">
                  No incidents found for this period.
                </div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead>
                      <tr className="border-b border-slate-800 text-slate-400">
                        <th className="py-2 pr-3 font-medium">Call ID</th>
                        <th className="py-2 pr-3 font-medium">Agent</th>
                        <th className="py-2 pr-3 font-medium">Risk</th>
                        <th className="py-2 pr-3 font-medium">Status</th>
                        <th className="py-2 pr-3 font-medium">Findings</th>
                        <th className="py-2 text-right font-medium">Actions</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/70">
                      {data.recent_incidents.map((inc) => (
                        <tr
                          key={inc.id}
                          tabIndex={0}
                          onClick={() => onSelectCall(inc.call_id)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" || e.key === " ") {
                              e.preventDefault();
                              onSelectCall(inc.call_id);
                            }
                          }}
                          className="hover:bg-slate-800/40 cursor-pointer transition-colors duration-150"
                        >
                          <td className="py-2.5 pr-3 font-mono text-sky-300 whitespace-nowrap">{inc.call_id}</td>
                          <td className="py-2.5 pr-3 font-mono text-slate-300 whitespace-nowrap">{inc.agent_id}</td>
                          <td className="py-2.5 pr-3">
                            <RiskBadge level={inc.risk_level} score={inc.risk_score} />
                          </td>
                          <td className="py-2.5 pr-3">
                            <StatusBadge status={inc.processing_status} />
                          </td>
                          <td className="py-2.5 pr-3 tabular-nums text-slate-300 whitespace-nowrap">
                            {inc.violation_count} ({inc.critical_violation_count} crit)
                          </td>
                          <td className="py-2.5 text-right whitespace-nowrap" onClick={(e) => e.stopPropagation()}>
                            <button
                              type="button"
                              onClick={() => onSelectCall(inc.call_id)}
                              className="px-2 py-1 rounded bg-slate-800 hover:bg-slate-700 text-slate-200 mr-1.5 transition-colors duration-150 cursor-pointer"
                            >
                              Inspect
                            </button>
                            <button
                              type="button"
                              onClick={() => onSelectReview(inc.call_id)}
                              className="px-2 py-1 rounded bg-sky-500/15 hover:bg-sky-500/25 text-sky-300 border border-sky-500/30 transition-colors duration-150 cursor-pointer"
                            >
                              Review
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        </>
      )}
    </div>
  );
}
