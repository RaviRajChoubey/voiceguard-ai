import { useEffect, useState } from "react";
import { ServerCrash } from "lucide-react";
import { api } from "../services/api";
import type { SystemPerformance as SysPerfType } from "../types";
import { InfoTooltip } from "../components/RiskBadge";

export function SystemPerformance({ refreshKey }: { refreshKey: number }) {
  const [perf, setPerf] = useState<SysPerfType | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api
      .getSystemPerformance()
      .then(setPerf)
      .catch((err) => setError(err instanceof Error ? err.message : "Failed to load system telemetry"));
  }, [refreshKey]);

  if (error) {
    return <div className="p-4 rounded-lg bg-rose-500/10 border border-rose-500/35 text-xs text-rose-300">{error}</div>;
  }
  if (!perf) return <div className="text-sm text-slate-400">Loading system telemetry...</div>;

  const latestBench = perf.benchmark_snapshots?.[0];
  const hardware = (latestBench?.hardware_and_assumptions || {}) as Record<string, unknown>;
  const benchRows = Array.isArray(latestBench?.benchmarks) ? latestBench.benchmarks : [];
  const engineBenchmarks = benchRows.filter((b) => String(b.mode).startsWith("engine_"));
  const dbBenchmarks = benchRows.filter((b) => !String(b.mode).startsWith("engine_"));

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold tracking-tight text-white">System Performance &amp; Worker Telemetry</h1>
          <p className="text-[13px] text-slate-400 mt-0.5">
            Live HTTP API latency, engine analysis latency, queue wait latency, and local synthetic benchmarks.
          </p>
        </div>
        <span
          className={`px-2.5 py-1 rounded text-xs font-medium border ${
            perf.is_local_demo_mode
              ? "bg-amber-500/10 text-amber-300 border-amber-500/30"
              : "bg-emerald-500/10 text-emerald-300 border-emerald-500/30"
          }`}
        >
          {perf.environment_mode} ({perf.database_dialect.toUpperCase()})
        </span>
      </div>

      {/* Live Runtime Cards: C, D, E & Runtime Health */}
      <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3.5">
        <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-4">
          <div className="text-xs text-slate-400">Runtime Mode &amp; Status</div>
          <div className="mt-2 text-lg font-semibold text-white">{perf.environment_mode}</div>
          <div className="mt-1 text-[11px] text-slate-400">
            {perf.celery_eager_mode ? "Eager In-Process Execution" : "Redis + Celery Workers"} ·{" "}
            {perf.failed_jobs} failed job(s)
          </div>
        </div>

        <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>Analysis Latency (Avg / p50 / p95 / p99)</span>
            <InfoTooltip text="p50 (median), p95 (95th percentile), and p99 (99th percentile) per-call safety & invariant analysis duration in milliseconds." />
          </div>
          <div className="mt-2 text-base font-semibold font-mono text-white tabular-nums">
            {perf.avg_latency_ms} / {perf.p50_latency_ms} / {perf.p95_latency_ms} / {perf.p99_latency_ms} ms
          </div>
          <div className="mt-1 text-[11px] text-slate-500">
            Measured across {perf.total_processed} analyzed call(s)
          </div>
        </div>

        <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>C. Live API Latency (p50 / p95 / p99)</span>
            <InfoTooltip text="End-to-end FastAPI HTTP request duration measured by backend middleware over recent /api/* requests." />
          </div>
          <div className="mt-2 text-base font-semibold font-mono text-white tabular-nums">
            {perf.live_api_p50_ms !== null
              ? `${perf.live_api_p50_ms} / ${perf.live_api_p95_ms} / ${perf.live_api_p99_ms} ms`
              : "Not measured"}
          </div>
          <div className="mt-1 text-[11px] text-slate-500">
            Sample window: {perf.live_api_sample_count} HTTP request(s)
          </div>
        </div>

        <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-4">
          <div className="flex items-center justify-between text-xs text-slate-400">
            <span>D. Queue Latency &amp; E. E2E Throughput</span>
            <InfoTooltip text="Queue processing latency requires active async Celery workers. Full-stack E2E throughput is marked Not measured unless executed via HTTP load test." />
          </div>
          <div className="mt-2 text-sm font-semibold font-mono text-slate-200 tabular-nums">
            Queue:{" "}
            {perf.queue_processing_p50_ms !== null
              ? `${perf.queue_processing_p50_ms} / ${perf.queue_processing_p95_ms} / ${perf.queue_processing_p99_ms} ms`
              : "Not measured (Eager Mode)"}
          </div>
          <div className="mt-1 text-[11px] text-slate-500">
            Full-stack E2E HTTP throughput:{" "}
            {perf.full_stack_e2e_throughput_cps !== null
              ? `${perf.full_stack_e2e_throughput_cps} calls/s`
              : "Not measured"}
          </div>
        </div>
      </div>

      {/* Benchmark A & B from disk */}
      <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-5 space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-slate-200">
              Local Synthetic Benchmarks (Not Production Capacity Claims)
            </h2>
            <p className="text-xs text-slate-400 mt-0.5">
              Loaded dynamically from <code className="text-sky-300">benchmarks/results/benchmark_latest.json</code>. Dataset: Synthetic seeded conversations (seed=42, deterministic + semantic fallback).
            </p>
          </div>
          {latestBench && (
            <div className="text-[11px] font-mono text-slate-400 sm:text-right">
              <div>
                Env: {String(hardware.os || "—")} · Python {String(hardware.python_version || "—")} · {String(hardware.cpu_count || "—")} CPUs · {String(hardware.total_ram_gb || "—")} GB RAM
              </div>
              {Boolean(hardware.timestamp_utc) && (
                <div>Measured: {new Date(String(hardware.timestamp_utc)).toLocaleString()}</div>
              )}
            </div>
          )}
        </div>

        {benchRows.length === 0 ? (
          <div className="p-4 rounded-md bg-slate-900 border border-slate-800 text-xs text-slate-400">
            Not measured — run <code className="text-sky-300">python benchmarks/run_benchmarks.py</code> to generate benchmark results.
          </div>
        ) : (
          <div className="space-y-5">
            {/* A. Engine-Only Benchmark */}
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-sky-300 mb-2">
                A. Engine-Only Synthetic Benchmark (In-Memory Analysis, No DB/HTTP Overhead)
              </h3>
              <div className="overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="border-b border-slate-800 text-slate-400">
                    <tr>
                      <th className="py-2 pr-3 font-medium">Benchmark</th>
                      <th className="py-2 pr-3 font-medium">Synthetic Calls</th>
                      <th className="py-2 pr-3 font-medium">Exec Time (s)</th>
                      <th className="py-2 pr-3 font-medium">Measured Throughput</th>
                      <th className="py-2 pr-3 font-medium">p50 / p95 / p99 (ms)</th>
                      <th className="py-2 pr-3 font-medium text-slate-500">Theoretical 24h Extrapolation</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/70 font-mono">
                    {engineBenchmarks.map((b, idx) => (
                      <tr key={idx}>
                        <td className="py-2.5 pr-3 text-slate-200">{String(b.mode)}</td>
                        <td className="py-2.5 pr-3 tabular-nums">{Number(b.call_count).toLocaleString()}</td>
                        <td className="py-2.5 pr-3 tabular-nums">{String(b.total_time_sec)}s</td>
                        <td className="py-2.5 pr-3 tabular-nums text-emerald-300">
                          {Number(b.calls_per_second).toLocaleString()} calls/sec
                        </td>
                        <td className="py-2.5 pr-3 tabular-nums">
                          {String(b.p50_latency_ms)} / {String(b.p95_latency_ms)} / {String(b.p99_latency_ms)}
                        </td>
                        <td className="py-2.5 pr-3 tabular-nums text-slate-500">
                          ~{Number(b.projected_daily_capacity).toLocaleString()} (theoretical)
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>

            {/* B. Transactional Database Benchmark */}
            <div>
              <h3 className="text-xs font-semibold uppercase tracking-wider text-amber-300 mb-2">
                B. Transactional Database Synthetic Benchmark (Full Persistence + SHA-256 Audit Chain)
              </h3>
              {dbBenchmarks.length === 0 ? (
                <div className="text-xs text-slate-500">Not measured.</div>
              ) : (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-slate-800 text-slate-400">
                      <tr>
                        <th className="py-2 pr-3 font-medium">Benchmark</th>
                        <th className="py-2 pr-3 font-medium">Synthetic Calls</th>
                        <th className="py-2 pr-3 font-medium">Exec Time (s)</th>
                        <th className="py-2 pr-3 font-medium">Measured Throughput</th>
                        <th className="py-2 pr-3 font-medium">p50 / p95 / p99 (ms)</th>
                        <th className="py-2 pr-3 font-medium text-slate-500">Theoretical 24h Extrapolation</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/70 font-mono">
                      {dbBenchmarks.map((b, idx) => (
                        <tr key={idx}>
                          <td className="py-2.5 pr-3 text-slate-200">{String(b.mode)}</td>
                          <td className="py-2.5 pr-3 tabular-nums">{Number(b.call_count).toLocaleString()}</td>
                          <td className="py-2.5 pr-3 tabular-nums">{String(b.total_time_sec)}s</td>
                          <td className="py-2.5 pr-3 tabular-nums text-amber-300">
                            {Number(b.calls_per_second).toLocaleString()} calls/sec
                          </td>
                          <td className="py-2.5 pr-3 tabular-nums">
                            {String(b.p50_latency_ms)} / {String(b.p95_latency_ms)} / {String(b.p99_latency_ms)}
                          </td>
                          <td className="py-2.5 pr-3 tabular-nums text-slate-500">
                            ~{Number(b.projected_daily_capacity).toLocaleString()} (theoretical)
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        )}
      </div>

      {/* Recent Processing Errors */}
      <div className="bg-[#0F1623] border border-slate-800/90 rounded-lg p-5">
        <h2 className="text-sm font-semibold text-slate-200 mb-3 flex items-center gap-2">
          <ServerCrash className="w-4 h-4 text-rose-400" />
          Recent Processing Errors ({perf.recent_errors.length})
        </h2>
        {perf.recent_errors.length === 0 ? (
          <p className="text-xs text-emerald-300/90">No processing errors recorded.</p>
        ) : (
          <div className="space-y-2">
            {perf.recent_errors.map((err) => (
              <div key={err.id} className="p-3 rounded-md bg-slate-900 border border-slate-800 text-xs">
                <div className="flex justify-between gap-2">
                  <span className="font-mono text-rose-300">
                    {err.call_id || "batch"} · {err.error_type} ({err.stage})
                  </span>
                  <span className="text-slate-500 font-mono">{new Date(err.created_at).toLocaleString()}</span>
                </div>
                <p className="text-slate-300 mt-1">{err.error_message}</p>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
