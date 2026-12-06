"""One-command VoiceGuard AI sample evaluation verifier for Docker or local API stacks."""

from __future__ import annotations

import argparse
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

import httpx

ROOT_DIR = Path(__file__).resolve().parents[1]
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from data.synthetic.generator import generate_dataset


def _read_dotenv_token(env_path: Path) -> str:
    if not env_path.is_file():
        return ""
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", 1)
        if key.strip() == "API_ACCESS_TOKEN":
            return value.strip().strip('"').strip("'")
    return ""


def wait_for_health(client: httpx.Client, timeout_sec: float) -> float:
    started = time.perf_counter()
    deadline = started + timeout_sec
    while time.perf_counter() < deadline:
        try:
            resp = client.get("/health")
            if resp.status_code == 200 and resp.json().get("status") == "ok":
                return round(time.perf_counter() - started, 3)
        except Exception:
            pass
        time.sleep(0.5)
    raise TimeoutError(f"Timed out waiting {timeout_sec}s for /health")


def run_evaluation(
    *,
    base_url: str,
    api_token: str,
    sample_count: int,
    timeout_sec: float,
    seed: int = 99,
) -> Dict[str, Any]:
    overall_start = time.perf_counter()
    dataset = generate_dataset(count=sample_count, seed=seed)
    payload_calls: List[Dict[str, Any]] = []
    for idx, item in enumerate(dataset):
        clean = {k: v for k, v in item.items() if k != "ground_truth"}
        clean["call_id"] = f"SAMPLE-EVAL-{seed}-{idx:04d}"
        payload_calls.append(clean)

    with httpx.Client(base_url=base_url.rstrip("/"), trust_env=False, timeout=30.0) as client:
        health_wait_sec = wait_for_health(client, min(60.0, timeout_sec))

        auth_status = client.get("/api/v1/auth/status")
        auth_status.raise_for_status()
        status_data = auth_status.json()

        headers: Dict[str, str] = {}
        if status_data.get("auth_required"):
            unauth = client.get("/api/v1/analytics/overview")
            if unauth.status_code != 401:
                raise RuntimeError(f"Expected 401 on unauthenticated overview request, got {unauth.status_code}")
            if not api_token:
                raise RuntimeError("AUTH_REQUIRED=true on target backend, but no API_ACCESS_TOKEN was provided.")
            login_resp = client.post("/api/v1/auth/session", json={"token": api_token})
            if login_resp.status_code != 200:
                raise RuntimeError(f"Authentication failed ({login_resp.status_code}): {login_resp.text}")
            headers["Authorization"] = f"Bearer {api_token}"

        ingest_start = time.perf_counter()
        bulk_resp = client.post(
            "/api/v1/calls/bulk",
            headers=headers,
            json={"calls": payload_calls, "analyze_async": True},
        )
        bulk_resp.raise_for_status()
        bulk_data = bulk_resp.json()
        ingest_elapsed_sec = round(time.perf_counter() - ingest_start, 3)

        # Wait for all queued/processing calls (async Celery worker or eager completion)
        worker_wait_start = time.perf_counter()
        deadline = overall_start + timeout_sec
        while True:
            ov = client.get("/api/v1/analytics/overview", headers=headers)
            ov.raise_for_status()
            ov_data = ov.json()
            if ov_data.get("pending_or_queued", 0) == 0:
                break
            if time.perf_counter() >= deadline:
                raise TimeoutError(
                    f"Timed out waiting for async analysis completion; pending_or_queued={ov_data.get('pending_or_queued')}"
                )
            time.sleep(0.5)
        worker_wait_sec = round(time.perf_counter() - worker_wait_start, 3)

        # Verify duplicate submission idempotency on first sample call
        dup_resp = client.post("/api/v1/calls", headers=headers, json=payload_calls[0])
        dup_resp.raise_for_status()
        if not dup_resp.json().get("duplicate"):
            raise RuntimeError("Expected duplicate=True on repeat ingestion of first sample call")

        # Verify audit hash-chain integrity, review queue, system telemetry, and CSV export
        audit_resp = client.get("/api/v1/audit/verify", headers=headers)
        audit_resp.raise_for_status()
        audit_data = audit_resp.json()
        if not audit_data.get("verified"):
            raise RuntimeError(f"Audit hash chain verification failed: {audit_data}")

        reviews_resp = client.get("/api/v1/reviews/queue", headers=headers)
        reviews_resp.raise_for_status()

        sys_resp = client.get("/api/v1/system/performance", headers=headers)
        sys_resp.raise_for_status()

        csv_resp = client.get("/api/v1/reports/export", headers=headers)
        csv_resp.raise_for_status()
        if "text/csv" not in csv_resp.headers.get("content-type", ""):
            raise RuntimeError("Expected text/csv response from /api/v1/reports/export")

        total_sec = round(time.perf_counter() - overall_start, 3)
        if total_sec > 180.0:
            raise TimeoutError(f"Sample evaluation took {total_sec}s, exceeding 180s target")

        return {
            "status": "PASS",
            "base_url": base_url,
            "sample_count": sample_count,
            "health_wait_sec": health_wait_sec,
            "bulk_ingest_sec": ingest_elapsed_sec,
            "worker_completion_sec": worker_wait_sec,
            "total_elapsed_sec": total_sec,
            "accepted": bulk_data.get("accepted"),
            "duplicates": bulk_data.get("duplicates"),
            "failed": bulk_data.get("failed"),
            "calls_analyzed": ov_data.get("calls_analyzed"),
            "unsafe_calls": ov_data.get("unsafe_calls"),
            "open_escalations": ov_data.get("open_escalations"),
            "audit_verified": audit_data.get("verified"),
            "audit_total_events": audit_data.get("total_events"),
            "database_dialect": sys_resp.json().get("database_dialect"),
            "celery_eager_mode": sys_resp.json().get("celery_eager_mode"),
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run VoiceGuard AI sample evaluation against live backend.")
    parser.add_argument("--base-url", default=os.getenv("VOICEGUARD_BASE_URL", "http://127.0.0.1:8000"))
    parser.add_argument("--token", default=os.getenv("API_ACCESS_TOKEN", ""))
    parser.add_argument("--count", type=int, default=100)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument(
        "--local-smoke",
        action="store_true",
        help="Launch an ephemeral SQLite FastAPI instance locally and run sample evaluation against it.",
    )
    args = parser.parse_args()
    resolved_token = args.token.strip() or _read_dotenv_token(ROOT_DIR / ".env")

    if not args.local_smoke:
        result = run_evaluation(
            base_url=args.base_url,
            api_token=resolved_token,
            sample_count=args.count,
            timeout_sec=args.timeout,
        )
        for key, val in result.items():
            print(f"{key}: {val}")
        return 0

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])

    backend_dir = ROOT_DIR / "backend"
    smoke_token = resolved_token or "voiceguard-local-eval-token"
    with tempfile.TemporaryDirectory() as tmp_dir:
        db_path = (Path(tmp_dir) / "sample_eval.db").as_posix()
        env = os.environ.copy()
        env.update(
            {
                "DATABASE_URL": f"sqlite:///{db_path}",
                "AUTH_REQUIRED": "true",
                "API_ACCESS_TOKEN": smoke_token,
                "AUTO_SEED_DEMO_DATA": "true",
                "CELERY_TASK_ALWAYS_EAGER": "true",
                "RUN_MIGRATIONS_ON_STARTUP": "false",
                "PYTHONPATH": str(backend_dir),
            }
        )
        subprocess.run([sys.executable, "-m", "app.database.migrate"], cwd=str(backend_dir), env=env, check=True)
        proc = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(port)],
            cwd=str(backend_dir),
            env=env,
        )
        try:
            result = run_evaluation(
                base_url=f"http://127.0.0.1:{port}",
                api_token=smoke_token,
                sample_count=args.count,
                timeout_sec=args.timeout,
            )
            for key, val in result.items():
                print(f"{key}: {val}")
            return 0
        finally:
            proc.terminate()
            proc.wait(timeout=10)


if __name__ == "__main__":
    raise SystemExit(main())
