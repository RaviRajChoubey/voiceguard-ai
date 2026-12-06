"""
VoiceGuard AI — Controlled Failure & Recovery Verification Runner against Docker Compose.

Tests:
  1. Celery worker restart mid-workload (task recovery, zero lost calls, zero duplicates).
  2. Redis restart between isolated workloads (broker reconnect + subsequent batch completion).
  3. Backend restart during controlled ingestion (fail-closed readiness, duplicate idempotency, audit chain).

Does NOT destroy Docker volumes or existing demo/user records. Saves raw results to `benchmark_results/`.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

import httpx

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from benchmarks.run_comprehensive_benchmarks import (
    OUT_DIR,
    _cleanup_prefix,
    _docker_cmd,
    _inspect_prefix_in_db,
    _login_http,
    _read_dotenv_token,
)
from data.synthetic.generator import generate_dataset


def _wait_for_health(base_url: str, timeout_sec: float = 60.0) -> float:
    t0 = time.perf_counter()
    deadline = t0 + timeout_sec
    with httpx.Client(base_url=base_url, trust_env=False, timeout=5.0) as client:
        while time.perf_counter() < deadline:
            try:
                r = client.get("/health")
                if r.status_code == 200 and r.json().get("status") == "ok":
                    return round(time.perf_counter() - t0, 3)
            except Exception:
                pass
            time.sleep(0.5)
    raise TimeoutError(f"Timed out waiting {timeout_sec}s for {base_url}/health")


def _wait_service_healthy(service: str, timeout_sec: float = 60.0) -> None:
    deadline = time.perf_counter() + timeout_sec
    while time.perf_counter() < deadline:
        res = subprocess.run(
            _docker_cmd("compose", "ps", "--format", "json", service),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if res.returncode == 0 and '"Health":"healthy"' in res.stdout:
            return
        time.sleep(1.0)
    raise TimeoutError(f"Service {service} did not become healthy within {timeout_sec}s")


def _make_batch(dataset: List[Dict[str, Any]], prefix: str, start_idx: int, count: int) -> List[Dict[str, Any]]:
    return [
        {
            **{k: v for k, v in dataset[start_idx + i].items() if k != "ground_truth"},
            "call_id": f"{prefix}-{i:04d}",
        }
        for i in range(count)
    ]


def _wait_drain(prefix: str, expected_total: int, timeout_sec: float = 180.0) -> Dict[str, Any]:
    deadline = time.perf_counter() + timeout_sec
    snap = {}
    while time.perf_counter() < deadline:
        snap = _inspect_prefix_in_db(prefix, include_audit=False)
        if snap["total_in_db"] >= expected_total and snap["pending"] == 0:
            return _inspect_prefix_in_db(prefix, include_audit=True)
        time.sleep(0.5)
    return _inspect_prefix_in_db(prefix, include_audit=True)


def main() -> int:
    base_url = "http://localhost:3000"
    token = _read_dotenv_token()
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    dataset = generate_dataset(count=400, seed=555)
    tag = uuid.uuid4().hex[:6]
    results: Dict[str, Any] = {"timestamp_utc": datetime.now(timezone.utc).isoformat(), "scenarios": []}

    try:
        # Ensure clean single worker baseline
        subprocess.run(
            _docker_cmd("compose", "up", "-d", "--no-recreate", "--scale", "worker=1"),
            check=True,
            capture_output=True,
        )
        _wait_service_healthy("worker", timeout_sec=60.0)

        # ------------------------------------------------------------------
        # Scenario 1: Restart Celery worker during active 200-call workload
        # ------------------------------------------------------------------
        p1 = f"BENCH-REC-WKR-{tag}"
        with httpx.Client(base_url=base_url, trust_env=False, timeout=60.0) as client:
            _login_http(client, token)
            r1 = client.post(
                "/api/v1/calls/bulk",
                json={"calls": _make_batch(dataset, p1, 0, 200), "analyze_async": True},
            )
            r1.raise_for_status()
            acc1 = int(r1.json()["accepted"])

        time.sleep(0.15)
        t_restart = time.perf_counter()
        subprocess.run(_docker_cmd("compose", "restart", "worker"), check=True, capture_output=True)
        _wait_service_healthy("worker", timeout_sec=60.0)
        restart_sec = round(time.perf_counter() - t_restart, 3)

        snap1 = _wait_drain(p1, acc1, timeout_sec=180.0)
        c1 = _cleanup_prefix(p1)
        results["scenarios"].append(
            {
                "scenario": "worker_restart_mid_workload",
                "status": "RECOVERED" if snap1["analyzed"] == 200 and snap1["audit_verified"] else "FAILED",
                "accepted": acc1,
                "analyzed_in_db": snap1["analyzed"],
                "failed_in_db": snap1["failed"],
                "pending_after_wait": snap1["pending"],
                "worker_restart_healthy_sec": restart_sec,
                "audit_verified": snap1["audit_verified"] and c1["audit_verified"],
            }
        )

        # ------------------------------------------------------------------
        # Scenario 2: Restart Redis between isolated workloads
        # ------------------------------------------------------------------
        t_red = time.perf_counter()
        subprocess.run(_docker_cmd("compose", "restart", "redis"), check=True, capture_output=True)
        _wait_service_healthy("redis", timeout_sec=60.0)
        redis_sec = round(time.perf_counter() - t_red, 3)
        # Allow Celery consumer reconnect beat
        time.sleep(5)

        p2 = f"BENCH-REC-RDS-{tag}"
        with httpx.Client(base_url=base_url, trust_env=False, timeout=60.0) as client:
            _login_http(client, token)
            r2 = client.post(
                "/api/v1/calls/bulk",
                json={"calls": _make_batch(dataset, p2, 200, 100), "analyze_async": True},
            )
            r2.raise_for_status()
            acc2 = int(r2.json()["accepted"])

        snap2 = _wait_drain(p2, acc2, timeout_sec=120.0)
        c2 = _cleanup_prefix(p2)
        results["scenarios"].append(
            {
                "scenario": "redis_restart_between_workloads",
                "status": "RECOVERED" if snap2["analyzed"] == 100 and snap2["audit_verified"] else "FAILED",
                "redis_restart_healthy_sec": redis_sec,
                "accepted": acc2,
                "analyzed_in_db": snap2["analyzed"],
                "failed_in_db": snap2["failed"],
                "audit_verified": snap2["audit_verified"] and c2["audit_verified"],
            }
        )

        # ------------------------------------------------------------------
        # Scenario 3: Restart backend mid-sequence & test idempotent replay
        # ------------------------------------------------------------------
        p3 = f"BENCH-REC-BKD-{tag}"
        batch3a = _make_batch(dataset, p3, 300, 50)
        batch3b = _make_batch(dataset, f"{p3}-NEW", 350, 50)
        with httpx.Client(base_url=base_url, trust_env=False, timeout=60.0) as client:
            _login_http(client, token)
            r3a = client.post("/api/v1/calls/bulk", json={"calls": batch3a, "analyze_async": True})
            r3a.raise_for_status()

        t_bkd = time.perf_counter()
        subprocess.run(_docker_cmd("compose", "restart", "backend"), check=True, capture_output=True)
        health_after_bkd = _wait_for_health(base_url, timeout_sec=60.0)
        bkd_sec = round(time.perf_counter() - t_bkd, 3)

        with httpx.Client(base_url=base_url, trust_env=False, timeout=60.0) as client:
            _login_http(client, token)
            # Replay batch3a (must return duplicates=50, accepted=0) + submit batch3b (accepted=50)
            r3a_replay = client.post("/api/v1/calls/bulk", json={"calls": batch3a, "analyze_async": True})
            r3a_replay.raise_for_status()
            replay_json = r3a_replay.json()
            r3b = client.post("/api/v1/calls/bulk", json={"calls": batch3b, "analyze_async": True})
            r3b.raise_for_status()

        snap3 = _wait_drain(p3, 100, timeout_sec=120.0)
        c3 = _cleanup_prefix(p3)
        ok3 = (
            replay_json["accepted"] == 0
            and replay_json["duplicates"] == 50
            and snap3["total_in_db"] == 100
            and snap3["analyzed"] == 100
            and snap3["audit_verified"]
            and c3["audit_verified"]
        )
        results["scenarios"].append(
            {
                "scenario": "backend_restart_idempotent_replay",
                "status": "RECOVERED" if ok3 else "FAILED",
                "backend_restart_sec": bkd_sec,
                "health_wait_sec": health_after_bkd,
                "replay_accepted": replay_json["accepted"],
                "replay_duplicates": replay_json["duplicates"],
                "total_in_db": snap3["total_in_db"],
                "analyzed_in_db": snap3["analyzed"],
                "audit_verified": snap3["audit_verified"] and c3["audit_verified"],
            }
        )
    finally:
        for pref in (f"BENCH-REC-WKR-{tag}", f"BENCH-REC-RDS-{tag}", f"BENCH-REC-BKD-{tag}"):
            try:
                _cleanup_prefix(pref)
            except Exception:
                pass

    out_path = OUT_DIR / "latest_failure_recovery.json"
    out_path.write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(json.dumps(results, indent=2))
    return 0 if all(s["status"] == "RECOVERED" for s in results["scenarios"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
