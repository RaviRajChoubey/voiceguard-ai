import { useEffect, useState } from "react";
import { CheckCircle2, Info, Search, ShieldAlert, ShieldCheck } from "lucide-react";
import { api } from "../services/api";
import type { AuditLogEntry, AuditVerification } from "../types";

export function AuditLogs({ refreshKey }: { refreshKey: number }) {
  const [logs, setLogs] = useState<AuditLogEntry[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [totalPages, setTotalPages] = useState(1);
  const [eventType, setEventType] = useState("");
  const [callId, setCallId] = useState("");
  const [actor, setActor] = useState("");
  const [verification, setVerification] = useState<AuditVerification | null>(null);
  const [verifying, setVerifying] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    api
      .listAuditLogs({
        page,
        page_size: 25,
        event_type: eventType || undefined,
        call_id: callId || undefined,
        actor: actor || undefined,
      })
      .then((res) => {
        if (!active) return;
        setLogs(res.items);
        setTotal(res.total);
        setTotalPages(res.total_pages);
      })
      .catch((err) => {
        if (active) setError(err instanceof Error ? err.message : "Failed to load audit logs");
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [page, eventType, callId, actor, refreshKey]);

  const handleVerify = async () => {
    setVerifying(true);
    setError(null);
    try {
      const res = await api.verifyAuditChain();
      setVerification(res);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to verify audit chain");
    } finally {
      setVerifying(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-white">Tamper-Evident Audit Logs</h1>
          <p className="text-[13px] text-slate-400 mt-0.5">
            Append-only SHA-256 hash-chained ledger. Verification recomputes every record hash and sequence link.
          </p>
        </div>
        <button
          type="button"
          onClick={handleVerify}
          disabled={verifying}
          data-testid="verify-audit-chain-btn"
          className="inline-flex items-center gap-2 px-4 py-2 rounded-md bg-sky-500 hover:bg-sky-400 disabled:opacity-40 disabled:cursor-not-allowed text-slate-950 font-semibold text-xs transition-colors duration-150 cursor-pointer"
        >
          <ShieldCheck className="w-4 h-4" />
          {verifying ? "Verifying Chain..." : "Verify Hash Chain Integrity"}
        </button>
      </div>

      <div className="p-3 rounded-lg bg-[#0F1623] border border-slate-800/90 text-xs text-slate-400 flex items-center gap-2">
        <Info className="w-4 h-4 text-sky-400 shrink-0" />
        <span>
          This ledger is <strong className="text-slate-200">tamper-evident and append-only</strong>: SHA-256 chaining detects altered payloads, actors, or sequence gaps upon verification (database access controls prevent unauthorized writes).
        </span>
      </div>

      {verification && (
        <div
          data-testid="audit-verification-banner"
          role="status"
          className={`p-4 rounded-lg border text-xs space-y-1.5 ${
            verification.verified
              ? "bg-emerald-500/10 border-emerald-500/35 text-emerald-200"
              : "bg-rose-500/15 border-rose-500/40 text-rose-200"
          }`}
        >
          <div className="flex items-center gap-2.5">
            {verification.verified ? (
              <CheckCircle2 className="w-5 h-5 text-emerald-400 shrink-0" />
            ) : (
              <ShieldAlert className="w-5 h-5 text-rose-400 shrink-0" />
            )}
            <div className="font-semibold">
              {verification.verified
                ? `Cryptographic Hash Chain Verified — ${verification.checked_events} / ${verification.total_events} records intact`
                : `Tamper Alert: ${verification.broken_links.length} broken hash-chain link(s) detected (First invalid sequence #: ${verification.first_invalid_sequence_num ?? "unknown"})`}
            </div>
          </div>
          <div className="flex flex-wrap gap-4 font-mono text-[11px] opacity-85 pl-7">
            <span>Verified at: {new Date(verification.verified_at).toLocaleString()}</span>
            {verification.latest_hash && <span>Head SHA-256: {verification.latest_hash}</span>}
          </div>
        </div>
      )}

      {error && (
        <div role="alert" className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/35 text-xs text-rose-300">
          {error}
        </div>
      )}

      <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-3.5 grid grid-cols-1 sm:grid-cols-3 gap-3">
        <div className="relative">
          <Search className="w-4 h-4 text-slate-500 absolute left-3 top-2.5" />
          <input
            value={callId}
            aria-label="Filter by Call ID"
            onChange={(e) => {
              setPage(1);
              setCallId(e.target.value);
            }}
            placeholder="Filter by Call ID..."
            className="w-full pl-9 pr-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-white"
          />
        </div>
        <input
          value={actor}
          aria-label="Filter by Actor"
          onChange={(e) => {
            setPage(1);
            setActor(e.target.value);
          }}
          placeholder="Filter by Actor (e.g. demo-seeder, rev-secops-01)..."
          className="w-full px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-white"
        />
        <select
          value={eventType}
          aria-label="Filter by Event Type"
          onChange={(e) => {
            setPage(1);
            setEventType(e.target.value);
          }}
          className="px-3 py-2 rounded-md bg-slate-900 border border-slate-700 text-xs text-slate-200"
        >
          <option value="">All Event Types</option>
          <option value="CALL_INGESTED">CALL_INGESTED</option>
          <option value="CALL_ANALYZED">CALL_ANALYZED</option>
          <option value="CALL_ANALYSIS_FAILED">CALL_ANALYSIS_FAILED</option>
          <option value="ESCALATION_TRIGGERED">ESCALATION_TRIGGERED</option>
          <option value="ESCALATION_UPDATED">ESCALATION_UPDATED</option>
          <option value="HUMAN_REVIEW_RECORDED">HUMAN_REVIEW_RECORDED</option>
          <option value="POLICY_VERSION_CREATED">POLICY_VERSION_CREATED</option>
          <option value="BATCH_INGESTED">BATCH_INGESTED</option>
          <option value="PROCESSING_ERROR">PROCESSING_ERROR</option>
        </select>
      </div>

      <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg overflow-hidden">
        {loading ? (
          <div className="p-6 text-xs text-slate-400">Loading audit events...</div>
        ) : logs.length === 0 ? (
          <div className="p-8 text-center text-xs text-slate-500">No audit events match the selected filters.</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-slate-900/90 border-b border-slate-800 text-slate-400">
                <tr>
                  <th className="px-4 py-2.5 font-medium">Seq #</th>
                  <th className="px-4 py-2.5 font-medium">Event Type</th>
                  <th className="px-4 py-2.5 font-medium">Call ID / Entity</th>
                  <th className="px-4 py-2.5 font-medium">Actor</th>
                  <th className="px-4 py-2.5 font-medium">Previous Hash</th>
                  <th className="px-4 py-2.5 font-medium">Record SHA-256</th>
                  <th className="px-4 py-2.5 font-medium">Timestamp</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/70">
                {logs.map((l) => (
                  <tr key={l.id} className="hover:bg-slate-800/35">
                    <td className="px-4 py-2.5 font-mono text-slate-400 tabular-nums">#{l.sequence_num}</td>
                    <td className="px-4 py-2.5 font-mono text-sky-300 font-medium">{l.event_type}</td>
                    <td className="px-4 py-2.5 font-mono text-slate-200">{l.call_id || l.entity_id.slice(0, 12)}</td>
                    <td className="px-4 py-2.5 text-slate-300">{l.actor}</td>
                    <td className="px-4 py-2.5 font-mono text-[11px] text-slate-500" title={l.previous_hash}>
                      {l.previous_hash.slice(0, 12)}…
                    </td>
                    <td className="px-4 py-2.5 font-mono text-[11px] text-slate-400" title={l.record_hash}>
                      {l.record_hash.slice(0, 16)}…
                    </td>
                    <td className="px-4 py-2.5 text-slate-400 tabular-nums whitespace-nowrap">
                      {new Date(l.created_at).toLocaleString()}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="px-4 py-3 border-t border-slate-800 flex items-center justify-between text-xs text-slate-400">
          <span>Total: {total} append-only audit events</span>
          <div className="flex items-center gap-2">
            <button
              type="button"
              disabled={page <= 1}
              onClick={() => setPage((p) => p - 1)}
              className="px-2.5 py-1 rounded bg-slate-800 hover:bg-slate-700 disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
            >
              Prev
            </button>
            <span>Page {page} of {totalPages}</span>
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
    </div>
  );
}
