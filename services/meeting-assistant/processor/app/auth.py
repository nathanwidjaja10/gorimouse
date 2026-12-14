"""Login: a signed cookie for the UI, or a Bearer token for integrations from another site."""
from __future__ import annotations

import hashlib
import hmac
import time

from fastapi import HTTPException, Request

from .config import cfg

COOKIE = "ma_session"
MAX_AGE = 30 * 24 * 3600
_fails: dict[str, list[float]] = {}


def _sign(exp: str) -> str:
    return hmac.new(cfg().secret_key.encode(), exp.encode(), hashlib.sha256).hexdigest()


def make_cookie() -> str:
    exp = str(int(time.time()) + MAX_AGE)
    return f"{exp}.{_sign(exp)}"


def _cookie_ok(value: str | None) -> bool:
    if not value or "." not in value:
        return False
    exp, sig = value.split(".", 1)
    if not exp.isdigit() or int(exp) < time.time():
        return False
    return hmac.compare_digest(sig, _sign(exp))


def _eq(a: str, b: str) -> bool:
    return bool(a) and bool(b) and hmac.compare_digest(a.encode(), b.encode())


def check_password(password: str, ip: str) -> bool:
    """Limit guessing: at most 8 failures per 5 minutes per IP."""
    now = time.time()
    tries = [t for t in _fails.get(ip, []) if now - t < 300]
    if len(tries) >= 8:
        raise HTTPException(429, "Too many attempts. Wait a few minutes.")
    ok = _eq(password, cfg().app_password)
    if not ok:
        tries.append(now)
    _fails[ip] = tries
    return ok


def is_authed(request: Request) -> bool:
    c = cfg()
    if c.auth_disabled:
        return True
    h = request.headers.get("authorization", "")
    if h.lower().startswith("bearer ") and _eq(h[7:].strip(), c.api_token):
        return True
    return _cookie_ok(request.cookies.get(COOKIE))


def require_auth(request: Request) -> None:
    if not is_authed(request):
        raise HTTPException(401, "Not logged in")


def validate_config() -> None:
    c = cfg()
    if c.auth_disabled:
        return
    if not c.app_password and not c.api_token:
        raise RuntimeError("Set APP_PASSWORD (UI login) and/or API_TOKEN (integrations) in .env. "
                           "For local testing only, AUTH_DISABLED=1 is allowed.")
