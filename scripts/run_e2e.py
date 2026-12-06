"""Self-contained full-stack E2E verifier launching FastAPI + Vite + Playwright or targeting a live Docker URL."""

import argparse
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = ROOT / "backend"
FRONTEND_DIR = ROOT / "frontend"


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


def _chromium_executable() -> str | None:
    local_appdata = os.environ.get("LOCALAPPDATA", "")
    if local_appdata:
        matches = list((Path(local_appdata) / "ms-playwright").glob("chromium*/chrome-win*/chrome.exe"))
        if matches:
            return str(matches[0])
    return None


def find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def wait_for_url(url: str, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    with httpx.Client(trust_env=False, timeout=2.0) as client:
        while time.time() < deadline:
            try:
                r = client.get(url)
                if r.status_code == 200:
                    return
            except Exception:
                pass
            time.sleep(0.5)
    raise TimeoutError(f"Timed out waiting for {url}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run VoiceGuard AI Playwright E2E suite.")
    parser.add_argument(
        "--live-url",
        default="",
        help="Optional live frontend URL (e.g. http://localhost:3000) instead of spawning local FastAPI + Vite.",
    )
    parser.add_argument(
        "--token",
        default=os.getenv("API_ACCESS_TOKEN", ""),
        help="API_ACCESS_TOKEN for authenticated --live-url runs (defaults to .env API_ACCESS_TOKEN).",
    )
    args = parser.parse_args()

    if args.live_url:
        live_url = args.live_url.rstrip("/")
        token = args.token.strip() or _read_dotenv_token(ROOT / ".env")
        wait_for_url(f"{live_url}/health", timeout=30.0)
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["E2E_BASE_URL"] = live_url
            if token:
                env["E2E_API_TOKEN"] = token
            pw_tests_dir = Path(tmp) / "pw_tests"
            shutil.copytree(FRONTEND_DIR / "tests", pw_tests_dir)
            env["E2E_TEST_DIR"] = str(pw_tests_dir)
            env["NODE_PATH"] = str(FRONTEND_DIR / "node_modules")
            chrome_exe = _chromium_executable()
            if chrome_exe:
                env["PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH"] = chrome_exe
            res = subprocess.run(
                ["node", "node_modules/@playwright/test/cli.js", "test"],
                cwd=str(FRONTEND_DIR),
                env=env,
                check=False,
            )
            return res.returncode

    backend_port = find_free_port()
    frontend_port = find_free_port()

    with tempfile.TemporaryDirectory() as tmp:
        db_file = Path(tmp) / "e2e_voiceguard.db"
        e2e_token = "voiceguard-e2e-session-token"
        env = os.environ.copy()
        env["DATABASE_URL"] = f"sqlite:///{db_file.as_posix()}"
        env["AUTO_SEED_DEMO_DATA"] = "true"
        env["CELERY_TASK_ALWAYS_EAGER"] = "true"
        env["AUTH_REQUIRED"] = "true"
        env["API_ACCESS_TOKEN"] = e2e_token
        env["E2E_API_TOKEN"] = e2e_token
        env["RUN_MIGRATIONS_ON_STARTUP"] = "false"
        env["PYTHONPATH"] = str(BACKEND_DIR)
        env["VITE_API_PROXY_TARGET"] = f"http://127.0.0.1:{backend_port}"
        env["E2E_BASE_URL"] = f"http://127.0.0.1:{frontend_port}"

        # Mirror tests into non-OneDrive local temp dir so Node Dirent.isFile() always detects spec files
        pw_tests_dir = Path(tmp) / "pw_tests"
        shutil.copytree(FRONTEND_DIR / "tests", pw_tests_dir)
        env["E2E_TEST_DIR"] = str(pw_tests_dir)
        env["NODE_PATH"] = str(FRONTEND_DIR / "node_modules")

        chrome_exe = _chromium_executable()
        if chrome_exe:
            env["PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH"] = chrome_exe

        py_exe = sys.executable
        migrate_res = subprocess.run(
            [py_exe, "-m", "app.database.migrate"],
            cwd=str(BACKEND_DIR),
            env=env,
            check=False,
        )
        if migrate_res.returncode != 0:
            return migrate_res.returncode

        backend_proc = subprocess.Popen(
            [py_exe, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(backend_port)],
            cwd=str(BACKEND_DIR),
            env=env,
        )
        frontend_proc = subprocess.Popen(
            ["node", "node_modules/vite/bin/vite.js", "--host", "127.0.0.1", "--port", str(frontend_port)],
            cwd=str(FRONTEND_DIR),
            env=env,
        )

        try:
            wait_for_url(f"http://127.0.0.1:{backend_port}/health", timeout=30.0)
            wait_for_url(f"http://127.0.0.1:{frontend_port}", timeout=30.0)
            print(
                f"Backend (:{backend_port}) and Frontend (:{frontend_port}) ready; launching Playwright E2E tests..."
            )
            res = subprocess.run(
                ["node", "node_modules/@playwright/test/cli.js", "test"],
                cwd=str(FRONTEND_DIR),
                env=env,
                check=False,
            )
            return res.returncode
        finally:
            backend_proc.terminate()
            frontend_proc.terminate()
            backend_proc.wait(timeout=10)
            frontend_proc.wait(timeout=10)


if __name__ == "__main__":
    raise SystemExit(main())
