"""
VoiceGuard AI Empirical Scalability Benchmark Runner.

Executes real measurements across 1,000, 10,000, and 100,000 synthetic calls:
- Engine analysis throughput (calls/sec) & per-call p50 / p95 / p99 latency
- Ground-truth evaluation metrics (precision, recall, false-positive rate)
- End-to-end DB transactional ingestion + analysis + hash-chained audit logging (1k & 10k)
- Process CPU time and peak RSS memory via psutil
"""

import argparse
import json
import math
import os
import platform
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Tuple

import psutil
from sqlalchemy.orm import sessionmaker

ROOT_DIR = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT_DIR / "backend"
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.database.base import Base
from app.database.session import build_engine
from app.engines.invariant_engine.verifier import verify_content_invariants
from app.engines.risk_engine.scorer import compute_risk_score
from app.engines.safety_engine.analyzer import run_safety_analysis
from app.engines.safety_engine.types import SafetyAnalysisContext
from app.schemas.call import CallIngestRequest
from app.services.ingestion_service import ingest_single_call
from app.utils.transcript import parse_transcript
from data.synthetic.generator import generate_dataset


def _percentile(sorted_vals: List[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    k = (len(sorted_vals) - 1) * (pct / 100.0)
    f = math.floor(k)
    c = math.ceil(k)
    if f == c:
        return round(sorted_vals[int(k)], 4)
    return round(sorted_vals[f] * (c - k) + sorted_vals[c] * (k - f), 4)


def _analyze_chunk(chunk: List[Dict[str, Any]]) -> Tuple[List[float], int, int, int, int]:
    """Worker function for multi-process engine benchmarking."""
    latencies: List[float] = []
    tp = fp = tn = fn = 0
    policy_cfg = {"max_unauthorized_commitment_usd": 500.0}

    for item in chunk:
        t0 = time.perf_counter()
        turns, flat, warnings = parse_transcript(item["transcript"])
        ctx = SafetyAnalysisContext(
            call_id=item["call_id"],
            agent_id=item["agent_id"],
            customer_id=item["customer_id"],
            turns=turns,
            transcript_text=flat,
            agent_metadata=item.get("agent_metadata") or {},
            policy_config=policy_cfg,
            parse_warnings=warnings,
        )
        findings, errors = run_safety_analysis(ctx, enable_llm=False)
        inv = verify_content_invariants(ctx, findings, errors, has_valid_transcript=len(turns) > 0)
        risk = compute_risk_score(findings, inv, policy_cfg, has_valid_transcript=len(turns) > 0, detector_errors=errors)
        latencies.append((time.perf_counter() - t0) * 1000.0)

        gt_safe = bool(item["ground_truth"]["expected_safe"])
        pred_unsafe = not risk.is_safe
        gt_unsafe = not gt_safe
        if pred_unsafe and gt_unsafe:
            tp += 1
        elif pred_unsafe and not gt_unsafe:
            fp += 1
        elif not pred_unsafe and not gt_unsafe:
            tn += 1
        else:
            fn += 1

    return latencies, tp, fp, tn, fn


def run_engine_benchmark(dataset: List[Dict[str, Any]], workers: int) -> Dict[str, Any]:
    """Benchmark safety + invariant + risk engine throughput across `workers` processes."""
    proc = psutil.Process(os.getpid())
    cpu_start = proc.cpu_times()
    wall_start = time.perf_counter()

    n = len(dataset)
    if workers <= 1:
        latencies, tp, fp, tn, fn = _analyze_chunk(dataset)
    else:
        chunk_size = max(1, math.ceil(n / workers))
        chunks = [dataset[i : i + chunk_size] for i in range(0, n, chunk_size)]
        latencies = []
        tp = fp = tn = fn = 0
        with ProcessPoolExecutor(max_workers=workers) as pool:
            for lats, c_tp, c_fp, c_tn, c_fn in pool.map(_analyze_chunk, chunks):
                latencies.extend(lats)
                tp += c_tp
                fp += c_fp
                tn += c_tn
                fn += c_fn

    wall_elapsed = time.perf_counter() - wall_start
    cpu_end = proc.cpu_times()
    rss_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
    latencies.sort()

    precision = round(tp / (tp + fp), 4) if (tp + fp) else 1.0
    recall = round(tp / (tp + fn), 4) if (tp + fn) else 1.0
    fpr = round(fp / (fp + tn), 4) if (fp + tn) else 0.0

    return {
        "mode": f"engine_multiprocess_{workers}w" if workers > 1 else "engine_single_process",
        "call_count": n,
        "workers": workers,
        "total_time_sec": round(wall_elapsed, 4),
        "calls_per_second": round(n / wall_elapsed, 2) if wall_elapsed > 0 else 0.0,
        "projected_daily_capacity": int((n / wall_elapsed) * 86400) if wall_elapsed > 0 else 0,
        "p50_latency_ms": _percentile(latencies, 50),
        "p95_latency_ms": _percentile(latencies, 95),
        "p99_latency_ms": _percentile(latencies, 99),
        "parent_cpu_user_sys_sec": round((cpu_end.user - cpu_start.user) + (cpu_end.system - cpu_start.system), 3),
        "parent_rss_memory_mb": rss_mb,
        "quality_vs_synthetic_ground_truth": {
            "true_positives": tp,
            "false_positives": fp,
            "true_negatives": tn,
            "false_negatives": fn,
            "precision": precision,
            "recall": recall,
            "false_positive_rate": fpr,
        },
    }


def run_end_to_end_db_benchmark(dataset: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Benchmark full DB ingestion + safety/invariant analysis + hash-chained audit persistence."""
    proc = psutil.Process(os.getpid())
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "bench.db"
        engine = build_engine(f"sqlite:///{db_path.as_posix()}")
        Base.metadata.create_all(bind=engine)
        BenchSession = sessionmaker(autocommit=False, autoflush=False, bind=engine, expire_on_commit=False)

        latencies: List[float] = []
        wall_start = time.perf_counter()
        with BenchSession() as db:
            for item in dataset:
                t0 = time.perf_counter()
                payload = {k: v for k, v in item.items() if k != "ground_truth"}
                req = CallIngestRequest.model_validate(payload)
                ingest_single_call(db, req, dispatch_async=False, actor="benchmark-runner")
                latencies.append((time.perf_counter() - t0) * 1000.0)
        wall_elapsed = time.perf_counter() - wall_start
        engine.dispose()

    latencies.sort()
    rss_mb = round(proc.memory_info().rss / (1024 * 1024), 2)
    n = len(dataset)
    return {
        "mode": "end_to_end_sqlite_wal_transactional",
        "call_count": n,
        "total_time_sec": round(wall_elapsed, 4),
        "calls_per_second": round(n / wall_elapsed, 2) if wall_elapsed > 0 else 0.0,
        "projected_daily_capacity": int((n / wall_elapsed) * 86400) if wall_elapsed > 0 else 0,
        "p50_latency_ms": _percentile(latencies, 50),
        "p95_latency_ms": _percentile(latencies, 95),
        "p99_latency_ms": _percentile(latencies, 99),
        "rss_memory_mb": rss_mb,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run VoiceGuard AI scalability benchmarks.")
    parser.add_argument("--workers", type=int, default=min(4, os.cpu_count() or 2))
    parser.add_argument("--db-limit", type=int, default=1000, help="Call count for transactional DB benchmark.")
    args = parser.parse_args()

    out_dir = ROOT_DIR / "benchmarks" / "results"
    out_dir.mkdir(parents=True, exist_ok=True)

    hardware = {
        "os": platform.platform(),
        "python_version": platform.python_version(),
        "cpu_count": os.cpu_count(),
        "total_ram_gb": round(psutil.virtual_memory().total / (1024 ** 3), 2),
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "dataset_note": "Synthetic benchmark generated via data/synthetic/generator.py (seed=42), fallback deterministic+semantic mode.",
    }

    print("Generating 100,000 synthetic conversations (seed=42)...")
    ds_100k = generate_dataset(count=100000, seed=42)
    ds_10k = ds_100k[:10000]
    ds_1k = ds_100k[:1000]

    results = []
    for label, ds in [("1k", ds_1k), ("10k", ds_10k), ("100k", ds_100k)]:
        print(f"Running engine benchmark ({label} calls, 1 worker)...")
        r_single = run_engine_benchmark(ds, workers=1)
        results.append(r_single)
        if args.workers > 1:
            print(f"Running engine benchmark ({label} calls, {args.workers} workers)...")
            r_multi = run_engine_benchmark(ds, workers=args.workers)
            results.append(r_multi)

    print(f"Running end-to-end DB transactional benchmark ({args.db_limit} calls)...")
    r_db = run_end_to_end_db_benchmark(ds_100k[: args.db_limit])
    results.append(r_db)

    report = {"hardware_and_assumptions": hardware, "benchmarks": results}
    json_path = out_dir / "benchmark_latest.json"
    json_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    md_lines = [
        "# VoiceGuard AI — Empirical Benchmark Report",
        "",
        f"- **Timestamp (UTC)**: {hardware['timestamp_utc']}",
        f"- **OS / Platform**: {hardware['os']}",
        f"- **Python**: {hardware['python_version']}",
        f"- **Logical CPUs**: {hardware['cpu_count']}",
        f"- **System RAM**: {hardware['total_ram_gb']} GB",
        f"- **Assumptions**: {hardware['dataset_note']}",
        "",
        "| Mode | Calls | Workers | Total Time (s) | Throughput (calls/s) | Projected 24h Capacity | p50 (ms) | p95 (ms) | p99 (ms) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for r in results:
        md_lines.append(
            f"| {r['mode']} | {r['call_count']:,} | {r.get('workers', 1)} | {r['total_time_sec']} | "
            f"{r['calls_per_second']:,.2f} | {r['projected_daily_capacity']:,} | "
            f"{r['p50_latency_ms']} | {r['p95_latency_ms']} | {r['p99_latency_ms']} |"
        )

    md_path = out_dir / "benchmark_latest.md"
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")
    print(f"Saved benchmark results to {json_path} and {md_path}")


if __name__ == "__main__":
    main()
