"""Rate limiting for authentication endpoints.

- Per-IP limits (slowapi) keyed on request.client.host. uvicorn resolves that from X-Forwarded-For only
  when the request comes from the trusted reverse proxy (--forwarded-allow-ips = the proxy's exact IP),
  and the proxy overwrites X-Forwarded-For with the real client IP, so a forged header cannot change it.
- Per-account counters (Redis INCR + EXPIRE) so a 6-digit code cannot be brute-forced by rotating IPs.
- Storage: Redis (RATELIMIT_STORAGE_URI, defaulting to REDIS_URL), so limits are shared by all workers;
  falls back to per-process memory if Redis is unreachable instead of failing requests.
"""
import hashlib
import logging

import redis
from fastapi import HTTPException
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.config import settings

log = logging.getLogger(__name__)

_storage = (getattr(settings, "RATELIMIT_STORAGE_URI", "") or settings.REDIS_URL or "memory://").strip()

limiter = Limiter(
    key_func=get_remote_address,
    storage_uri=_storage,
    in_memory_fallback_enabled=True,
    strategy="fixed-window",
)

_redis = None


def _client():
    global _redis
    if _redis is None:
        _redis = redis.Redis.from_url(settings.REDIS_URL, socket_connect_timeout=2, socket_timeout=2)
    return _redis


def account_limit(kind: str, identity: str, limit: int, window_seconds: int) -> None:
    """Raise 429 once `identity` (e.g. an email) exceeds `limit` attempts of `kind` in the window.
    The identity is hashed so no email addresses are stored as Redis keys."""
    key = "acct-limit:%s:%s" % (kind, hashlib.sha256(identity.strip().lower().encode()).hexdigest())
    try:
        r = _client()
        n = r.incr(key)
        if n == 1:
            r.expire(key, window_seconds)
    except redis.RedisError:
        log.warning("account_limit: Redis unavailable, per-account limit skipped (%s)", kind)
        return
    if n > limit:
        raise HTTPException(status_code=429, detail="Too many attempts. Please wait and try again later.")
