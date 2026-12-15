"""Cloudflare Turnstile for sign-up. Fail closed: no keys = sign-up closed; any siteverify error = not verified.

One log line per check (outcome only; never the token or the secret) on a dedicated logger with its own INFO handler,
because uvicorn does not show application INFO logs by default."""
import logging

import httpx

from app.core.config import settings

SITEVERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"

log = logging.getLogger("prepiq.turnstile")
if not log.handlers:
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(asctime)s %(name)s %(levelname)s %(message)s"))
    log.addHandler(_h)
    log.setLevel(logging.INFO)
    log.propagate = False


def turnstile_configured() -> bool:
    return bool(settings.TURNSTILE_SITE_KEY and settings.TURNSTILE_SECRET_KEY)


def registration_open() -> bool:
    return turnstile_configured() or settings.REGISTRATION_ALLOW_WITHOUT_CAPTCHA


async def turnstile_ok(token: str | None, remote_ip: str | None) -> bool:
    if not turnstile_configured():
        return settings.REGISTRATION_ALLOW_WITHOUT_CAPTCHA
    if not token:
        log.info("turnstile: no token submitted (siteverify not called) -> rejected")
        return False
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            r = await client.post(SITEVERIFY_URL, data={"secret": settings.TURNSTILE_SECRET_KEY, "response": token,
                                                        "remoteip": remote_ip or ""})
        result = r.json()
        ok = bool(result.get("success"))
        log.info("turnstile siteverify: success=%s hostname=%s error_codes=%s",
                 ok, result.get("hostname") or "-", ",".join(result.get("error-codes") or []) or "-")
        return ok
    except Exception as e:  # timeout, network, non-JSON: fail closed
        log.warning("turnstile siteverify call failed (%s) -> rejected (fail closed)", type(e).__name__)
        return False
