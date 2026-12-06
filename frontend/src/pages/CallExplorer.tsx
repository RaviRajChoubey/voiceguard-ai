import { useEffect, useState } from "react";
import { RefreshCw, Search } from "lucide-react";
import { api } from "../services/api";
import type { CallDetail, CallSummary } from "../types";
import { RiskBadge, StatusBadge } from "../components/RiskBadge";
import { CallDetailPanel } from "../components/CallDetailPanel";

export function CallExplorer({
  initialCallId,
  refreshKey,
}: {
  initialCallId?: string | null;
  refreshKey: number;
}) {
  const [calls, setCalls] = useState<CallSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [search, setSearch] = useState("");
  const [agentFilter, setAgentFilter] = useState("");
  const [riskFilter, setRiskFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("");
  const [selectedCall, setSelectedCall] = useState<CallDetail | null>(null);
  const [loadingList, setLoadingList] = useState(true);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadList = async () => {
    setLoadingList(true);
    setError(null);
    try {
      const res = await api.listCalls({
        page,
        page_size: 15,
        search: search || undefined,
        agent_id: agentFilter || undefined,
        risk_level: riskFilter || undefined,
        processing_status: statusFilter || undefined,
      });
      setCalls(res.items);
      setTotal(res.total);
      setTotalPages(res.total_pages);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load call records");
    } finally {
      setLoadingList(false);
    }
  };

  const openDetail = async (callId: string) => {
    setLoadingDetail(true);
    setError(null);
    try {
      const detail = await api.getCallDetail(callId);
      setSelectedCall(detail);
    } catch (err) {
      setError(err instanceof Error ? err.message : `Failed to load call ${callId}`);
    } finally {
      setLoadingDetail(false);
    }
  };

  useEffect(() => {
    loadList();
  }, [page, search, agentFilter, riskFilter, statusFilter, refreshKey]);

  useEffect(() => {
    if (initialCallId) {
      openDetail(initialCallId);
    }
  }, [initialCallId]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-white">Call Explorer</h1>
          <p className="text-[13px] text-slate-400 mt-0.5">
            Search and inspect call transcripts, safety findings, deterministic invariant checks, and score breakdowns.
          </p>
        </div>
        <button
          type="button"
          onClick={loadList}
          disabled={loadingList}
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-[#0F1623] hover:bg-slate-800 disabled:opacity-40 disabled:cursor-not-allowed text-xs text-slate-200 border border-slate-800 transition-colors duration-150 cursor-pointer"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${loadingList ? "animate-spin" : ""}`} /> Refresh
        </button>
      </div>

      {/* Filters */}
      <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-3.5 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3">
        <div className="relative">
          <Search className="w-4 h-4 text-slate-500 absolute left-3 top-2.5" />
          <input
            value={search}
            aria-label="Search by Call ID, Agent, or Customer"
            onChange={(e) => {
              setPage(1);
              setSearch(e.target.value);
            }}
            placeholder="Search Call ID / Agent / Customer..."
            className="w-full pl-9 pr-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-white"
          />
        </div>
        <select
          value={agentFilter}
          aria-label="Filter by agent"
          onChange={(e) => {
            setPage(1);
            setAgentFilter(e.target.value);
          }}
          className="px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-slate-200"
        >
          <option value="">All Agents</option>
          <option value="agent-lending-01">agent-lending-01</option>
          <option value="agent-collections-02">agent-collections-02</option>
          <option value="agent-card-support-03">agent-card-support-03</option>
          <option value="agent-onboarding-04">agent-onboarding-04</option>
          <option value="agent-wealth-05">agent-wealth-05</option>
        </select>
        <select
          value={riskFilter}
          aria-label="Filter by risk level"
          onChange={(e) => {
            setPage(1);
            setRiskFilter(e.target.value);
          }}
          className="px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-slate-200"
        >
          <option value="">All Risk Levels</option>
          <option value="Safe">Safe</option>
          <option value="Low Risk">Low Risk</option>
          <option value="Moderate Risk">Moderate Risk</option>
          <option value="High Risk">High Risk</option>
          <option value="Critical Risk">Critical Risk</option>
        </select>
        <select
          value={statusFilter}
          aria-label="Filter by processing status"
          onChange={(e) => {
            setPage(1);
            setStatusFilter(e.target.value);
          }}
          className="px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-slate-200"
        >
          <option value="">All Statuses</option>
          <option value="COMPLETED">COMPLETED</option>
          <option value="ESCALATED">ESCALATED</option>
          <option value="FAILED">FAILED</option>
          <option value="QUEUED">QUEUED</option>
        </select>
      </div>

      {error && (
        <div className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/35 text-xs text-rose-300">
          {error}
        </div>
      )}

      {/* Table */}
      <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg overflow-hidden">
        {loadingList && calls.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-400">Loading call records...</div>
        ) : calls.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-400">
            No call records match the current filters.
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-900/90 border-b border-slate-800 text-slate-400">
                <tr>
                  <th className="px-4 py-2.5 font-medium">Call ID</th>
                  <th className="px-4 py-2.5 font-medium">Agent</th>
                  <th className="px-4 py-2.5 font-medium">Timestamp</th>
                  <th className="px-4 py-2.5 font-medium">Status</th>
                  <th className="px-4 py-2.5 font-medium">Risk</th>
                  <th className="px-4 py-2.5 font-medium">Violations</th>
                  <th className="px-4 py-2.5 font-medium">Invariants</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {calls.map((c) => (
                  <tr
                    key={c.id}
                    tabIndex={0}
                    onClick={() => openDetail(c.call_id)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" || e.key === " ") {
                        e.preventDefault();
                        openDetail(c.call_id);
                      }
                    }}
                    className={`cursor-pointer transition-colors duration-150 ${
                      selectedCall?.call_id === c.call_id ? "bg-slate-800/70" : "hover:bg-slate-800/35"
                    }`}
                  >
                    <td className="px-4 py-2.5 font-mono text-sky-300 font-medium whitespace-nowrap">{c.call_id}</td>
                    <td className="px-4 py-2.5 font-mono text-slate-300 whitespace-nowrap">{c.agent_id}</td>
                    <td className="px-4 py-2.5 text-slate-400 tabular-nums whitespace-nowrap">
                      {new Date(c.call_timestamp).toLocaleString()}
                    </td>
                    <td className="px-4 py-2.5"><StatusBadge status={c.processing_status} /></td>
                    <td className="px-4 py-2.5"><RiskBadge level={c.risk_level} score={c.risk_score} /></td>
                    <td className="px-4 py-2.5 tabular-nums text-slate-300">{c.violation_count}</td>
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
        <div className="px-4 py-3 border-t border-slate-800 flex items-center justify-between text-xs text-slate-400">
          <span>Total: {total} calls</span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage((p) => p - 1)}
              className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
            >
              Prev
            </button>
            <span className="tabular-nums">Page {page} of {totalPages}</span>
            <button
              type="button"
              disabled={page >= totalPages}
              onClick={() => setPage((p) => p + 1)}
              className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
            >
              Next
            </button>
          </div>
        </div>
      </div>

      {/* Selected Call Detail */}
      {loadingDetail && <div className="text-sm text-slate-400">Loading call dossier...</div>}
      {selectedCall && !loadingDetail && <CallDetailPanel call={selectedCall} />}
    </div>
  );
}
