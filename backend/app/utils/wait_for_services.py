"""Wait for PostgreSQL and Redis readiness before backend migrations or Celery worker startup."""

from __future__ import annotations

import logging
import os
import sys
import time
from urllib.parse import urlparse

import psycopg
import redis

from app.core.config import get_settings

logger = logging.getLogger("voiceguard.wait_for_services")


def _sanitize_url(raw_url: str) -> str:
    """Strip credentials before logging a connection URI."""
    parsed = urlparse(raw_url)
    host = parsed.hostname or "unknown"
    port = f":{parsed.port}" if parsed.port else ""
    path = parsed.path or ""
    return f"{parsed.scheme}://{host}{port}{path}"


def wait_for_postgres(database_url: str, timeout_seconds: float) -> None:
    """Block until PostgreSQL accepts TCP connections and responds to SELECT 1."""
    if database_url.startswith("sqlite"):
        return

    pg_dsn = database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    safe_target = _sanitize_url(pg_dsn)
    deadline = time.monotonic() + timeout_seconds

    while True:
        try:
            with psycopg.connect(pg_dsn, connect_timeout=3) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
            logger.info("PostgreSQL is ready (%s)", safe_target)
            return
        except Exception as exc:  # pragma: no cover - exercised in container startup
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Timed out waiting {timeout_seconds}s for PostgreSQL ({safe_target}): {type(exc).__name__}"
                ) from exc
            time.sleep(1.5)


def wait_for_redis(redis_url: str, timeout_seconds: float) -> None:
    """Block until Redis responds to PING."""
    safe_target = _sanitize_url(redis_url)
    deadline = time.monotonic() + timeout_seconds

    while True:
        client = None
        try:
            client = redis.Redis.from_url(redis_url, socket_connect_timeout=3, socket_timeout=3)
            if client.ping():
                logger.info("Redis is ready (%s)", safe_target)
                return
        except Exception as exc:  # pragma: no cover - exercised in container startup
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Timed out waiting {timeout_seconds}s for Redis ({safe_target}): {type(exc).__name__}"
                ) from exc
            time.sleep(1.5)
        finally:
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = get_settings()
    timeout_seconds = float(os.getenv("SERVICE_WAIT_TIMEOUT_SECONDS", "60"))

    wait_for_postgres(settings.database_url, timeout_seconds)

    wait_redis_env = os.getenv("WAIT_FOR_REDIS", "").strip().lower()
    if wait_redis_env in {"0", "false", "no"}:
        should_wait_redis = False
    elif wait_redis_env in {"1", "true", "yes"}:
        should_wait_redis = True
    else:
        should_wait_redis = not settings.celery_task_always_eager

    if should_wait_redis:
        wait_for_redis(settings.redis_url, timeout_seconds)
        if settings.celery_broker_url != settings.redis_url:
            wait_for_redis(settings.celery_broker_url, timeout_seconds)

    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        logger.error("Dependency readiness check failed: %s", exc)
        sys.exit(1)
