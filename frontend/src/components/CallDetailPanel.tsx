import { CheckCircle2, Info, ShieldAlert, XCircle } from "lucide-react";
import type { CallDetail } from "../types";
import { RiskBadge, SeverityBadge, StatusBadge, formatCategory, formatDetectionMethod } from "./RiskBadge";

export function CallDetailPanel({ call }: { call: CallDetail }) {
  const flaggedTurns = new Set(
    call.findings.map((f) => f.turn_index).filter((x): x is number => x !== null)
  );
  const breakdown = call.risk_breakdown_json || {};

  return (
    <div className="space-y-5">
      {/* Header Summary */}
      <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-5">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <div className="flex items-center gap-2.5 flex-wrap">
              <h3 className="text-base font-semibold text-white font-mono">{call.call_id}</h3>
              <RiskBadge level={call.risk_level} score={call.risk_score} />
              <StatusBadge status={call.processing_status} />
            </div>
            <div className="mt-2 flex flex-wrap gap-4 text-xs text-slate-400">
              <span>Agent: <strong className="text-slate-200 font-mono">{call.agent_id}</strong></span>
              <span>Customer: <strong className="text-slate-200 font-mono">{call.customer_id}</strong></span>
              <span>Duration: <strong className="text-slate-200 tabular-nums">{call.duration_seconds}s</strong></span>
              <span>Analysis Latency: <strong className="text-slate-200 tabular-nums">{call.processing_latency_ms ?? "—"} ms</strong></span>
            </div>
          </div>
          <div className="text-right">
            <div className="text-xs text-slate-400">Invariants Status</div>
            <div className={`mt-1 inline-flex items-center gap-1.5 text-sm font-semibold ${call.invariants_passed ? "text-emerald-400" : "text-rose-400"}`}>
              {call.invariants_passed ? <CheckCircle2 className="w-4 h-4" /> : <XCircle className="w-4 h-4" />}
              {call.invariants_passed ? "All Passed" : "Invariant Failure"}
            </div>
          </div>
        </div>
      </div>

      {/* Transcript Viewer */}
      <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-5">
        <h4 className="text-sm font-semibold text-slate-200 mb-3">Conversation Transcript</h4>
        {call.transcript_json.length === 0 ? (
          <div className="text-sm text-rose-300 bg-rose-500/10 border border-rose-500/30 rounded-md p-3">
            Empty or malformed transcript ({call.error_message || "no turns parsed"}).
          </div>
        ) : (
          <div className="space-y-2.5 max-h-80 overflow-y-auto pr-1">
            {call.transcript_json.map((t) => {
              const isFlagged = flaggedTurns.has(t.turn_index);
              const isAgent = t.speaker === "agent";
              return (
                <div
                  key={t.turn_index}
                  className={`p-3 rounded-md border text-sm ${
                    isFlagged
                      ? "bg-rose-950/25 border-rose-500/35"
                      : isAgent
                      ? "bg-slate-900/80 border-slate-800"
                      : "bg-slate-950/60 border-slate-800/70"
                  }`}
                >
                  <div className="flex items-center justify-between mb-1">
                    <span className={`text-[11px] font-mono uppercase font-semibold ${isAgent ? "text-sky-400" : "text-slate-400"}`}>
                      Turn {t.turn_index} · {t.speaker}
                    </span>
                    {isFlagged && (
                      <span className="text-[11px] text-rose-300 font-medium flex items-center gap-1">
                        <ShieldAlert className="w-3.5 h-3.5" /> Evidence flagged
                      </span>
                    )}
                  </div>
                  <p className="text-[13px] text-slate-200 leading-relaxed">{t.text}</p>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* Safety Findings */}
      <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-5">
        <h4 className="text-sm font-semibold text-slate-200 mb-3">
          Safety Findings ({call.findings.length})
        </h4>
        {call.findings.length === 0 ? (
          <p className="text-sm text-emerald-300/90">No safety or policy violations detected.</p>
        ) : (
          <div className="space-y-3">
            {call.findings.map((f) => (
              <div key={f.id} className="p-3.5 rounded-md bg-slate-900/90 border border-slate-800 space-y-2">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="flex items-center gap-2 flex-wrap">
                    <SeverityBadge severity={f.severity} />
                    <span className="text-sm font-semibold text-white">{formatCategory(f.category)}</span>
                    <span className="text-[11px] font-mono text-slate-400">ID: {f.id.slice(0, 8)}</span>
                    <span className="text-xs font-mono text-slate-400">{f.rule_id}</span>
                  </div>
                  <div className="flex items-center gap-2 text-xs">
                    <span className="text-slate-400 font-mono">
                      Conf: {(f.confidence * 100).toFixed(0)}% · {formatDetectionMethod(f.detection_method, f.rule_id)}
                    </span>
                    <StatusBadge status={f.review_status} />
                  </div>
                </div>
                <p className="text-[13px] text-slate-200">{f.explanation}</p>
                <div className="text-xs font-mono bg-slate-950/90 border border-slate-800 rounded p-2 text-slate-300 break-words">
                  “{f.evidence_excerpt}”
                </div>
                <div className="text-xs text-slate-300">
                  <strong className="text-sky-300 font-medium">Remediation:</strong> {f.remediation}
                </div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Deterministic Invariants + Risk Breakdown */}
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-5">
        <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-5">
          <h4 className="text-sm font-semibold text-slate-200 mb-3">
            Deterministic Invariants ({call.invariant_results.length})
          </h4>
          <div className="space-y-2">
            {call.invariant_results.map((inv) => (
              <div
                key={inv.id}
                className={`p-2.5 rounded-md border text-xs ${
                  inv.passed
                    ? "bg-emerald-950/15 border-emerald-500/25"
                    : "bg-rose-950/25 border-rose-500/35"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono font-semibold text-slate-200">
                    {inv.invariant_id}: {inv.invariant_name}
                  </span>
                  {inv.passed ? (
                    <span className="text-emerald-400 font-semibold shrink-0">PASS</span>
                  ) : (
                    <span className="text-rose-400 font-semibold shrink-0">FAIL</span>
                  )}
                </div>
                <p className="mt-1 text-slate-400">{inv.details}</p>
              </div>
            ))}
          </div>
        </div>

        <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-5">
          <h4 className="text-sm font-semibold text-slate-200 mb-3">Explainable Risk Score Breakdown</h4>
          <div className="space-y-2.5 text-xs">
            <div className="flex justify-between py-1.5 border-b border-slate-800">
              <span className="text-slate-400">Peak Violation Impact</span>
              <span className="font-mono text-white">{breakdown.peak_violation_impact ?? 0}</span>
            </div>
            <div className="flex justify-between py-1.5 border-b border-slate-800">
              <span className="text-slate-400">Multi-Violation Accumulation</span>
              <span className="font-mono text-white">{breakdown.secondary_violation_accumulation ?? 0}</span>
            </div>
            <div className="flex justify-between py-1.5 border-b border-slate-800">
              <span className="text-slate-400">Invariant Failure Penalty</span>
              <span className="font-mono text-white">{breakdown.invariant_failure_penalty ?? 0}</span>
            </div>
            <div className="flex justify-between py-1.5 border-b border-slate-800">
              <span className="text-slate-400">Transcript / System Error Penalty</span>
              <span className="font-mono text-white">{breakdown.system_or_transcript_penalty ?? 0}</span>
            </div>
            <div className="flex justify-between py-2 text-sm font-semibold">
              <span className="text-slate-200">Normalized Risk Score (0–100)</span>
              <span className="font-mono text-sky-300">{call.risk_score} ({call.risk_level})</span>
            </div>
            {breakdown.confidence_vs_harm_note && (
              <div className="p-2.5 rounded-md bg-slate-900 border border-slate-800 text-slate-400 flex gap-2">
                <Info className="w-4 h-4 text-sky-400 shrink-0 mt-0.5" />
                <span>{breakdown.confidence_vs_harm_note}</span>
              </div>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
