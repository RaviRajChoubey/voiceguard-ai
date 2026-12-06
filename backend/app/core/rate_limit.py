"""Distributed Redis-backed sliding-window rate limiter, proxy trust guard, and auth lockout."""

from __future__ import annotations

from collections import defaultdict, deque
import hashlib
import ipaddress
import itertools
import math
import os
import secrets
import threading
import time
from typing import Any, Callable, Deque, Dict, Optional, Tuple

from fastapi import HTTPException, Request, status
import redis
from redis.exceptions import RedisError

from app.core.config import get_settings
from app.core.logging import get_logger
from app.core.rbac import Principal

logger = get_logger(__name__)

_LOCK = threading.Lock()
_REQUEST_BUCKETS: Dict[Tuple[str, str], Deque[float]] = defaultdict(deque)
_AUTH_FAILURES: Dict[str, Deque[float]] = defaultdict(deque)
_AUTH_LOCKOUTS: Dict[str, float] = {}

_REDIS_CLIENT_LOCK = threading.Lock()
_REDIS_CLIENT: Optional[redis.Redis] = None
_REDIS_CLIENT_URL: Optional[str] = None
_REDIS_UNAVAILABLE_UNTIL: float = 0.0
_MEMBER_COUNTER = itertools.count(1)
_PROCESS_NONCE = secrets.token_hex(4)

# Canonical endpoint-specific rate limits: (max_requests, window_seconds)
DEFAULT_RATE_LIMITS: Dict[str, Tuple[int, float]] = {
    # Authentication
    "auth_login": (10, 60.0),
    "auth_session": (15, 60.0),
    "auth_status": (120, 60.0),
    "auth": (20, 60.0),
    # Call Ingestion
    "ingest": (300, 60.0),
    "bulk_ingest": (60, 60.0),
    "upload": (20, 60.0),
    # Sensitive Operations
    "review_action": (120, 60.0),
    "users_admin": (30, 60.0),
    "policy_write": (20, 60.0),
    "call_retry": (60, 60.0),
    "reports_export": (30, 60.0),
    "sensitive": (120, 60.0),
    # Read-Heavy Endpoints
    "audit_verify": (12, 60.0),
    "analytics_read": (180, 60.0),
    "reports_read": (120, 60.0),
    "calls_read": (240, 60.0),
}

AUTH_FAILURE_THRESHOLD = 5
AUTH_FAILURE_WINDOW_SEC = 60.0
AUTH_LOCKOUT_SECONDS = 60.0

_INGEST_AND_SENSITIVE_CONSERVATIVE_BUCKETS = {
    "ingest",
    "bulk_ingest",
    "upload",
    "call_retry",
    "review_action",
    "reports_export",
    "sensitive",
}
_AUTH_BUCKETS = {"auth", "auth_login", "auth_session", "auth_status"}

# Atomic Redis Lua sliding-window counter using Redis server TIME (zero multi-node clock skew).
_LUA_SLIDING_WINDOW_SCRIPT = """
local key = KEYS[1]
local window_ms = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local member_suffix = ARGV[3]

local t = redis.call('TIME')
local now_ms = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local cutoff = now_ms - window_ms

redis.call('ZREMRANGEBYSCORE', key, '-inf', cutoff)
local current = redis.call('ZCARD', key)

if current >= limit then
    local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
    local oldest_ms = tonumber(oldest[2]) or now_ms
    local retry_ms = math.max(1000, oldest_ms + window_ms - now_ms)
    local reset_sec = math.max(1, math.ceil(retry_ms / 1000))
    return {0, 0, retry_ms, reset_sec}
end

local member = tostring(now_ms) .. ':' .. member_suffix
redis.call('ZADD', key, now_ms, member)
redis.call('PEXPIRE', key, window_ms + 5000)

local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
local oldest_ms = tonumber(oldest[2]) or now_ms
local reset_ms = math.max(1000, oldest_ms + window_ms - now_ms)
local reset_sec = math.max(1, math.ceil(reset_ms / 1000))
local remaining = math.max(0, limit - (current + 1))
return {1, remaining, 0, reset_sec}
"""

_LUA_CHECK_LOCKOUT_SCRIPT = """
local lock_key = KEYS[1]
local pttl = redis.call('PTTL', lock_key)
if pttl > 0 then
    return {1, pttl}
end
return {0, 0}
"""

_LUA_RECORD_AUTH_FAILURE_SCRIPT = """
local fail_key = KEYS[1]
local lock_key = KEYS[2]
local window_ms = tonumber(ARGV[1])
local threshold = tonumber(ARGV[2])
local lockout_ms = tonumber(ARGV[3])
local member_suffix = ARGV[4]

local t = redis.call('TIME')
local now_ms = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local cutoff = now_ms - window_ms

redis.call('ZREMRANGEBYSCORE', fail_key, '-inf', cutoff)
redis.call('ZADD', fail_key, now_ms, tostring(now_ms) .. ':' .. member_suffix)
redis.call('PEXPIRE', fail_key, math.max(window_ms, lockout_ms) + 5000)
local count = redis.call('ZCARD', fail_key)

if count >= threshold then
    redis.call('SET', lock_key, '1', 'PX', lockout_ms)
    return {1, count, lockout_ms}
end
return {0, count, 0}
"""

_SLIDING_WINDOW_SHA_FN: Any = None
_CHECK_LOCKOUT_FN: Any = None
_RECORD_AUTH_FAIL_FN: Any = None


def _hash_key_part(raw_value: str) -> str:
    """One-way SHA-256 prefix so raw tokens, IPs, and usernames never become raw Redis keys."""
    return hashlib.sha256(raw_value.encode("utf-8")).hexdigest()[:24]


def _resolve_effective_backend() -> str:
    settings = get_settings()
    mode = (settings.rate_limit_backend or "auto").strip().lower()
    if mode in {"redis", "memory"}:
        return mode
    if not settings.celery_task_always_eager or settings.is_production:
        return "redis"
    return "memory"


def _resolve_auth_lockout_params() -> Tuple[int, float, float]:
    settings = get_settings()
    threshold = AUTH_FAILURE_THRESHOLD if AUTH_FAILURE_THRESHOLD != 5 else settings.auth_failure_threshold
    window_sec = AUTH_FAILURE_WINDOW_SEC if AUTH_FAILURE_WINDOW_SEC != 60.0 else settings.auth_failure_window_seconds
    lockout_sec = AUTH_LOCKOUT_SECONDS if AUTH_LOCKOUT_SECONDS != 60.0 else settings.auth_lockout_seconds
    return threshold, window_sec, lockout_sec


def _resolve_bucket_limit(
    bucket: str,
    max_requests: Optional[int] = None,
    window_seconds: Optional[float] = None,
) -> Tuple[int, float]:
    default_max, default_win = DEFAULT_RATE_LIMITS.get(bucket, (120, 60.0))
    if max_requests is None:
        env_max = os.getenv(f"RATE_LIMIT_{bucket.upper()}_MAX")
        if env_max is not None and env_max.strip():
            default_max = max(1, int(env_max.strip()))
    if window_seconds is None:
        env_win = os.getenv(f"RATE_LIMIT_{bucket.upper()}_WINDOW_SECONDS")
        if env_win is not None and env_win.strip():
            default_win = max(1.0, float(env_win.strip()))
    limit = default_max if max_requests is None else max_requests
    win = default_win if window_seconds is None else window_seconds
    return limit, win


def _get_redis_client() -> Optional[redis.Redis]:
    """Return shared Redis client if Redis backend is active and not in outage cooldown."""
    global _REDIS_CLIENT, _REDIS_CLIENT_URL, _REDIS_UNAVAILABLE_UNTIL
    global _SLIDING_WINDOW_SHA_FN, _CHECK_LOCKOUT_FN, _RECORD_AUTH_FAIL_FN

    if _resolve_effective_backend() != "redis":
        return None

    now = time.monotonic()
    settings = get_settings()
    target_url = settings.redis_url

    with _REDIS_CLIENT_LOCK:
        if now < _REDIS_UNAVAILABLE_UNTIL:
            return None
        if _REDIS_CLIENT is not None and _REDIS_CLIENT_URL == target_url:
            return _REDIS_CLIENT

        client = redis.Redis.from_url(
            target_url,
            decode_responses=True,
            socket_connect_timeout=settings.rate_limit_redis_socket_timeout,
            socket_timeout=settings.rate_limit_redis_socket_timeout,
            health_check_interval=15,
        )
        _REDIS_CLIENT = client
        _REDIS_CLIENT_URL = target_url
        _SLIDING_WINDOW_SHA_FN = client.register_script(_LUA_SLIDING_WINDOW_SCRIPT)
        _CHECK_LOCKOUT_FN = client.register_script(_LUA_CHECK_LOCKOUT_SCRIPT)
        _RECORD_AUTH_FAIL_FN = client.register_script(_LUA_RECORD_AUTH_FAILURE_SCRIPT)
        return client


def _mark_redis_unavailable(exc: Exception) -> None:
    global _REDIS_UNAVAILABLE_UNTIL
    settings = get_settings()
    cooldown = settings.rate_limit_redis_cooldown_seconds
    with _REDIS_CLIENT_LOCK:
        _REDIS_UNAVAILABLE_UNTIL = time.monotonic() + cooldown
    logger.warning(
        "Rate limiter Redis backend unavailable (%s); applying endpoint failure policy for %.1fs.",
        type(exc).__name__,
        cooldown,
    )


def close_rate_limiter() -> None:
    """Close shared Redis connections cleanly on application shutdown."""
    global _REDIS_CLIENT, _REDIS_CLIENT_URL, _SLIDING_WINDOW_SHA_FN, _CHECK_LOCKOUT_FN, _RECORD_AUTH_FAIL_FN
    with _REDIS_CLIENT_LOCK:
        if _REDIS_CLIENT is not None:
            try:
                _REDIS_CLIENT.close()
            except Exception:
                pass
        _REDIS_CLIENT = None
        _REDIS_CLIENT_URL = None
        _SLIDING_WINDOW_SHA_FN = None
        _CHECK_LOCKOUT_FN = None
        _RECORD_AUTH_FAIL_FN = None


def reset_rate_limiters(*, clear_redis: bool = False) -> None:
    """Clear in-process rate-limit/lockout counters and optionally test Redis keys."""
    global _REDIS_UNAVAILABLE_UNTIL
    with _LOCK:
        _REQUEST_BUCKETS.clear()
        _AUTH_FAILURES.clear()
        _AUTH_LOCKOUTS.clear()
    with _REDIS_CLIENT_LOCK:
        _REDIS_UNAVAILABLE_UNTIL = 0.0
    if clear_redis:
        client = _get_redis_client()
        if client is not None:
            try:
                keys = list(client.scan_iter(match="vg:rl:*", count=500))
                if keys:
                    client.delete(*keys)
            except RedisError:
                pass


def _normalize_ip(raw: str) -> Optional[str]:
    cleaned = (raw or "").strip()
    if not cleaned:
        return None
    if cleaned.startswith("[") and "]" in cleaned:
        cleaned = cleaned[1 : cleaned.index("]")]
    elif cleaned.count(":") == 1 and "." in cleaned:
        cleaned = cleaned.split(":", 1)[0]
    try:
        ip_obj = ipaddress.ip_address(cleaned)
        if isinstance(ip_obj, ipaddress.IPv6Address) and ip_obj.ipv4_mapped is not None:
            return str(ip_obj.ipv4_mapped)
        return str(ip_obj)
    except ValueError:
        return None


def _is_trusted_proxy_ip(ip_str: str, trusted_nets: list[ipaddress._BaseNetwork]) -> bool:
    if not trusted_nets or not ip_str:
        return False
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return any(addr in net for net in trusted_nets)


def _trusted_proxy_networks() -> list[ipaddress._BaseNetwork]:
    nets: list[ipaddress._BaseNetwork] = []
    for raw in get_settings().trusted_proxy_cidr_list:
        try:
            nets.append(ipaddress.ip_network(raw, strict=False))
        except ValueError:
            logger.warning("Ignoring invalid TRUSTED_PROXY_CIDRS entry: %s", raw)
    return nets


def client_identifier_from_request(request: Request) -> str:
    """
    Extract verified client IP without honoring spoofable proxy headers from untrusted peers.

    Forwarded headers (`X-Forwarded-For`, `X-Real-IP`) are consulted ONLY when the direct
    socket peer (`request.client.host`) belongs to `TRUSTED_PROXY_CIDRS`.
    """
    raw_peer = request.client.host if (request.client and request.client.host) else ""
    peer_ip = _normalize_ip(raw_peer) or (raw_peer[:64] if raw_peer else "unknown")

    trusted_nets = _trusted_proxy_networks()
    if not _is_trusted_proxy_ip(peer_ip, trusted_nets):
        return peer_ip

    # Walk X-Forwarded-For right-to-left, stripping trusted proxy hops to resist client-side spoofing.
    xff = (request.headers.get("x-forwarded-for") or "").strip()
    if xff:
        hops = [part.strip() for part in xff.split(",") if part.strip()]
        for hop in reversed(hops):
            norm = _normalize_ip(hop)
            if norm is None:
                break
            if not _is_trusted_proxy_ip(norm, trusted_nets):
                return norm

    real_ip = _normalize_ip(request.headers.get("x-real-ip") or "")
    if real_ip and not _is_trusted_proxy_ip(real_ip, trusted_nets):
        return real_ip

    return peer_ip


def _resolve_principal_safely(request: Request) -> Optional[Principal]:
    """Peek authenticated Principal once per request for user/token quota isolation."""
    cached = getattr(request.state, "_vg_rl_principal", None)
    if cached is not None:
        return cached
    if getattr(request.state, "_vg_rl_principal_checked", False):
        return None

    request.state._vg_rl_principal_checked = True
    settings = get_settings()
    if not settings.is_auth_required:
        return None

    auth_hdr = request.headers.get("authorization")
    from app.core.security import SESSION_COOKIE_NAME, try_resolve_authenticated_principal
    import app.database.session as session_mod

    cookie_val = request.cookies.get(SESSION_COOKIE_NAME)
    if not auth_hdr and not cookie_val:
        return None

    try:
        with session_mod.SessionLocal() as auth_db:
            principal = try_resolve_authenticated_principal(
                auth_db,
                authorization=auth_hdr,
                cookie_value=cookie_val,
            )
        request.state._vg_rl_principal = principal
        return principal
    except Exception:
        return None


def rate_limit_identity_from_request(request: Request, bucket: str) -> str:
    """
    Build normalized, collision-free identity key for rate limiting:
    - Auth endpoints use trusted client IP.
    - Token-authenticated requests use scoped token/user identity (`tok:...`).
    - Cookie/password user sessions use authenticated user ID (`usr:...`).
    - Unauthenticated requests hitting protected endpoints use trusted IP (`ip:...`).
    """
    if bucket in _AUTH_BUCKETS:
        return f"ip:{client_identifier_from_request(request)}"

    principal = _resolve_principal_safely(request)
    if principal is not None:
        if principal.auth_method == "user_bearer" and principal.session_id:
            return f"tok:{principal.user_id}:{principal.session_id}"
        if principal.is_bootstrap_token:
            return f"tok:bootstrap:{principal.auth_method}"
        return f"usr:{principal.user_id}"

    return f"ip:{client_identifier_from_request(request)}"


def _build_rate_headers(
    *,
    limit: int,
    remaining: int,
    reset_sec: int,
    retry_after: Optional[int] = None,
    degraded_mode: Optional[str] = None,
) -> Dict[str, str]:
    headers = {
        "RateLimit-Limit": str(limit),
        "RateLimit-Remaining": str(max(0, remaining)),
        "RateLimit-Reset": str(max(1, reset_sec)),
    }
    if retry_after is not None:
        headers["Retry-After"] = str(max(1, retry_after))
    if degraded_mode:
        headers["X-RateLimit-Mode"] = degraded_mode
    return headers


def _check_memory_sliding_window(
    bucket: str,
    hashed_key: str,
    max_requests: int,
    window_seconds: float,
    *,
    degraded_mode: Optional[str] = None,
) -> Dict[str, str]:
    now = time.monotonic()
    cutoff = now - window_seconds
    composite = (bucket, hashed_key)
    with _LOCK:
        dq = _REQUEST_BUCKETS[composite]
        while dq and dq[0] <= cutoff:
            dq.popleft()
        if len(dq) >= max_requests:
            retry_after = max(1, math.ceil(dq[0] + window_seconds - now))
            hdrs = _build_rate_headers(
                limit=max_requests,
                remaining=0,
                reset_sec=retry_after,
                retry_after=retry_after,
                degraded_mode=degraded_mode,
            )
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit exceeded for {bucket}. Try again in {retry_after}s.",
                headers=hdrs,
            )
        dq.append(now)
        remaining = max(0, max_requests - len(dq))
        reset_sec = max(1, math.ceil(dq[0] + window_seconds - now))
    return _build_rate_headers(
        limit=max_requests,
        remaining=remaining,
        reset_sec=reset_sec,
        degraded_mode=degraded_mode,
    )


def _handle_redis_rate_limit_failure(
    bucket: str,
    hashed_key: str,
    max_requests: int,
    window_seconds: float,
) -> Dict[str, str]:
    settings = get_settings()
    if bucket in settings.fail_closed_rate_limit_buckets:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Security rate-limit store temporarily unavailable. Please retry shortly.",
            headers={"Retry-After": "5", "X-RateLimit-Mode": "fail-closed"},
        )

    if bucket in _AUTH_BUCKETS:
        effective_limit = max(1, math.ceil(max_requests / 2))
        return _check_memory_sliding_window(
            bucket,
            hashed_key,
            effective_limit,
            window_seconds,
            degraded_mode="degraded-local-strict",
        )

    if bucket in _INGEST_AND_SENSITIVE_CONSERVATIVE_BUCKETS:
        effective_limit = max(1, math.ceil(max_requests / 4))
        return _check_memory_sliding_window(
            bucket,
            hashed_key,
            effective_limit,
            window_seconds,
            degraded_mode="degraded-local-throttled",
        )

    return _check_memory_sliding_window(
        bucket,
        hashed_key,
        max_requests,
        window_seconds,
        degraded_mode="degraded-local",
    )


def check_rate_limit_with_headers(
    bucket: str,
    key: str,
    max_requests: int,
    window_seconds: float,
) -> Dict[str, str]:
    """Enforce sliding-window limit atomically (Redis Lua or memory) and return RateLimit headers."""
    hashed_id = _hash_key_part(key)
    backend = _resolve_effective_backend()
    if backend != "redis":
        return _check_memory_sliding_window(bucket, hashed_id, max_requests, window_seconds)

    client = _get_redis_client()
    if client is None or _SLIDING_WINDOW_SHA_FN is None:
        return _handle_redis_rate_limit_failure(bucket, hashed_id, max_requests, window_seconds)

    redis_key = f"vg:rl:{bucket}:{hashed_id}"
    window_ms = max(1000, int(window_seconds * 1000))
    member_suffix = f"{_PROCESS_NONCE}-{next(_MEMBER_COUNTER)}"
    try:
        allowed, remaining, retry_ms, reset_sec = _SLIDING_WINDOW_SHA_FN(
            keys=[redis_key],
            args=[window_ms, max_requests, member_suffix],
        )
    except RedisError as exc:
        _mark_redis_unavailable(exc)
        return _handle_redis_rate_limit_failure(bucket, hashed_id, max_requests, window_seconds)

    if int(allowed) == 0:
        retry_after = max(1, math.ceil(int(retry_ms) / 1000))
        hdrs = _build_rate_headers(
            limit=max_requests,
            remaining=0,
            reset_sec=max(1, int(reset_sec)),
            retry_after=retry_after,
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Rate limit exceeded for {bucket}. Try again in {retry_after}s.",
            headers=hdrs,
        )

    return _build_rate_headers(
        limit=max_requests,
        remaining=int(remaining),
        reset_sec=max(1, int(reset_sec)),
    )


def check_rate_limit(bucket: str, key: str, max_requests: int, window_seconds: float) -> None:
    """Backward-compatible sliding-window limit enforcement raising HTTP 429 when exceeded."""
    check_rate_limit_with_headers(bucket, key, max_requests, window_seconds)


def _check_memory_auth_lockout(hashed_key: str, threshold: int) -> None:
    now = time.monotonic()
    with _LOCK:
        until = _AUTH_LOCKOUTS.get(hashed_key)
        if until is None:
            return
        if now >= until:
            _AUTH_LOCKOUTS.pop(hashed_key, None)
            _AUTH_FAILURES.pop(hashed_key, None)
            return
        retry_after = max(1, math.ceil(until - now))
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed authentication attempts. Locked for {retry_after}s.",
            headers=_build_rate_headers(
                limit=threshold,
                remaining=0,
                reset_sec=retry_after,
                retry_after=retry_after,
            ),
        )


def check_auth_lockout(key: str) -> None:
    """Reject authentication attempts while an IP/account is temporarily locked out."""
    hashed_key = _hash_key_part(key)
    threshold, _, _ = _resolve_auth_lockout_params()

    if _resolve_effective_backend() == "redis":
        client = _get_redis_client()
        if client is not None and _CHECK_LOCKOUT_FN is not None:
            lock_key = f"vg:rl:auth_lock:{hashed_key}"
            try:
                locked, pttl = _CHECK_LOCKOUT_FN(keys=[lock_key], args=[])
                if int(locked) == 1:
                    retry_after = max(1, math.ceil(int(pttl) / 1000))
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail=f"Too many failed authentication attempts. Locked for {retry_after}s.",
                        headers=_build_rate_headers(
                            limit=threshold,
                            remaining=0,
                            reset_sec=retry_after,
                            retry_after=retry_after,
                        ),
                    )
                return
            except HTTPException:
                raise
            except RedisError as exc:
                _mark_redis_unavailable(exc)

    _check_memory_auth_lockout(hashed_key, threshold)


def record_auth_failure(key: str) -> None:
    """Record a failed authentication attempt atomically and trigger lockout on threshold breach."""
    hashed_key = _hash_key_part(key)
    threshold, window_sec, lockout_sec = _resolve_auth_lockout_params()

    if _resolve_effective_backend() == "redis":
        client = _get_redis_client()
        if client is not None and _RECORD_AUTH_FAIL_FN is not None:
            fail_key = f"vg:rl:auth_fail:{hashed_key}"
            lock_key = f"vg:rl:auth_lock:{hashed_key}"
            member_suffix = f"{_PROCESS_NONCE}-{next(_MEMBER_COUNTER)}"
            try:
                _RECORD_AUTH_FAIL_FN(
                    keys=[fail_key, lock_key],
                    args=[
                        max(1000, int(window_sec * 1000)),
                        threshold,
                        max(1000, int(lockout_sec * 1000)),
                        member_suffix,
                    ],
                )
                return
            except RedisError as exc:
                _mark_redis_unavailable(exc)

    now = time.monotonic()
    cutoff = now - window_sec
    with _LOCK:
        dq = _AUTH_FAILURES[hashed_key]
        while dq and dq[0] <= cutoff:
            dq.popleft()
        dq.append(now)
        if len(dq) >= threshold:
            _AUTH_LOCKOUTS[hashed_key] = now + lockout_sec


def clear_auth_failures(key: str) -> None:
    """Clear failed login tracking after successful authentication."""
    hashed_key = _hash_key_part(key)
    if _resolve_effective_backend() == "redis":
        client = _get_redis_client()
        if client is not None:
            try:
                client.delete(f"vg:rl:auth_fail:{hashed_key}", f"vg:rl:auth_lock:{hashed_key}")
            except RedisError as exc:
                _mark_redis_unavailable(exc)
    with _LOCK:
        _AUTH_FAILURES.pop(hashed_key, None)
        _AUTH_LOCKOUTS.pop(hashed_key, None)


def rate_limit_dependency(
    bucket: str,
    max_requests: Optional[int] = None,
    window_seconds: Optional[float] = None,
) -> Callable[[Request], None]:
    """Build a FastAPI dependency enforcing distributed rate limits & emitting RateLimit headers."""

    def _dependency(request: Request) -> None:
        limit, win = _resolve_bucket_limit(bucket, max_requests, window_seconds)
        identity = rate_limit_identity_from_request(request, bucket)
        hdrs = check_rate_limit_with_headers(bucket, identity, limit, win)
        request.state.rate_limit_headers = hdrs

    return _dependency
