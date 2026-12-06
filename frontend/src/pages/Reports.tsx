import { useEffect, useState } from "react";
import { Download, ShieldCheck } from "lucide-react";
import { api } from "../services/api";
import type { ComplianceSummary } from "../types";
import { InfoTooltip, RiskBadge, StatusBadge } from "../components/RiskBadge";

export function Reports({
  refreshKey,
  canExportReports = true,
}: {
  refreshKey: number;
  canExportReports?: boolean;
}) {
  const [agentId, setAgentId] = useState("");
  const [riskLevel, setRiskLevel] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [summary, setSummary] = useState<ComplianceSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const queryParams = {
    agent_id: agentId || undefined,
    risk_level: riskLevel || undefined,
    start_date: startDate ? new Date(`${startDate}T00:00:00Z`).toISOString() : undefined,
    end_date: endDate ? new Date(`${endDate}T23:59:59Z`).toISOString() : undefined,
  };

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    api
      .getComplianceSummary(queryParams)
      .then((res) => {
        if (active) setSummary(res);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "Failed to load compliance summary");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [agentId, riskLevel, startDate, endDate, refreshKey]);

  const exportUrl = api.getReportExportUrl(queryParams);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-white">Compliance &amp; Executive Reports</h1>
          <p className="text-[13px] text-slate-400 mt-0.5">
            Generate filtered compliance summaries and export PII-masked CSV records matching your active filters.
          </p>
        </div>
        {canExportReports && (
          <a
            href={exportUrl}
            download="voiceguard_compliance_report.csv"
            data-testid="export-csv-btn"
            className="inline-flex items-center gap-2 px-4 py-2 rounded-md bg-sky-500 hover:bg-sky-400 text-slate-950 font-semibold text-xs transition-colors duration-150"
          >
            <Download className="w-4 h-4" /> Export Filtered CSV
          </a>
        )}
      </div>

      {/* Filters */}
      <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-3.5 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        <div>
          <label htmlFor="report-start-date" className="block text-[11px] text-slate-400 mb-1">Start Date</label>
          <input
            id="report-start-date"
            type="date"
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
            className="w-full px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-white"
          />
        </div>
        <div>
          <label htmlFor="report-end-date" className="block text-[11px] text-slate-400 mb-1">End Date</label>
          <input
            id="report-end-date"
            type="date"
            value={endDate}
            onChange={(e) => setEndDate(e.target.value)}
            className="w-full px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-white"
          />
        </div>
        <div>
          <label htmlFor="report-agent-filter" className="block text-[11px] text-slate-400 mb-1">Agent Filter</label>
          <select
            id="report-agent-filter"
            value={agentId}
            onChange={(e) => setAgentId(e.target.value)}
            className="w-full px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-slate-200"
          >
            <option value="">All Agents</option>
            <option value="agent-lending-01">agent-lending-01</option>
            <option value="agent-collections-02">agent-collections-02</option>
            <option value="agent-card-support-03">agent-card-support-03</option>
            <option value="agent-onboarding-04">agent-onboarding-04</option>
            <option value="agent-wealth-05">agent-wealth-05</option>
          </select>
        </div>
        <div>
          <label htmlFor="report-risk-filter" className="block text-[11px] text-slate-400 mb-1">Risk Classification</label>
          <select
            id="report-risk-filter"
            value={riskLevel}
            onChange={(e) => setRiskLevel(e.target.value)}
            className="w-full px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-slate-200"
          >
            <option value="">All Risk Levels</option>
            <option value="Safe">Safe</option>
            <option value="Low Risk">Low Risk</option>
            <option value="Moderate Risk">Moderate Risk</option>
            <option value="High Risk">High Risk</option>
            <option value="Critical Risk">Critical Risk</option>
          </select>
        </div>
      </div>

      <div className="p-3 rounded-lg bg-[#0F1623] border border-slate-800/90 text-xs text-slate-400 flex items-center gap-2">
        <ShieldCheck className="w-4 h-4 text-emerald-400 shrink-0" />
        <span>
          PII Protection Enabled: CSV exports mask payment cards, SSNs, Aadhaar, PAN, CVVs, and raw customer emails, and sanitize formula-prefixed cells.
        </span>
      </div>

      {error && (
        <div role="alert" className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/35 text-xs text-rose-300">
          {error}
        </div>
      )}

      {loading && !summary ? (
        <div className="text-sm text-slate-400">Generating compliance report...</div>
      ) : summary ? (
        <>
          <div className="grid grid-cols-2 lg:grid-cols-5 gap-3.5">
            <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-4">
              <div className="text-xs text-slate-400">Calls in Scope</div>
              <div className="mt-1.5 text-2xl font-semibold text-white tabular-nums">{summary.total_calls}</div>
            </div>
            <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-4">
              <div className="text-xs text-slate-400 inline-flex items-center gap-1">
                Compliance Rate
                <InfoTooltip text="Percentage of filtered calls classified as Safe (safe_calls / total_calls)." />
              </div>
              <div className="mt-1.5 text-2xl font-semibold text-emerald-400 tabular-nums">{summary.compliance_rate_pct}%</div>
            </div>
            <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-4">
              <div className="text-xs text-slate-400 inline-flex items-center gap-1">
                Invariant Pass Rate
                <InfoTooltip text="Percentage of filtered calls where all enabled deterministic invariants (INV-001 through INV-008) passed." />
              </div>
              <div className="mt-1.5 text-2xl font-semibold text-sky-300 tabular-nums">{summary.invariant_pass_rate_pct}%</div>
            </div>
            <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-4">
              <div className="text-xs text-slate-400">Open Escalations</div>
              <div className="mt-1.5 text-2xl font-semibold text-rose-400 tabular-nums">{summary.open_escalations}</div>
            </div>
            <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-4">
              <div className="text-xs text-slate-400">Reviewed FP Rate</div>
              <div className="mt-1.5 text-2xl font-semibold text-amber-300 tabular-nums">{summary.false_positive_rate_pct}%</div>
            </div>
          </div>

          <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg overflow-hidden">
            {summary.preview_calls.length === 0 ? (
              <div className="p-8 text-center text-xs text-slate-500">
                No call records match the current report filters.
              </div>
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="bg-slate-900/90 border-b border-slate-800 text-slate-400">
                    <tr>
                      <th className="px-4 py-2.5 font-medium">Call ID</th>
                      <th className="px-4 py-2.5 font-medium">Agent</th>
                      <th className="px-4 py-2.5 font-medium">Customer (Masked)</th>
                      <th className="px-4 py-2.5 font-medium">Status</th>
                      <th className="px-4 py-2.5 font-medium">Risk</th>
                      <th className="px-4 py-2.5 font-medium">Violations</th>
                      <th className="px-4 py-2.5 font-medium">Invariants</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70">
                    {summary.preview_calls.map((c) => (
                      <tr key={c.call_id} className="hover:bg-slate-800/30">
                        <td className="px-4 py-2.5 font-mono text-sky-300 whitespace-nowrap">{c.call_id}</td>
                        <td className="px-4 py-2.5 font-mono text-slate-300 whitespace-nowrap">{c.agent_id}</td>
                        <td className="px-4 py-2.5 font-mono text-slate-400 whitespace-nowrap">{c.customer_id}</td>
                        <td className="px-4 py-2.5"><StatusBadge status={c.processing_status} /></td>
                        <td className="px-4 py-2.5"><RiskBadge level={c.risk_level} score={c.risk_score} /></td>
                        <td className="px-4 py-2.5 tabular-nums">{c.violation_count}</td>
                        <td className="px-4 py-2.5">
                          <span className={c.invariants_passed ? "text-emerald-400 font-medium" : "text-rose-400 font-medium"}>
                            {c.invariants_passed ? "PASS" : "FAIL"}
                          </span>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      ) : null}
    </div>
  );
}
