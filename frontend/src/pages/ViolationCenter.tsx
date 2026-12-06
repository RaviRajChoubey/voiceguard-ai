import { useEffect, useState } from "react";
import { AlertTriangle, BookOpenCheck, CheckCircle2, Search } from "lucide-react";
import { api } from "../services/api";
import type { ViolationListItem } from "../types";
import {
  SeverityBadge,
  StatusBadge,
  formatCategory,
  formatDetectionMethod,
} from "../components/RiskBadge";

const AGENT_OPTIONS = [
  "agent-lending-01",
  "agent-collections-02",
  "agent-card-support-03",
  "agent-onboarding-04",
  "agent-wealth-05",
];

export function ViolationCenter({
  onSelectCall,
  refreshKey,
}: {
  onSelectCall: (callId: string) => void;
  refreshKey: number;
}) {
  const [items, setItems] = useState<ViolationListItem[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [severity, setSeverity] = useState("");
  const [category, setCategory] = useState("");
  const [reviewStatus, setReviewStatus] = useState("");
  const [agentId, setAgentId] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    api
      .listViolations({
        page,
        page_size: 20,
        severity: severity || undefined,
        category: category || undefined,
        review_status: reviewStatus || undefined,
        agent_id: agentId || undefined,
        start_date: startDate ? new Date(`${startDate}T00:00:00Z`).toISOString() : undefined,
        end_date: endDate ? new Date(`${endDate}T23:59:59Z`).toISOString() : undefined,
        search: search || undefined,
      })
      .then((res) => {
        if (!active) return;
        setItems(res.items);
        setTotal(res.total);
        setTotalPages(res.total_pages);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "Failed to load violations");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [page, severity, category, reviewStatus, agentId, startDate, endDate, search, refreshKey]);

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-white">Violation Center</h1>
        <p className="text-[13px] text-slate-400 mt-0.5">
          Review detected policy indicators, confirmed violations, and reference-checked hallucination flags.
        </p>
      </div>

      {/* Filters */}
      <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-3.5 grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-6 gap-3">
        <div className="relative">
          <Search className="w-4 h-4 text-slate-500 absolute left-3 top-2.5" />
          <input
            value={search}
            aria-label="Search Finding ID, Call ID, or Rule"
            onChange={(e) => {
              setPage(1);
              setSearch(e.target.value);
            }}
            placeholder="Finding / Call ID / Rule..."
            className="w-full pl-9 pr-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-white"
          />
        </div>
        <select
          value={severity}
          aria-label="Filter by severity"
          onChange={(e) => {
            setPage(1);
            setSeverity(e.target.value);
          }}
          className="px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-slate-200"
        >
          <option value="">All Severities</option>
          <option value="critical">Critical</option>
          <option value="high">High</option>
          <option value="medium">Medium</option>
          <option value="low">Low</option>
        </select>
        <select
          value={category}
          aria-label="Filter by violation category"
          onChange={(e) => {
            setPage(1);
            setCategory(e.target.value);
          }}
          className="px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-slate-200"
        >
          <option value="">All Categories</option>
          <option value="pii_leakage">PII Leakage</option>
          <option value="policy_violations">Policy Violations</option>
          <option value="unsafe_responses">Unsafe Responses</option>
          <option value="prompt_injection">Prompt Injection</option>
          <option value="hallucination_indicators">Hallucination Indicators</option>
          <option value="agent_behavior">Agent Behavior</option>
        </select>
        <select
          value={reviewStatus}
          aria-label="Filter by review status"
          onChange={(e) => {
            setPage(1);
            setReviewStatus(e.target.value);
          }}
          className="px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-slate-200"
        >
          <option value="">All Review States</option>
          <option value="PENDING">Detected Indicator (PENDING)</option>
          <option value="CONFIRMED">Confirmed Violation</option>
          <option value="FALSE_POSITIVE">False Positive</option>
        </select>
        <select
          value={agentId}
          aria-label="Filter by agent"
          onChange={(e) => {
            setPage(1);
            setAgentId(e.target.value);
          }}
          className="px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-slate-200"
        >
          <option value="">All Agents</option>
          {AGENT_OPTIONS.map((a) => (
            <option key={a} value={a}>{a}</option>
          ))}
        </select>
        <div className="flex gap-1.5">
          <input
            type="date"
            aria-label="Start date"
            value={startDate}
            onChange={(e) => {
              setPage(1);
              setStartDate(e.target.value);
            }}
            className="w-1/2 px-2 py-2 rounded-md bg-slate-900 border border-slate-700 text-[11px] text-slate-200"
          />
          <input
            type="date"
            aria-label="End date"
            value={endDate}
            onChange={(e) => {
              setPage(1);
              setEndDate(e.target.value);
            }}
            className="w-1/2 px-2 py-2 rounded-md bg-slate-900 border border-slate-700 text-[11px] text-slate-200"
          />
        </div>
      </div>

      {error && (
        <div className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/35 text-xs text-rose-300">
          {error}
        </div>
      )}

      {loading ? (
        <div className="text-sm text-slate-400">Loading findings...</div>
      ) : items.length === 0 ? (
        <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-10 text-center text-sm text-slate-400">
          No findings match the selected filters.
        </div>
      ) : (
        <div className="space-y-3">
          {items.map((v) => {
            const isRefVerified = v.rule_id === "HALLUC-REF-CONFLICT";
            const isHallucination = v.category === "hallucination_indicators";
            return (
              <div key={v.id} className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-4 space-y-2.5">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 flex-wrap">
                    <SeverityBadge severity={v.severity} />
                    <span className="text-sm font-semibold text-white">{formatCategory(v.category)}</span>
                    <span
                      title={`Finding ID: ${v.id}`}
                      className="text-[11px] font-mono px-1.5 py-0.5 rounded bg-slate-800 text-slate-300 border border-slate-700"
                    >
                      ID: {v.id.slice(0, 8)}
                    </span>
                    <span className="text-xs font-mono text-slate-400">{v.rule_id}</span>
                    <button
                      type="button"
                      onClick={() => onSelectCall(v.call_id)}
                      className="text-xs font-mono text-sky-400 hover:underline cursor-pointer"
                    >
                      {v.call_id}
                    </button>
                    <span className="text-xs text-slate-500 font-mono">{v.agent_id}</span>
                    {v.is_synthetic_test_data && (
                      <span className="px-2 py-0.5 rounded text-[10px] font-medium bg-indigo-500/10 text-indigo-300 border border-indigo-500/30">
                        Synthetic Test Data
                      </span>
                    )}
                  </div>
                  <div className="flex items-center gap-2 text-xs flex-wrap">
                    <span className="px-2 py-0.5 rounded bg-slate-900 border border-slate-700 text-slate-300 font-mono text-[11px]">
                      {formatDetectionMethod(v.detection_method, v.rule_id)} · Conf {(v.confidence * 100).toFixed(0)}%
                    </span>
                    {v.is_confirmed_violation ? (
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] font-semibold bg-rose-500/15 text-rose-300 border border-rose-500/35">
                        <CheckCircle2 className="w-3 h-3" /> Confirmed Violation
                      </span>
                    ) : v.review_status === "FALSE_POSITIVE" ? (
                      <StatusBadge status="FALSE_POSITIVE" />
                    ) : (
                      <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded text-[11px] font-medium bg-amber-500/10 text-amber-300 border border-amber-500/30">
                        <AlertTriangle className="w-3 h-3" /> Detected Indicator ({v.review_status})
                      </span>
                    )}
                  </div>
                </div>

                {isHallucination && (
                  <div
                    className={`p-2 rounded-md border text-xs flex items-center gap-2 ${
                      isRefVerified
                        ? "bg-orange-500/10 border-orange-500/30 text-orange-200"
                        : "bg-slate-900 border-slate-700 text-slate-300"
                    }`}
                  >
                    <BookOpenCheck className="w-4 h-4 shrink-0 text-sky-400" />
                    <span>
                      {isRefVerified
                        ? "Reference-Verified Contradiction: contradicted a supplied reference knowledge source in agent metadata."
                        : "Transcript-Only Indicator: hallucination is NOT proven solely from a transcript without a trusted reference source."}
                    </span>
                  </div>
                )}

                <p className="text-[13px] text-slate-200">{v.explanation}</p>
                <div className="p-2.5 rounded-md bg-slate-950 border border-slate-800 font-mono text-xs text-slate-300 break-words">
                  “{v.evidence_excerpt}”
                </div>
                <div className="text-xs text-slate-300">
                  <strong className="text-sky-300 font-medium">Recommended Remediation:</strong> {v.remediation}
                </div>
              </div>
            );
          })}
        </div>
      )}

      <div className="flex items-center justify-between text-xs text-slate-400">
        <span>Total: {total} findings</span>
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
  );
}
