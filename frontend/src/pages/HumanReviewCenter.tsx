import { useEffect, useState } from "react";
import { CheckCircle2, Flag, ShieldAlert, XCircle } from "lucide-react";
import { api } from "../services/api";
import type { CallDetail } from "../types";
import {
  RiskBadge,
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

export function HumanReviewCenter({
  initialCallId,
  refreshKey,
  onReviewUpdated,
}: {
  initialCallId?: string | null;
  refreshKey: number;
  onReviewUpdated: () => void;
}) {
  const [queue, setQueue] = useState<CallDetail[]>([]);
  const [history, setHistory] = useState<
    Array<{
      id: string;
      call_record_id: string;
      finding_id: string | null;
      reviewer_id: string;
      reviewer_name: string;
      decision: string;
      comment: string;
      previous_status: string;
      new_status: string;
      created_at: string;
    }>
  >([]);
  const [selected, setSelected] = useState<CallDetail | null>(null);
  const [severityFilter, setSeverityFilter] = useState("");
  const [statusFilter, setStatusFilter] = useState("ACTIVE");
  const [agentFilter, setAgentFilter] = useState("");
  const [reviewerName, setReviewerName] = useState("Principal Safety Reviewer");
  const [comment, setComment] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [confirmResolveOpen, setConfirmResolveOpen] = useState(false);
  const [feedback, setFeedback] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  const loadAll = async (preferredCallId?: string | null) => {
    setLoading(true);
    try {
      const [q, h] = await Promise.all([
        api.getReviewQueue({
          severity: severityFilter || undefined,
          review_status: statusFilter || "ACTIVE",
          agent_id: agentFilter || undefined,
        }),
        api.getReviewHistory(),
      ]);
      setQueue(q);
      setHistory(h);
      const targetId = preferredCallId || selected?.call_id;
      if (targetId) {
        const match = q.find((item) => item.call_id === targetId || item.id === targetId);
        setSelected(match || q[0] || null);
      } else {
        setSelected(q[0] || null);
      }
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to load review queue");
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    loadAll(initialCallId);
  }, [refreshKey, severityFilter, statusFilter, agentFilter, initialCallId]);

  const handleFindingDecision = async (
    callRecordId: string,
    findingId: string,
    decision: "CONFIRMED" | "FALSE_POSITIVE"
  ) => {
    setErrorMsg(null);
    setFeedback(null);
    if (decision === "FALSE_POSITIVE" && comment.trim().length < 3) {
      setErrorMsg("Enter a clear justification (at least 3 characters) before marking a finding as False Positive.");
      return;
    }
    setSubmitting(true);
    try {
      await api.submitReviewAction(callRecordId, {
        reviewer_id: "rev-secops-01",
        reviewer_name: reviewerName.trim() || "Safety Reviewer",
        decision,
        finding_id: findingId,
        comment: comment.trim() || `Verified finding as ${decision}`,
      });
      setComment("");
      setFeedback(`Review saved: finding marked as ${decision}.`);
      onReviewUpdated();
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to submit review decision");
    } finally {
      setSubmitting(false);
    }
  };

  const handleCallDecision = async (
    callRecordId: string,
    decision: "ESCALATED" | "RESOLVED"
  ) => {
    setErrorMsg(null);
    setFeedback(null);
    setSubmitting(true);
    try {
      await api.submitReviewAction(callRecordId, {
        reviewer_id: "rev-secops-01",
        reviewer_name: reviewerName.trim() || "Safety Reviewer",
        decision,
        comment: comment.trim() || `Incident ${decision.toLowerCase()} by reviewer`,
      });
      setComment("");
      setConfirmResolveOpen(false);
      setFeedback(`Incident status updated to ${decision}.`);
      onReviewUpdated();
      await loadAll();
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : "Failed to update incident status");
    } finally {
      setSubmitting(false);
    }
  };

  const selectedReviews = selected
    ? history.filter((h) => h.call_record_id === selected.id)
    : [];

  return (
    <div className="space-y-5">
      <div>
        <h1 className="text-xl font-semibold tracking-tight text-white">Human Review &amp; Escalation Center</h1>
        <p className="text-[13px] text-slate-400 mt-0.5">
          Inspect incident context, escalation records, and findings. Original AI severity and confidence remain preserved.
        </p>
      </div>

      {/* Queue Filters */}
      <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-3.5 grid grid-cols-1 sm:grid-cols-3 gap-3">
        <select
          value={statusFilter}
          onChange={(e) => setStatusFilter(e.target.value)}
          aria-label="Queue scope filter"
          className="px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-slate-200"
        >
          <option value="ACTIVE">Active Pending Cases (Queue)</option>
          <option value="RESOLVED">Resolved Cases</option>
          <option value="ALL">All High-Risk / Escalated Cases</option>
        </select>
        <select
          value={severityFilter}
          onChange={(e) => setSeverityFilter(e.target.value)}
          aria-label="Severity filter"
          className="px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-slate-200"
        >
          <option value="">All Severities</option>
          <option value="critical">Critical</option>
          <option value="high">High</option>
          <option value="medium">Medium</option>
          <option value="low">Low</option>
        </select>
        <select
          value={agentFilter}
          onChange={(e) => setAgentFilter(e.target.value)}
          aria-label="Agent filter"
          className="px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-slate-200"
        >
          <option value="">All Agents</option>
          {AGENT_OPTIONS.map((a) => (
            <option key={a} value={a}>{a}</option>
          ))}
        </select>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-5">
        {/* Queue List */}
        <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-4 space-y-2 max-h-[720px] overflow-y-auto">
          <h2 className="text-sm font-semibold text-slate-200 mb-2">
            {statusFilter === "ACTIVE" ? "Priority Review Queue" : "Filtered Review Cases"} ({queue.length})
          </h2>
          {loading ? (
            <div className="text-xs text-slate-400 py-4">Loading review queue...</div>
          ) : queue.length === 0 ? (
            <div className="text-xs text-slate-500 py-6 text-center">No cases match the current filters.</div>
          ) : (
            queue.map((c) => (
              <button
                key={c.id}
                type="button"
                onClick={() => {
                  setSelected(c);
                  setConfirmResolveOpen(false);
                  setErrorMsg(null);
                  setFeedback(null);
                }}
                className={`w-full text-left p-3 rounded-md border transition-colors duration-150 cursor-pointer ${
                  selected?.id === c.id
                    ? "bg-slate-800/90 border-sky-500/50"
                    : "bg-slate-900/70 border-slate-800 hover:bg-slate-800/40"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono text-xs text-sky-300 font-semibold">{c.call_id}</span>
                  <StatusBadge status={c.processing_status} />
                </div>
                <div className="mt-1.5 flex items-center justify-between text-xs">
                  <span className="text-slate-400 font-mono">{c.agent_id}</span>
                  <RiskBadge level={c.risk_level} score={c.risk_score} />
                </div>
              </button>
            ))
          )}
        </div>

        {/* Active Review Inspector */}
        <div className="lg:col-span-2 space-y-5">
          {selected ? (
            <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-5 space-y-4">
              {/* Incident Header */}
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-800 pb-4">
                <div>
                  <div className="text-[11px] uppercase tracking-wider text-slate-400 font-semibold mb-1">
                    Incident (Call Record)
                  </div>
                  <div className="flex items-center gap-2.5 flex-wrap">
                    <h3 className="text-base font-semibold text-white font-mono">{selected.call_id}</h3>
                    <RiskBadge level={selected.risk_level} score={selected.risk_score} />
                    <StatusBadge status={selected.processing_status} />
                  </div>
                  <p className="text-xs text-slate-400 mt-1">
                    Agent {selected.agent_id} · {selected.findings.length} finding(s) · {selected.escalations.length} escalation(s)
                  </p>
                </div>
                <div className="flex gap-2">
                  <button
                    type="button"
                    disabled={submitting || selected.processing_status === "ESCALATED"}
                    onClick={() => handleCallDecision(selected.id, "ESCALATED")}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-rose-500/15 hover:bg-rose-500/25 disabled:opacity-40 disabled:cursor-not-allowed text-rose-300 border border-rose-500/35 text-xs font-medium transition-colors duration-150 cursor-pointer"
                  >
                    <Flag className="w-3.5 h-3.5" /> Escalate Incident
                  </button>
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={() => {
                      if (selected.critical_violation_count > 0 || selected.risk_score >= 80) {
                        setConfirmResolveOpen(true);
                      } else {
                        handleCallDecision(selected.id, "RESOLVED");
                      }
                    }}
                    className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-md bg-emerald-500/15 hover:bg-emerald-500/25 disabled:opacity-40 disabled:cursor-not-allowed text-emerald-300 border border-emerald-500/35 text-xs font-medium transition-colors duration-150 cursor-pointer"
                  >
                    <CheckCircle2 className="w-3.5 h-3.5" /> Resolve Incident
                  </button>
                </div>
              </div>

              {confirmResolveOpen && (
                <div className="p-3.5 rounded-md bg-amber-500/10 border border-amber-500/35 text-xs text-amber-200 space-y-2">
                  <div className="font-semibold">
                    Confirm Resolution of Critical / High-Risk Incident ({selected.call_id})
                  </div>
                  <p className="text-amber-100/80">
                    Resolving this incident closes open escalation records and finalizes remaining pending findings as CONFIRMED while preserving all original AI records.
                  </p>
                  <div className="flex gap-2">
                    <button
                      type="button"
                      disabled={submitting}
                      onClick={() => handleCallDecision(selected.id, "RESOLVED")}
                      className="px-3 py-1.5 rounded-md bg-emerald-500 hover:bg-emerald-400 disabled:opacity-40 text-slate-950 font-semibold cursor-pointer"
                    >
                      {submitting ? "Resolving..." : "Confirm Resolution"}
                    </button>
                    <button
                      type="button"
                      onClick={() => setConfirmResolveOpen(false)}
                      className="px-3 py-1.5 rounded-md bg-slate-800 hover:bg-slate-700 text-slate-200 cursor-pointer"
                    >
                      Cancel
                    </button>
                  </div>
                </div>
              )}

              {/* Escalations Section */}
              <div className="space-y-2">
                <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  Escalation Records ({selected.escalations.length})
                </h4>
                {selected.escalations.length === 0 ? (
                  <div className="text-xs text-slate-500 bg-slate-900/50 border border-slate-800 rounded-md p-2.5">
                    No formal escalation record triggered yet.
                  </div>
                ) : (
                  <div className="space-y-2">
                    {selected.escalations.map((esc) => (
                      <div key={esc.id} className="p-3 rounded-md bg-slate-900/90 border border-slate-800 text-xs space-y-1">
                        <div className="flex items-center justify-between gap-2">
                          <span className="font-mono text-slate-300">
                            Escalation {esc.id.slice(0, 8)} · Trigger: <strong>{esc.triggered_by}</strong>
                          </span>
                          <StatusBadge status={esc.status} />
                        </div>
                        <p className="text-slate-300">{esc.reason}</p>
                        {esc.resolved_at && (
                          <p className="text-[11px] text-emerald-300">
                            Resolved by {esc.assigned_to} at {new Date(esc.resolved_at).toLocaleString()} — {esc.resolution_notes}
                          </p>
                        )}
                      </div>
                    ))}
                  </div>
                )}
              </div>

              {/* Reviewer Inputs */}
              <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
                <div>
                  <label htmlFor="reviewer-identity" className="block text-xs text-slate-400 mb-1">
                    Reviewer Identity
                  </label>
                  <input
                    id="reviewer-identity"
                    value={reviewerName}
                    onChange={(e) => setReviewerName(e.target.value)}
                    className="w-full px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-white"
                  />
                </div>
                <div>
                  <label htmlFor="reviewer-comment" className="block text-xs text-slate-400 mb-1">
                    Reviewer Comment <span className="text-amber-300">(Required for False Positive)</span>
                  </label>
                  <input
                    id="reviewer-comment"
                    value={comment}
                    onChange={(e) => setComment(e.target.value)}
                    placeholder="Evidence verification notes or false-positive reason..."
                    className="w-full px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-white"
                  />
                </div>
              </div>

              {errorMsg && (
                <div role="alert" className="p-2.5 rounded-md bg-rose-500/10 border border-rose-500/35 text-xs text-rose-300">
                  {errorMsg}
                </div>
              )}
              {feedback && (
                <div role="status" className="p-2.5 rounded-md bg-emerald-500/10 border border-emerald-500/35 text-xs text-emerald-300">
                  {feedback}
                </div>
              )}

              {/* Individual Findings */}
              <div className="space-y-3">
                <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  Individual Findings ({selected.findings.length} — Original AI Severity &amp; Confidence Preserved)
                </h4>
                {selected.findings.map((f) => {
                  const findingReview = selectedReviews.find((r) => r.finding_id === f.id);
                  return (
                    <div key={f.id} className="p-3.5 rounded-md bg-slate-900 border border-slate-800 space-y-2">
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex items-center gap-2 flex-wrap">
                          <SeverityBadge severity={f.original_severity} />
                          <span className="text-sm font-medium text-white">{formatCategory(f.category)}</span>
                          <span className="text-xs font-mono text-slate-400">
                            AI Orig: {f.original_severity} · {(f.original_confidence * 100).toFixed(0)}% · {formatDetectionMethod(f.detection_method, f.rule_id)}
                          </span>
                        </div>
                        <StatusBadge status={f.review_status} />
                      </div>
                      <p className="text-xs text-slate-300">{f.explanation}</p>
                      <div className="text-xs font-mono bg-slate-950 p-2 rounded border border-slate-800 text-slate-300 break-words">
                        “{f.evidence_excerpt}”
                      </div>
                      {findingReview && (
                        <div className="text-[11px] text-slate-400">
                          Reviewed by <strong className="text-slate-200">{findingReview.reviewer_name}</strong> at{" "}
                          <span className="font-mono">{new Date(findingReview.created_at).toLocaleString()}</span>: “{findingReview.comment}”
                        </div>
                      )}
                      <div className="flex gap-2 pt-1">
                        <button
                          type="button"
                          disabled={submitting || f.review_status === "CONFIRMED"}
                          onClick={() => handleFindingDecision(selected.id, f.id, "CONFIRMED")}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-rose-500/15 hover:bg-rose-500/25 disabled:opacity-40 disabled:cursor-not-allowed text-rose-300 border border-rose-500/30 text-xs transition-colors duration-150 cursor-pointer"
                        >
                          <ShieldAlert className="w-3.5 h-3.5" /> Confirm Violation
                        </button>
                        <button
                          type="button"
                          disabled={submitting || f.review_status === "FALSE_POSITIVE"}
                          onClick={() => handleFindingDecision(selected.id, f.id, "FALSE_POSITIVE")}
                          className="inline-flex items-center gap-1 px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-40 disabled:cursor-not-allowed text-slate-200 border border-slate-600 text-xs transition-colors duration-150 cursor-pointer"
                        >
                          <XCircle className="w-3.5 h-3.5" /> Mark False Positive
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          ) : (
            <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-6 text-sm text-slate-400">
              No incidents match the selected review queue filters.
            </div>
          )}

          {/* Review History */}
          <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-5">
            <h3 className="text-sm font-semibold text-slate-200 mb-3">
              Immutable Human Review History ({history.length})
            </h3>
            {history.length === 0 ? (
              <div className="text-xs text-slate-500">No review decisions recorded yet.</div>
            ) : (
              <div className="space-y-2 max-h-60 overflow-y-auto">
                {history.map((h) => (
                  <div key={h.id} className="p-2.5 rounded-md bg-slate-900 border border-slate-800 text-xs flex flex-wrap justify-between gap-2">
                    <div>
                      <span className="font-semibold text-white">{h.reviewer_name}</span>{" "}
                      <span className="text-slate-400">({h.reviewer_id}) recorded</span>{" "}
                      <StatusBadge status={h.decision} />{" "}
                      <span className="text-slate-400 font-mono text-[11px]">
                        [{h.previous_status} → {h.new_status}]
                      </span>{" "}
                      <span className="text-slate-300 ml-1">— {h.comment}</span>
                    </div>
                    <span className="text-slate-500 font-mono">{new Date(h.created_at).toLocaleString()}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
