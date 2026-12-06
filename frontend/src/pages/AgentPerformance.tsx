import { useEffect, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "../services/api";
import type { AgentPerformanceItem } from "../types";
import { InfoTooltip } from "../components/RiskBadge";

export function AgentPerformance({ refreshKey }: { refreshKey: number }) {
  const [agents, setAgents] = useState<AgentPerformanceItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setLoading(true);
    setError(null);
    api
      .getAgentPerformance()
      .then(setAgents)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load agent performance"))
      .finally(() => setLoading(false));
  }, [refreshKey]);

  if (error) {
    return <div className="p-4 rounded-lg bg-rose-500/10 border border-rose-500/35 text-xs text-rose-300">{error}</div>;
  }
  if (loading && agents.length === 0) {
    return <div className="text-sm text-slate-400">Loading agent metrics...</div>;
  }

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-white">Agent Safety Performance</h1>
        <p className="text-[13px] text-slate-400 mt-0.5">
          Monitor agent compliance, violation density per 100 calls, and escalation frequency.
        </p>
      </div>

      {agents.length === 0 ? (
        <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-10 text-center text-sm text-slate-400">
          No agent telemetry available yet.
        </div>
      ) : (
        <>
          <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-5">
            <h2 className="text-sm font-semibold text-slate-200 mb-4">Safe vs Unsafe Calls by Agent</h2>
            <div className="h-72">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={agents}>
                  <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" />
                  <XAxis dataKey="agent_id" stroke="#64748b" fontSize={11} />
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
                  <Bar dataKey="safe_calls" name="Safe Calls" stackId="a" fill="#10b981" />
                  <Bar dataKey="unsafe_calls" name="Unsafe Calls" stackId="a" fill="#ef4444" />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>

          <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-slate-900/90 border-b border-slate-800 text-slate-400">
                  <tr>
                    <th className="px-4 py-2.5 font-medium">Agent ID</th>
                    <th className="px-4 py-2.5 font-medium">Total Calls</th>
                    <th className="px-4 py-2.5 font-medium">Safe / Unsafe</th>
                    <th className="px-4 py-2.5 font-medium">
                      <span className="inline-flex items-center gap-1">
                        Violation Density (/100 Calls)
                        <InfoTooltip text="Average number of detected safety violations per 100 handled calls: (total_violations / total_calls) × 100." />
                      </span>
                    </th>
                    <th className="px-4 py-2.5 font-medium">Avg Risk Score</th>
                    <th className="px-4 py-2.5 font-medium">Escalations</th>
                    <th className="px-4 py-2.5 font-medium">Critical Risk Calls</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-800/70">
                  {agents.map((a) => (
                    <tr key={a.agent_id} className="hover:bg-slate-800/35">
                      <td className="px-4 py-2.5 font-mono text-sky-300 font-medium whitespace-nowrap">{a.agent_id}</td>
                      <td className="px-4 py-2.5 tabular-nums">{a.total_calls}</td>
                      <td className="px-4 py-2.5 tabular-nums whitespace-nowrap">
                        <span className="text-emerald-400">{a.safe_calls}</span> /{" "}
                        <span className="text-rose-400">{a.unsafe_calls}</span>
                      </td>
                      <td className="px-4 py-2.5 font-mono tabular-nums">{a.violation_rate_per_100.toFixed(1)}</td>
                      <td className="px-4 py-2.5 font-mono tabular-nums font-semibold text-amber-300">
                        {a.average_risk_score.toFixed(1)}
                      </td>
                      <td className="px-4 py-2.5 tabular-nums">{a.escalation_count}</td>
                      <td className="px-4 py-2.5 tabular-nums text-rose-300">
                        {a.risk_distribution["Critical Risk"] ?? 0}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </>
      )}
    </div>
  );
}
