"""Defences that apply to the whole site.

* Security headers on every response, including a Content-Security-Policy that
  only allows this site's own scripts. If some text ever slipped into a page
  unescaped, the browser still wouldn't run injected script.
* A same-origin check on state-changing requests (POST etc.), on top of the
  SameSite=Lax session cookie: a page on another site can't make a signed-in
  browser act here.
* Rate limits kept in the database (serverless instances share no memory),
  keyed by a salted hash of the client's IP so raw IPs are never stored.
"""

from __future__ import annotations

import hashlib
import os
import time
import urllib.parse

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

from .db import Connection

CSP = "; ".join([
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",  # style="" attributes (piece images, bars)
    "img-src 'self' data:",
    "font-src 'self'",
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])
HEADERS = {
    "Content-Security-Policy": CSP,
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=()",
    "Cross-Origin-Opener-Policy": "same-origin",
}
HSTS = "max-age=31536000; includeSubDomains"
UNSAFE = {"POST", "PUT", "PATCH", "DELETE"}


def _host(request: Request) -> str:
    return (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").lower()


def cross_site(request: Request) -> bool:
    """Whether a state-changing request came from another site's page.

    Browsers send Origin on cross-origin POSTs (and Sec-Fetch-Site on all
    requests); requests with neither come from non-browser clients, which carry
    no victim's cookies, so they're allowed."""
    origin = request.headers.get("origin")
    if origin and origin != "null":
        return urllib.parse.urlsplit(origin).netloc.lower() != _host(request)
    if origin == "null":
        return True
    return request.headers.get("sec-fetch-site") == "cross-site"


# Static files (scripts, styles, fonts, piece images) are the same for everyone
# until the next deploy: Vercel's CDN keeps them for a day (each deploy starts a
# fresh cache) and browsers for five minutes, so a page view doesn't wake the
# Python function a dozen times. The pages themselves stay uncached.
STATIC_CACHE = "public, max-age=300, s-maxage=86400, stale-while-revalidate=604800"


class SecurityMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        if request.method in UNSAFE and cross_site(request):
            return JSONResponse({"detail": "Cross-site request refused."}, status_code=403)
        response = await call_next(request)
        for k, v in HEADERS.items():
            response.headers.setdefault(k, v)
        if request.url.path.startswith("/static/") and response.status_code == 200:
            response.headers.setdefault("Cache-Control", STATIC_CACHE)
        if request.headers.get("x-forwarded-proto", request.url.scheme) == "https":
            response.headers.setdefault("Strict-Transport-Security", HSTS)
        return response


def client_ip(request: Request) -> str:
    """The client's IP. Proxy headers are trusted only behind a known proxy
    (Vercel overwrites X-Forwarded-For, so clients can't spoof it there)."""
    if os.environ.get("VERCEL") or os.environ.get("TRUST_PROXY"):
        ip = request.headers.get("x-real-ip") or request.headers.get("x-forwarded-for", "").split(",")[0]
        if ip.strip():
            return ip.strip()
    return request.client.host if request.client else "unknown"


def client_key(request: Request) -> str:
    salt = os.environ.get("RATE_LIMIT_SALT", "dont-blunder")
    return hashlib.sha256(f"{salt}:{client_ip(request)}".encode()).hexdigest()[:24]


def allow(conn: Connection, key: str, limit: int, window: float, now: float | None = None) -> bool:
    """Count one event for ``key``; False once there have been more than ``limit``
    in the current ``window`` seconds. Commits."""
    now = now or time.time()
    row = conn.execute(
        """INSERT INTO rate_limits (key, window_start, count) VALUES (?, ?, 1)
           ON CONFLICT (key) DO UPDATE SET
             count = CASE WHEN rate_limits.window_start <= ? THEN 1 ELSE rate_limits.count + 1 END,
             window_start = CASE WHEN rate_limits.window_start <= ? THEN ? ELSE rate_limits.window_start END
           RETURNING count""",
        (key, now, now - window, now - window, now)).fetchone()
    if row["count"] == 1 and hash(key) % 50 == 0:  # now and then, forget old windows
        conn.execute("DELETE FROM rate_limits WHERE window_start < ?", (now - 2 * 86400,))
    conn.commit()
    return row["count"] <= limit


def blocked(conn: Connection, key: str, limit: int, window: float, now: float | None = None) -> bool:
    """Whether ``key`` is already over ``limit`` in its current window (counts nothing:
    for limits that only count failures, via ``allow``)."""
    now = now or time.time()
    row = conn.execute("SELECT window_start, count FROM rate_limits WHERE key = ?", (key,)).fetchone()
    return bool(row and row["window_start"] > now - window and row["count"] >= limit)


def safe_url(url: str | None) -> str | None:
    """An http(s) URL safe to put in a link, else None."""
    if not url:
        return None
    parts = urllib.parse.urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc or any(c in url for c in '"\'<> '):
        return None
    return url.strip()
