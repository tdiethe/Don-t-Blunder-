"""FastAPI web app: JSON API, sign-in, and the static frontend (/ and /play)."""

from __future__ import annotations

import logging
import mimetypes
import os
import re
import secrets
import threading
import urllib.parse
from html import escape
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import (accounts, admin, apple, auth, badges, changelog, clubs, db, summary, feedback, imports, profiles, security, service,
               storm, timemodel, trueskill)
from .puzzles_json import seed_demo_if_empty
from .grading import classify
from .trueskill import Rating

STATIC = Path(__file__).parent / "static"
mimetypes.add_type("application/manifest+json", ".webmanifest")
log = logging.getLogger("dontblunder")

NO_DATABASE = (
    "No database is configured. On Vercel, connect a Postgres database (Storage → "
    "Neon) so the project has a DATABASE_URL environment variable, then redeploy."
)
SESSION_COOKIE = "dbs"  # random session token (see accounts.sessions)
LEGACY_COOKIE = "dbuid"  # older versions stored the user id directly
OAUTH_COOKIE = "dboauth"  # provider|state|PKCE verifier|next, during sign-in
YEAR = 365 * 86400
NEW_GUESTS_PER_HOUR = 60  # per network: plenty for a chess club, not for a script
FEEDBACK_PER_HOUR = 5
DONATE_PROVIDERS = {"revolut.com": "Revolut", "revolut.me": "Revolut", "paypal.com": "PayPal",
                    "paypal.me": "PayPal", "buymeacoffee.com": "Buy Me a Coffee", "ko-fi.com": "Ko-fi",
                    "stripe.com": "Stripe", "github.com": "GitHub Sponsors"}
APP_SCHEME = "dontblunder"  # the mobile app's URL scheme: sign-ins finish at dontblunder://auth?...
CLUB_CODES_PER_HOUR = 30  # wrong invite codes tried, per network (right ones are free)
BLOCKED = "This account has been blocked. If you think that's a mistake, contact us (see the privacy page)."


def public_base(request: Request) -> str:
    """The site's external URL (for OAuth redirect URIs), honouring proxies."""
    if os.environ.get("PUBLIC_URL"):
        return os.environ["PUBLIC_URL"].rstrip("/")
    proto = request.headers.get("x-forwarded-proto", request.url.scheme).split(",")[0].strip()
    host = request.headers.get("x-forwarded-host") or request.headers.get("host") or request.url.netloc
    return f"{proto}://{host}"


_PAGES: dict[str, str] = {}


def html_page(request: Request, name: str, og: dict | None = None, extra: dict | None = None) -> HTMLResponse:
    """A page from static/, with its link-preview tags pointing at this site
    (they need absolute URLs). ``og`` overrides the preview's title/description;
    ``extra`` fills other {{PLACEHOLDERS}}."""
    if name not in _PAGES:
        _PAGES[name] = (STATIC / name).read_text(encoding="utf-8")
    out = _PAGES[name]
    base = public_base(request)
    out = out.replace("{{ORIGIN}}", escape(base)).replace("{{URL}}", escape(base + request.url.path))
    for key, value in (og or {}).items():
        out = re.sub(rf'(<meta property="og:{key}" content=")[^"]*(">)',
                     lambda m: m.group(1) + escape(value) + m.group(2), out, count=1)
    for key, value in (extra or {}).items():
        out = out.replace("{{" + key + "}}", value)
    return HTMLResponse(out)


class ImportIn(BaseModel):
    provider: str
    username: str
    max_games: int = 100
    agree: bool = False  # puzzles from these games join the shared pool


class SkipIn(BaseModel):
    ticket: str


class FeedbackIn(BaseModel):
    message: str
    contact: str = ""
    page: str = ""


class FeedbackAdminIn(BaseModel):
    status: str


class SupporterIn(BaseModel):
    supporter: bool
    note: str = ""


class BlockIn(BaseModel):
    reason: str = ""


class PuzzleAdminIn(BaseModel):
    disabled: bool
    reason: str = ""


class AppCodeIn(BaseModel):
    code: str


class AppleIn(BaseModel):
    identity_token: str
    nonce: str  # the raw nonce; Apple's token carries its SHA-256
    name: str | None = None  # Apple shares the player's name only on the first sign-in
    authorization_code: str | None = None  # exchanged for a refresh token, to revoke later


class PriorsIn(BaseModel):
    enabled: bool


class UnlinkIn(BaseModel):
    provider: str


class ClubIn(BaseModel):
    name: str | None = None
    new_code: bool = False


class ClubJoinIn(BaseModel):
    code: str


class ClubMemberIn(BaseModel):
    player: str


class SettingsIn(BaseModel):
    leaderboard: bool | None = None
    supporter_badge: bool | None = None
    display_name: str | None = None  # "" resets to the default name


class StormMoveIn(BaseModel):
    position_id: int
    uci: str


class AttemptIn(BaseModel):
    ticket: str
    uci: str | None = None  # None: the clock ran out
    time_used: float | None = None  # seconds, measured by the client


def _yours(conn, user_id: str, position_id: int) -> dict:
    """Whether a position came from the player's own games (and was their blunder)."""
    row = conn.execute("SELECT own_move FROM user_positions WHERE user_id = ? AND position_id = ?",
                       (user_id, position_id)).fetchone()
    return {"from_your_games": row is not None, "your_blunder": bool(row and row["own_move"])}


def rating_json(r: Rating) -> dict:
    return {"mu": round(r.mu, 3), "sigma": round(r.sigma, 3), "elo": r.elo,
            "provisional": r.sigma > 4.0}


def create_app(target: str | os.PathLike | None = None,
               providers: dict[str, auth.Provider] | None = None) -> FastAPI:
    """``target``: SQLite path or postgres:// URL (default: $DATABASE_URL or local SQLite).
    ``providers``: sign-in providers (default: from the environment, see auth.py)."""
    target = str(target) if target is not None else db.default_target()
    providers = auth.providers_from_env() if providers is None else providers
    # On Vercel the filesystem doesn't persist, so SQLite isn't an option. Rather
    # than crash at startup (an opaque error page), serve the page and explain.
    config_error = NO_DATABASE if os.environ.get("VERCEL") and not db.is_postgres(target) else None
    app = FastAPI(title="Don't Blunder??")
    app.add_middleware(security.SecurityMiddleware)

    # The database is first touched on the first request, not at import, so
    # serverless builds can import the app without database access.
    # SQLite: one shared connection. Postgres: a connection per request, which
    # suits serverless hosting (use the provider's pooled connection URL).
    state: dict = {"ready": False, "shared": None}
    lock = threading.Lock()

    def ensure_ready() -> None:
        if config_error:
            raise HTTPException(503, config_error)
        with lock:
            if state["ready"]:
                return
            try:
                first = db.connect(target, init=False)
                with first.setup_lock():  # one instance at a time (Postgres)
                    first.init_schema()  # creates/migrates the schema if needed
                    seed_demo_if_empty(first)  # only with SEED_DEMO=1 and no puzzles yet
                    service.backfill_streaks_once(first)
            except Exception as e:  # retried on the next request
                log.exception("database setup failed")
                raise HTTPException(
                    503, f"Couldn't connect to the database ({type(e).__name__}). "
                         "Check the database is running and DATABASE_URL is correct."
                ) from e
            if first.dialect == "sqlite":
                state["shared"] = first
            else:
                first.close()
            state["ready"] = True

    def get_conn():
        ensure_ready()
        if state["shared"] is not None:
            yield state["shared"]
            return
        conn = db.connect(target, init=False)
        try:
            yield conn
        finally:
            conn.close()

    def set_session_cookie(response: Response, request: Request, token: str) -> None:
        response.set_cookie(SESSION_COOKIE, token, max_age=YEAR, samesite="lax", httponly=True,
                            secure=public_base(request).startswith("https"))

    def bearer(request: Request) -> str | None:
        """The mobile app's session token (``Authorization: Bearer ...``)."""
        auth_header = request.headers.get("authorization", "")
        if auth_header[:7].lower() != "bearer ":
            return None
        return auth_header[7:].strip() or None

    def resolve_user(request: Request, response: Response, conn, create: bool) -> dict | None:
        """The player: the app's bearer token if there is one; else the browser's
        session, else a legacy id cookie (migrated to a session), else a new guest
        if ``create``."""
        token = bearer(request)
        if token is not None:
            user = accounts.session_user(conn, token)
            if user is None:  # signed out, deleted, or a token from another server
                raise HTTPException(401, "Your session has ended. Please sign in again.")
            return user
        user = accounts.session_user(conn, request.cookies.get(SESSION_COOKIE))
        if user:
            return user
        legacy = request.cookies.get(LEGACY_COOKIE)
        user = accounts.get_user(conn, legacy) if legacy else None
        if user is not None and accounts.identities(conn, user["id"]):
            user = None  # the old id-only cookie never signs in to a signed-in account
        if user is None:
            if not create:
                return None
            if not security.allow(conn, f"guest:{security.client_key(request)}",
                                  NEW_GUESTS_PER_HOUR, 3600):
                raise HTTPException(429, "Too many new players from your network just now. "
                                         "Please try again in a while, or sign in.")
            user = accounts.new_user(conn)
        set_session_cookie(response, request, accounts.start_session(conn, user["id"]))
        if legacy:
            response.delete_cookie(LEGACY_COOKIE)
        return user

    def current_user(request: Request, response: Response, conn=Depends(get_conn)):
        """The player, for anything that plays or changes things. Blocked players
        get a 403 (they can still see /api/me, sign out and delete their data)."""
        user = resolve_user(request, response, conn, create=True)
        if user["blocked_at"] is not None:
            raise HTTPException(403, BLOCKED)
        return user

    def admin_user(request: Request, response: Response, conn=Depends(get_conn)):
        """An admin (see admin.py), else a 404: the admin area doesn't advertise itself."""
        user = resolve_user(request, response, conn, create=False)
        if not admin.is_admin(conn, user):
            raise HTTPException(404, "Not Found")
        return user

    def optional_user(request: Request, response: Response, conn=Depends(get_conn)):
        return resolve_user(request, response, conn, create=False)

    def user_json(user, conn=None) -> dict:
        out = {"rating": rating_json(Rating(user["mu"], user["sigma"])),
               "attempts": user["attempts"], "passes": user["passes"]}
        if conn is not None:
            ids = accounts.identities(conn, user["id"])
            out.update(name=profiles.public_name(user, ids), signed_in=bool(ids),
                       accounts=[{"provider": i["provider"], "username": i["username"]}
                                 for i in ids],
                       your_puzzles=imports.pool_size(conn, user["id"]),
                       blocked=user["blocked_at"] is not None,
                       admin=admin.is_admin(conn, user))
        return out

    @app.get("/api/health")
    def health():
        """Deployment status, safe to share: never includes the database URL."""
        info = {
            "version": changelog.version(),
            "database": "postgres" if db.is_postgres(target) else ("none" if config_error else "sqlite"),
            "seed_demo": os.environ.get("SEED_DEMO", "").lower() in ("1", "true", "yes"),
            "ok": False, "positions": None, "error": config_error,
            # Counts only (this page is public): are the ADMINS entries understood?
            "admins": len(admin.parse_admins(os.environ.get("ADMINS", ""))[0]),
            "admins_ignored": len(admin.parse_admins(os.environ.get("ADMINS", ""))[1]),
            "suggestion_emails": feedback.notifications_configured(),
            "apple_revoking": apple.revoking_status(),  # see apple.py
        }
        if config_error:
            return info
        try:
            ensure_ready()
            conn = state["shared"] or db.connect(target, init=False)
            try:
                info["positions"] = conn.execute(
                    "SELECT COUNT(*) AS n FROM positions").fetchone()["n"]
            finally:
                if conn is not state["shared"]:
                    conn.close()
            info["ok"] = True
        except HTTPException as e:
            info["error"] = e.detail
        except Exception as e:
            log.exception("health check failed")
            info["error"] = type(e).__name__
        return info

    @app.get("/api/me")
    def me(user=Depends(optional_user), conn=Depends(get_conn)):
        """The current player, or ``{"user": null}`` before they've played or signed in."""
        return {"user": user_json(user, conn) if user else None}

    # --- Sign-in ---------------------------------------------------------------

    @app.get("/api/auth/providers")
    def auth_providers():
        return [{"key": p.key, "label": p.label} for p in providers.values()]

    def redirect_uri(request: Request, key: str) -> str:
        return f"{public_base(request)}/auth/{key}/callback"

    @app.get("/auth/{key}/login")
    def login(key: str, request: Request, next: str | None = None, app: str | None = None):
        """Start a sign-in. ``app``: a link code from the mobile app (POST
        /api/app/link-code): the sign-in then finishes back in the app."""
        p = providers.get(key)
        if p is None:
            raise HTTPException(404, "Unknown sign-in provider")
        state_token, verifier = secrets.token_urlsafe(16), auth.new_verifier()
        resp = RedirectResponse(
            auth.authorize_redirect(p, redirect_uri(request, key), state_token, verifier), 302)
        value = "|".join([key, state_token, verifier, urllib.parse.quote(auth.safe_next(next), safe=""),
                          urllib.parse.quote(app or "", safe="")])
        resp.set_cookie(OAUTH_COOKIE, value, max_age=600, path="/auth", samesite="lax",
                        httponly=True, secure=public_base(request).startswith("https"))
        return resp

    @app.get("/auth/{key}/callback")
    def callback(key: str, request: Request, code: str | None = None,
                 state: str | None = None, error: str | None = None, conn=Depends(get_conn)):
        parts = request.cookies.get(OAUTH_COOKIE, "").split("|")
        app_link = urllib.parse.unquote(parts[4]) if len(parts) == 5 else ""

        def fail(reason: str) -> RedirectResponse:
            target = (f"{APP_SCHEME}://auth?error={reason}" if app_link else f"/?login_error={reason}")
            resp = RedirectResponse(target, 303)
            resp.delete_cookie(OAUTH_COOKIE, path="/auth")
            return resp

        p = providers.get(key)
        if (p is None or len(parts) not in (4, 5) or parts[0] != key or not state
                or not secrets.compare_digest(parts[1], state)):
            return fail("expired")
        if error or not code:
            return fail("cancelled")
        tokens: dict = {}
        try:
            tokens = auth.exchange_code(p, code, redirect_uri(request, key), parts[2])
            profile = p.profile(p, tokens)
        except Exception:
            log.exception("%s sign-in failed", key)
            return fail("failed")
        finally:
            if p.revoke and tokens.get("access_token"):
                p.revoke(p, tokens["access_token"])

        if app_link:  # finishing a sign-in that started in the app
            link = accounts.take_app_code(conn, app_link, "link")
            if link is None:
                return fail("expired")
            current = accounts.get_user(conn, link["user_id"])
            result = accounts.sign_in_detail(conn, key, profile, current)
            if result.merge_token:  # the app shows the merge offer, using its own token
                target = f"{APP_SCHEME}://auth?merge={result.merge_token}"
            else:
                token = accounts.start_session(conn, result.user_id)
                target = f"{APP_SCHEME}://auth?code={accounts.app_code(conn, 'token', token=token)}"
            resp = RedirectResponse(target, 303)
            resp.delete_cookie(OAUTH_COOKIE, path="/auth")
            return resp

        current = resolve_user(request, Response(), conn, create=False)
        result = accounts.sign_in_detail(conn, key, profile, current)
        if result.merge_token:  # that account is someone else's: stay put, offer a merge
            resp = RedirectResponse(f"/settings?merge={result.merge_token}", 303)
            resp.delete_cookie(OAUTH_COOKIE, path="/auth")
            return resp
        user_id = result.user_id
        accounts.end_session(conn, request.cookies.get(SESSION_COOKIE))
        resp = RedirectResponse(urllib.parse.unquote(parts[3]), 303)
        set_session_cookie(resp, request, accounts.start_session(conn, user_id))
        resp.delete_cookie(OAUTH_COOKIE, path="/auth")
        resp.delete_cookie(LEGACY_COOKIE)
        return resp

    # --- Linked accounts: merging and unlinking ------------------------------

    def signed_in_player(user, conn):
        if not user or not accounts.identities(conn, user["id"]):
            raise HTTPException(403, "Sign in first.")
        if user["blocked_at"] is not None:
            raise HTTPException(403, BLOCKED)
        return user

    def account_summary(conn, user_id: str) -> dict:
        u = accounts.get_user(conn, user_id)
        ids = accounts.identities(conn, user_id)
        return {"name": profiles.public_name(u, ids), "rating": rating_json(Rating(u["mu"], u["sigma"])),
                "attempts": u["attempts"], "best_streak": u["best_streak"],
                "accounts": [{"provider": i["provider"], "label": accounts.PROVIDER_NAMES.get(i["provider"], i["provider"]),
                              "username": i["username"]} for i in ids]}

    @app.get("/api/account/merge/{token}")
    def merge_offer(token: str, user=Depends(optional_user), conn=Depends(get_conn)):
        user = signed_in_player(user, conn)
        try:
            req = accounts.merge_request(conn, token, user["id"])
        except accounts.AccountError as e:
            raise HTTPException(404, str(e))
        return {"provider": accounts.PROVIDER_NAMES.get(req["provider"], req["provider"]),
                "keep": account_summary(conn, req["keep_id"]), "other": account_summary(conn, req["drop_id"])}

    @app.post("/api/account/merge/{token}")
    def merge_accept(token: str, user=Depends(optional_user), conn=Depends(get_conn)):
        user = signed_in_player(user, conn)
        try:
            req = accounts.merge_request(conn, token, user["id"])
            accounts.merge_users(conn, req["keep_id"], req["drop_id"])
        except accounts.AccountError as e:
            raise HTTPException(404, str(e))
        return {"ok": True, "you": account_summary(conn, user["id"])}

    @app.post("/api/account/merge/{token}/cancel")
    def merge_cancel(token: str, user=Depends(optional_user), conn=Depends(get_conn)):
        user = signed_in_player(user, conn)
        accounts.cancel_merge(conn, token, user["id"])
        return {"ok": True}

    @app.post("/api/account/unlink")
    def unlink_account(body: UnlinkIn, user=Depends(optional_user), conn=Depends(get_conn)):
        user = signed_in_player(user, conn)
        try:
            accounts.unlink(conn, user["id"], body.provider)
        except accounts.AccountError as e:
            raise HTTPException(400, str(e))
        return {"ok": True}

    # --- The mobile app: bearer tokens instead of cookies -----------------------

    @app.post("/api/app/session")
    def app_session(request: Request, conn=Depends(get_conn)):
        """A new guest for a fresh install: returns its session token."""
        if not security.allow(conn, f"guest:{security.client_key(request)}", NEW_GUESTS_PER_HOUR, 3600):
            raise HTTPException(429, "Too many new players from your network just now. Please try again later.")
        return {"token": accounts.start_session(conn, accounts.new_user(conn)["id"])}

    @app.post("/api/app/link-code")
    def app_link_code(request: Request, conn=Depends(get_conn)):
        """A single-use code that ties a browser sign-in (/auth/<provider>/login?app=CODE)
        to the app's player, so their guest progress carries over."""
        if bearer(request) is None:
            raise HTTPException(401, "The app's session token is missing.")
        user = resolve_user(request, Response(), conn, create=False)
        return {"code": accounts.app_code(conn, "link", user_id=user["id"])}

    @app.post("/api/app/token")
    def app_token(body: AppCodeIn, conn=Depends(get_conn)):
        """Swap the code from dontblunder://auth?code=... for the session token."""
        row = accounts.take_app_code(conn, body.code, "token")
        if row is None:
            raise HTTPException(400, "That sign-in link has expired. Please try again.")
        return {"token": row["token"]}

    @app.post("/api/app/apple")
    def app_apple(body: AppleIn, request: Request, conn=Depends(get_conn)):
        """Sign in with Apple, in the iOS app. Like the browser sign-ins: a guest's
        progress carries over, and an Apple ID that's someone else's account
        comes back as a merge offer."""
        token = bearer(request)
        if token is None:
            raise HTTPException(401, "The app's session token is missing.")
        current = resolve_user(request, Response(), conn, create=False)
        try:
            claims = apple.verify(body.identity_token, body.nonce)
        except apple.AppleError as e:
            log.warning("Sign in with Apple refused: %s", e)
            raise HTTPException(400, "Sign in with Apple didn't work. Please try again.")
        except OSError:
            log.exception("Couldn't fetch Apple's keys")
            raise HTTPException(503, "Couldn't reach Apple just now. Please try again.")
        known = conn.execute("SELECT username FROM identities WHERE provider = 'apple' AND subject = ?",
                             (claims["sub"],)).fetchone()
        name = " ".join((body.name or "").split())[:40] or (known["username"] if known else None)
        result = accounts.sign_in_detail(conn, "apple", auth.Profile(claims["sub"], name), current)
        if body.authorization_code and apple.revoking_configured():
            try:
                refresh = apple.refresh_token(body.authorization_code)
            except Exception:  # signing in mustn't fail over this; see revoke_apple
                log.exception("Couldn't get an Apple refresh token")
            else:
                conn.execute("UPDATE identities SET refresh_token = ? WHERE provider = 'apple' AND subject = ?",
                             (refresh, claims["sub"]))
                conn.commit()
        if result.merge_token:
            return {"merge": result.merge_token}
        if result.user_id == current["id"]:
            return {"token": token}  # same player: keep the session
        accounts.end_session(conn, token)
        return {"token": accounts.start_session(conn, result.user_id)}

    @app.post("/api/app/logout")
    def app_logout(request: Request, conn=Depends(get_conn)):
        accounts.end_session(conn, bearer(request))
        return {"ok": True}

    @app.post("/api/app/delete-account")
    def app_delete_account(request: Request, conn=Depends(get_conn)):
        """Delete the player and everything of theirs (the App Store requires this in-app)."""
        if bearer(request) is None:
            raise HTTPException(401, "The app's session token is missing.")
        user = resolve_user(request, Response(), conn, create=False)
        accounts.delete_user(conn, user["id"])
        return {"ok": True}

    @app.post("/auth/logout")
    def logout(request: Request, conn=Depends(get_conn)):
        accounts.end_session(conn, request.cookies.get(SESSION_COOKIE))
        resp = RedirectResponse("/", 303)
        resp.delete_cookie(SESSION_COOKIE)
        resp.delete_cookie(LEGACY_COOKIE)
        return resp

    @app.post("/account/delete")
    def delete_account(request: Request, response: Response, conn=Depends(get_conn)):
        user = resolve_user(request, response, conn, create=False)
        if user:
            accounts.delete_user(conn, user["id"])
        resp = RedirectResponse("/?deleted=1", 303)
        resp.delete_cookie(SESSION_COOKIE)
        resp.delete_cookie(LEGACY_COOKIE)
        return resp

    # Site-wide numbers for page footers, the same for everyone: Vercel's CDN may
    # serve them for a few minutes, so a page view doesn't count every puzzle.
    SHARED_CACHE = "public, max-age=60, s-maxage=300, stale-while-revalidate=3600"

    @app.get("/api/stats")
    def stats(response: Response, conn=Depends(get_conn)):
        response.headers["Cache-Control"] = SHARED_CACHE
        n = conn.execute(
            "SELECT COUNT(*) AS positions, COALESCE(SUM(attempts), 0) AS attempts FROM positions"
        ).fetchone()
        return {"positions": n["positions"], "attempts": n["attempts"]}

    @app.get("/api/model")
    def model(response: Response, conn=Depends(get_conn)):
        response.headers["Cache-Control"] = SHARED_CACHE
        g = service.get_gamma(conn)
        n = conn.execute("SELECT n FROM model_params WHERE name='gamma'").fetchone()["n"]
        return {"gamma": {"mu": g.mu, "sigma": g.sigma, "n": n,
                          "elo_per_doubling": round(g.mu * trueskill.ELO_PER_MU),
                          "elo_per_doubling_sd": round(g.sigma * trueskill.ELO_PER_MU)},
                "t_ref": timemodel.T_REF}

    @app.get("/api/imports")
    def list_imports(user=Depends(optional_user), conn=Depends(get_conn)):
        ids = accounts.identities(conn, user["id"]) if user else []
        return {
            "signed_in": bool(ids),
            "providers": [{"key": k, "label": v} for k, v in imports.PROVIDERS.items()],
            "game_choices": list(imports.GAME_CHOICES),
            # Usernames of linked accounts that have games to import.
            "suggested": [{"provider": i["provider"], "username": i["username"]}
                          for i in ids if i["provider"] in imports.PROVIDERS],
            "imports": [imports.import_json(r) for r in imports.list_imports(conn, user["id"])]
                       if user else [],
            "your_puzzles": imports.pool_size(conn, user["id"]) if user else 0,
            "starts_immediately": imports.dispatch_configured(),
        }

    @app.post("/api/imports")
    def start_import(body: ImportIn, user=Depends(optional_user), conn=Depends(get_conn)):
        if not user or not accounts.identities(conn, user["id"]):
            raise HTTPException(403, "Sign in to import your games.")
        if user["blocked_at"] is not None:
            raise HTTPException(403, BLOCKED)
        if not body.agree:
            raise HTTPException(400, "Please agree to adding these games' positions to the puzzle pool.")
        try:
            row = imports.request_import(conn, user["id"], body.provider, body.username,
                                         body.max_games)
        except imports.ImportRejected as e:
            raise HTTPException(400, str(e))
        return {"import": imports.import_json(row), "started": imports.dispatch_worker()}

    # --- Site-wide: suggestions and donations ---------------------------------

    def donate_url() -> str | None:
        url = security.safe_url(os.environ.get("DONATE_URL", ""))
        return url if url and url.startswith("https://") else None

    def donate_via(url: str) -> str:
        """A friendly name for the payment provider, from the link's host."""
        host = urllib.parse.urlsplit(url).hostname or ""
        for domain, name in DONATE_PROVIDERS.items():
            if host == domain or host.endswith("." + domain):
                return name
        return host.removeprefix("www.")

    @app.get("/api/site")
    def site():
        url = donate_url()
        return {"donate": url is not None, "donate_url": url, "donate_via": donate_via(url) if url else None,
                "version": changelog.version()}

    @app.get("/api/changelog")
    def changelog_api():
        return {"version": changelog.version(), "releases": changelog.releases()}

    @app.get("/changelog")
    def changelog_page(request: Request):
        return html_page(request, "changelog.html")

    @app.get("/donate")
    def donate(request: Request):
        return html_page(request, "donate.html")  # the page reads the link from /api/site

    @app.get("/donate/qr.svg")
    def donate_qr():
        url = donate_url()
        if not url:
            raise HTTPException(404, "Donations aren't set up yet.")
        import io

        import segno

        out = io.BytesIO()
        # Dark on white whatever the theme, with a quiet zone: what phone cameras need.
        segno.make(url, error="m").save(out, kind="svg", scale=1, border=4, dark="#000", light="#fff",
                                        xmldecl=False, omitsize=True, svgclass=None, lineclass=None)
        return Response(out.getvalue(), media_type="image/svg+xml",
                        headers={"Cache-Control": "public, max-age=3600"})

    @app.post("/api/feedback")
    def send_feedback(body: FeedbackIn, request: Request, user=Depends(optional_user),
                      conn=Depends(get_conn)):
        if not security.allow(conn, f"feedback:{security.client_key(request)}", FEEDBACK_PER_HOUR, 3600):
            raise HTTPException(429, "Thanks! That's a lot of suggestions at once: please try again later.")
        try:
            row = feedback.submit(conn, user["id"] if user else None, body.message, body.contact,
                                  body.page)
        except feedback.FeedbackError as e:
            raise HTTPException(400, str(e))
        sender = "a guest"
        if user and accounts.identities(conn, user["id"]):
            sender = profiles.public_name(user, accounts.identities(conn, user["id"]))
        feedback.notify(row, sender, f"{public_base(request)}/admin#feedback")
        return {"id": row["id"]}

    @app.get("/feedback")
    def feedback_page(request: Request):
        return html_page(request, "feedback.html")

    # --- Admin (see admin.py). Every route 404s for non-admins. ---------------

    def admin_call(fn, *args):
        try:
            return fn(*args)
        except admin.AdminError as e:
            raise HTTPException(400 if "no such" not in str(e) else 404, str(e))

    @app.get("/api/admin/overview")
    def admin_overview(me=Depends(admin_user), conn=Depends(get_conn)):
        return {**admin.overview(conn), "summary": summary.status(conn)}

    @app.post("/api/admin/summary")
    def admin_send_summary(request: Request, me=Depends(admin_user), conn=Depends(get_conn)):
        """Send the daily summary now (e.g. to check the email set-up)."""
        return summary.send_daily(conn, public_base(request), force=True)

    @app.get("/api/cron/daily-summary", include_in_schema=False)
    def cron_daily_summary(request: Request, conn=Depends(get_conn)):
        """Called by Vercel's cron (vercel.json), which sends CRON_SECRET as a bearer token."""
        secret = os.environ.get("CRON_SECRET", "")
        if not secret:
            raise HTTPException(404, "Not found")
        given = request.headers.get("authorization", "")
        if not secrets.compare_digest(given.encode(), f"Bearer {secret}".encode()):
            raise HTTPException(401, "Unauthorized")
        return summary.send_daily(conn, public_base(request))

    @app.get("/api/admin/puzzles")
    def admin_puzzles(q: str = "", source: str = "", status: str = "", sort: str = "id",
                      dir: str = "", offset: int = 0, me=Depends(admin_user), conn=Depends(get_conn)):
        return admin.puzzles(conn, q, source, status, sort, dir, offset)

    @app.get("/api/admin/puzzles/{position_id}")
    def admin_puzzle(position_id: int, me=Depends(admin_user), conn=Depends(get_conn)):
        out = admin.puzzle(conn, position_id)
        if out is None:
            raise HTTPException(404, "no such puzzle")
        return out

    @app.post("/api/admin/puzzles/{position_id}")
    def admin_puzzle_update(position_id: int, body: PuzzleAdminIn, me=Depends(admin_user),
                            conn=Depends(get_conn)):
        admin_call(admin.set_puzzle_disabled, conn, me, position_id, body.disabled, body.reason)
        return admin.puzzle(conn, position_id)

    @app.get("/api/admin/users")
    def admin_users(q: str = "", status: str = "", sort: str = "newest", offset: int = 0,
                    me=Depends(admin_user), conn=Depends(get_conn)):
        return admin.users(conn, q, status, sort, offset)

    @app.get("/api/admin/users/{public_id}")
    def admin_user_detail(public_id: str, me=Depends(admin_user), conn=Depends(get_conn)):
        return admin_call(admin.user, conn, public_id)

    @app.get("/api/admin/users/{public_id}/attempts")
    def admin_user_attempts(public_id: str, offset: int = 0, me=Depends(admin_user), conn=Depends(get_conn)):
        return admin_call(admin.user_attempts, conn, public_id, offset)

    @app.post("/api/admin/users/{public_id}/supporter")
    def admin_supporter(public_id: str, body: SupporterIn, me=Depends(admin_user), conn=Depends(get_conn)):
        admin_call(admin.set_supporter, conn, me, public_id, body.supporter, body.note)
        return admin.user(conn, public_id)

    @app.post("/api/admin/users/{public_id}/block")
    def admin_block(public_id: str, body: BlockIn, me=Depends(admin_user), conn=Depends(get_conn)):
        admin_call(admin.block, conn, me, public_id, body.reason)
        return admin.user(conn, public_id)

    @app.post("/api/admin/users/{public_id}/unblock")
    def admin_unblock(public_id: str, body: BlockIn, me=Depends(admin_user), conn=Depends(get_conn)):
        admin_call(admin.unblock, conn, me, public_id, body.reason)
        return admin.user(conn, public_id)

    @app.get("/api/admin/imports")
    def admin_imports(status: str = "", offset: int = 0, me=Depends(admin_user),
                      conn=Depends(get_conn)):
        return admin.imports_view(conn, status, offset)

    @app.post("/api/admin/imports/{import_id}/retry")
    def admin_retry_import(import_id: int, me=Depends(admin_user), conn=Depends(get_conn)):
        admin_call(admin.retry_import, conn, me, import_id)
        return admin.imports_view(conn)

    @app.post("/api/admin/imports/{import_id}/cancel")
    def admin_cancel_import(import_id: int, me=Depends(admin_user), conn=Depends(get_conn)):
        admin_call(admin.cancel_import, conn, me, import_id)
        return admin.imports_view(conn)

    @app.post("/api/admin/imports/start-worker")
    def admin_start_worker(me=Depends(admin_user), conn=Depends(get_conn)):
        return {"started": admin.start_worker(conn, me), **admin.imports_view(conn)}

    @app.get("/api/admin/feedback")
    def admin_feedback(status: str = "new", offset: int = 0, me=Depends(admin_user),
                       conn=Depends(get_conn)):
        return admin.feedback(conn, status, offset)

    @app.post("/api/admin/feedback/{feedback_id}")
    def admin_feedback_update(feedback_id: int, body: FeedbackAdminIn, me=Depends(admin_user),
                              conn=Depends(get_conn)):
        admin_call(admin.set_feedback_status, conn, me, feedback_id, body.status)
        return {"ok": True}

    @app.get("/api/admin/calibration")
    def admin_calibration(days: float = 0, me=Depends(admin_user), conn=Depends(get_conn)):
        return admin.calibration(conn, days or None)

    @app.get("/api/admin/priors")
    def admin_priors(me=Depends(admin_user), conn=Depends(get_conn)):
        return admin.priors_status(conn)

    @app.post("/api/admin/priors")
    def admin_set_priors(body: PriorsIn, me=Depends(admin_user), conn=Depends(get_conn)):
        return admin.set_priors(conn, me, body.enabled)

    @app.post("/api/admin/rerate")
    def admin_rerate(me=Depends(admin_user), conn=Depends(get_conn)):
        return admin.rerate(conn, me)

    @app.get("/api/admin/log")
    def admin_log(offset: int = 0, me=Depends(admin_user), conn=Depends(get_conn)):
        return admin.log(conn, offset)

    @app.get("/admin")
    def admin_page(request: Request, me=Depends(admin_user)):
        return html_page(request, "admin.html")

    @app.get("/api/leaderboard")
    def leaderboard(board: str = "rating", period: str = "all", club: str = "",
                    user=Depends(optional_user), conn=Depends(get_conn)):
        info = None
        if club:
            try:
                info = clubs.member_of(conn, club, user["id"]) if user else None
            except clubs.NotFound:
                info = None
            if info is None:
                raise HTTPException(404, "No such club, or you're not a member.")
        club_id = info["id"] if info else None
        if board == "streak":
            out = profiles.streak_board(conn, user, club_id=club_id)
        elif board == "storm":
            out = profiles.storm_board(conn, period if period in profiles.PERIODS else "all", user,
                                       club_id=club_id)
        else:
            out = profiles.rating_board(conn, user, club_id=club_id)
        out["club"] = {"id": info["id"], "name": info["name"]} if info else None
        return out

    # --- Clubs ----------------------------------------------------------------

    def club_player(user, conn):
        """Clubs are for signed-in players who aren't blocked."""
        if not user or not accounts.identities(conn, user["id"]):
            raise HTTPException(403, "Sign in to start or join a club.")
        if user["blocked_at"] is not None:
            raise HTTPException(403, BLOCKED)
        return user

    def club_call(fn, *args):
        try:
            return fn(*args)
        except clubs.NotFound as e:
            raise HTTPException(404, str(e))
        except clubs.ClubError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/clubs")
    def my_clubs(user=Depends(optional_user), conn=Depends(get_conn)):
        signed_in = bool(user and accounts.identities(conn, user["id"]))
        return {"signed_in": signed_in, "clubs": clubs.mine(conn, user["id"]) if signed_in else [],
                "max_owned": clubs.MAX_OWNED}

    @app.post("/api/clubs")
    def create_club(body: ClubIn, user=Depends(optional_user), conn=Depends(get_conn)):
        user = club_player(user, conn)
        club_id = club_call(clubs.create, conn, user["id"], body.name or "")
        return clubs.detail(conn, user["id"], club_id)

    def with_code(request: Request, conn, fn, *args):
        """Look up an invite code. Only wrong codes count towards the limit, so a
        whole club joining from the same wifi is fine but guessing isn't."""
        key = f"club-code:{security.client_key(request)}"
        if security.blocked(conn, key, CLUB_CODES_PER_HOUR, 3600):
            raise HTTPException(429, "Too many wrong invite codes. Please wait a while.")
        try:
            return club_call(fn, *args)
        except HTTPException as e:
            if e.status_code == 404:
                security.allow(conn, key, CLUB_CODES_PER_HOUR, 3600)
            raise

    @app.get("/api/clubs/invite/{code}")
    def club_invite(code: str, request: Request, user=Depends(optional_user), conn=Depends(get_conn)):
        return with_code(request, conn, clubs.preview, conn, code, user["id"] if user else None)

    @app.post("/api/clubs/join")
    def join_club(body: ClubJoinIn, request: Request, user=Depends(optional_user), conn=Depends(get_conn)):
        user = club_player(user, conn)
        club_id = with_code(request, conn, clubs.join, conn, user["id"], body.code)
        return clubs.detail(conn, user["id"], club_id)

    @app.get("/api/clubs/{club_id}")
    def club_detail(club_id: str, user=Depends(optional_user), conn=Depends(get_conn)):
        if not user:
            raise HTTPException(404, "No such club, or you're not a member.")
        return club_call(clubs.detail, conn, user["id"], club_id)

    @app.post("/api/clubs/{club_id}")
    def update_club(club_id: str, body: ClubIn, user=Depends(optional_user), conn=Depends(get_conn)):
        user = club_player(user, conn)
        if body.name is not None:
            club_call(clubs.rename, conn, user["id"], club_id, body.name)
        if body.new_code:
            club_call(clubs.reset_code, conn, user["id"], club_id)
        return club_call(clubs.detail, conn, user["id"], club_id)

    @app.post("/api/clubs/{club_id}/leave")
    def leave_club(club_id: str, user=Depends(optional_user), conn=Depends(get_conn)):
        user = club_player(user, conn)
        club_call(clubs.leave, conn, user["id"], club_id)
        return {"ok": True}

    @app.post("/api/clubs/{club_id}/remove")
    def remove_club_member(club_id: str, body: ClubMemberIn, user=Depends(optional_user),
                           conn=Depends(get_conn)):
        user = club_player(user, conn)
        row = conn.execute("SELECT id FROM users WHERE public_id = ?", (body.player,)).fetchone()
        if row:
            club_call(clubs.remove_member, conn, user["id"], club_id, row["id"])
        return club_call(clubs.detail, conn, user["id"], club_id)

    @app.post("/api/clubs/{club_id}/delete")
    def delete_club(club_id: str, user=Depends(optional_user), conn=Depends(get_conn)):
        user = club_player(user, conn)
        club_call(clubs.delete, conn, user["id"], club_id)
        return {"ok": True}

    @app.get("/api/profile")
    def my_profile(user=Depends(current_user), conn=Depends(get_conn)):
        return profiles.profile(conn, user, private=True)

    @app.get("/api/players/{public_id}")
    def player(public_id: str, conn=Depends(get_conn)):
        out = profiles.public_profile(conn, public_id)
        if out is None:
            raise HTTPException(404, "No such player, or they've chosen not to appear in public.")
        return out

    @app.post("/api/settings")
    def save_settings(body: SettingsIn, user=Depends(optional_user), conn=Depends(get_conn)):
        if not user or not accounts.identities(conn, user["id"]):
            raise HTTPException(403, "Sign in to change these settings.")
        if user["blocked_at"] is not None:
            raise HTTPException(403, BLOCKED)
        try:
            profiles.update_settings(
                conn, user, leaderboard=body.leaderboard, supporter_badge=body.supporter_badge,
                display_name=body.display_name or None, clear_name=body.display_name == "")
        except profiles.SettingsError as e:
            raise HTTPException(400, str(e))
        return profiles.profile(conn, accounts.get_user(conn, user["id"]), private=True)

    def storm_puzzle(conn, pos) -> dict | None:
        if pos is None:
            return None
        return {"id": pos["id"], "fen": pos["fen"], "check": service.in_check(pos["fen"]),
                "last_move": service.last_move(pos),
                "legal": service.legal_moves(conn, pos["id"]),
                "rating": rating_json(Rating(pos["mu"], pos["sigma"]))}

    @app.get("/api/storm")
    def storm_info(user=Depends(optional_user), conn=Depends(get_conn)):
        return {"records": storm.records(conn, user) if user else None,
                "rules": {"duration": storm.DURATION, "penalty": storm.PENALTY,
                          "bonus": storm.BONUS, "bonus_every": storm.BONUS_EVERY}}

    @app.post("/api/storm/start")
    def storm_start(user=Depends(current_user), conn=Depends(get_conn)):
        run, pos = storm.start(conn, user)
        if pos is None:
            raise HTTPException(404, "No puzzles yet")
        return {"run": storm.run_json(run), "puzzle": storm_puzzle(conn, pos)}

    @app.post("/api/storm/{run_id}/move")
    def storm_move(run_id: str, body: StormMoveIn, user=Depends(current_user),
                   conn=Depends(get_conn)):
        try:
            res, nxt = storm.move(conn, user, run_id, body.position_id, body.uci)
        except storm.StormError as e:
            raise HTTPException(409, str(e))
        except ValueError:
            raise HTTPException(400, "Illegal move")
        return {"correct": res.correct, "classification": res.classification,
                "played": res.played_san, "best": res.best_san, "best_uci": res.best_uci,
                "run": storm.run_json(res.run), "puzzle": storm_puzzle(conn, nxt),
                "summary": storm.summary(conn, user, res.run) if res.ended else None}

    @app.post("/api/storm/{run_id}/end")
    def storm_end(run_id: str, user=Depends(current_user), conn=Depends(get_conn)):
        try:
            run = storm.finish(conn, user, run_id)
        except storm.StormError as e:
            raise HTTPException(404, str(e))
        return {"run": storm.run_json(run), "summary": storm.summary(conn, user, run)}

    @app.get("/api/puzzle/next")
    def next_puzzle(pool: str = "all", clock: str = "varied", user=Depends(current_user),
                    conn=Depends(get_conn)):
        mine = pool == "mine"
        issued = service.issue_puzzle(conn, user, mine=mine, clock=clock)
        if issued is None and mine:
            raise HTTPException(404, "No puzzles from your games yet. Import some games first.")
        if issued is None:
            raise HTTPException(404, "No puzzles yet - run `python -m dontblunder demo` or ingest some games")
        pos, issue = issued
        return {
            "id": pos["id"],
            "ticket": issue["id"],
            "time_limit": issue["time_limit"],
            "clock": issue["clock_mode"],
            "fen": pos["fen"],
            "check": service.in_check(pos["fen"]),
            "last_move": service.last_move(pos),
            "legal": service.legal_moves(conn, pos["id"]),
            "rating": rating_json(Rating(pos["mu"], pos["sigma"])),
            "attempts": pos["attempts"],
            "passes": pos["passes"],
            **_yours(conn, user["id"], pos["id"]),
            "me": user_json(user, conn),
        }

    @app.post("/api/puzzle/{position_id}/skip")
    def skip(position_id: int, body: SkipIn, user=Depends(current_user), conn=Depends(get_conn)):
        try:
            service.skip_puzzle(conn, user, position_id, body.ticket)
        except service.InvalidIssue as e:
            raise HTTPException(409, str(e))
        return {"ok": True}

    @app.post("/api/puzzle/{position_id}/attempt")
    def attempt(position_id: int, body: AttemptIn, user=Depends(current_user),
                conn=Depends(get_conn)):
        cache: dict = {}  # badge inputs an attempt can't change, fetched once
        had = badges.earned_ids(conn, user, cache)
        try:
            res = service.submit_attempt(conn, user, position_id, body.uci, body.ticket,
                                         body.time_used)
        except service.InvalidIssue as e:
            raise HTTPException(409, str(e))
        except KeyError:
            raise HTTPException(404, "Unknown puzzle")
        except ValueError:
            raise HTTPException(400, "Illegal move")
        pos = conn.execute("SELECT * FROM positions WHERE id = ?", (position_id,)).fetchone()
        moves = [dict(m) for m in service.move_table(conn, position_id)]
        for m in moves:
            del m["position_id"]
            m["classification"] = classify(m["loss"]).value
        return {
            "outcome": res.outcome.value,
            "classification": res.classification,
            "loss": res.loss,
            "rated": res.rated,
            "streak": res.streak,
            # Badges this attempt earned (the result panel announces them).
            "new_badges": [b for b in badges.badges(conn, accounts.get_user(conn, user["id"]), cache=cache)["earned"]
                           if b["id"] not in had] if res.rated else [],
            "time": {"limit": res.time_limit, "used": round(res.time_used, 2),
                     "timed_out": res.timed_out, "scored_at": res.scored_at,
                     "expected_pass": round(timemodel.pass_probability(
                         res.user_before, res.puzzle_before, res.gamma_before, res.time_limit), 3)},
            "gamma": {"before": round(res.gamma_before.mu * trueskill.ELO_PER_MU),
                      "after": round(res.gamma_after.mu * trueskill.ELO_PER_MU)},
            "user": {"before": rating_json(res.user_before), "after": rating_json(res.user_after)},
            "puzzle": {"before": rating_json(res.puzzle_before),
                       "after": rating_json(res.puzzle_after)},
            "game": {
                "blunder_uci": pos["blunder_uci"], "blunder_san": pos["blunder_san"],
                "blunder_loss": pos["blunder_loss"], "mover_elo": pos["mover_elo"],
                "url": security.safe_url(pos["game_url"]), "white": pos["white"], "black": pos["black"],
                "time_control": pos["time_control"], "source": pos["source"],
                "occurrences": pos["occurrences"],
                **_yours(conn, user["id"], position_id),
            },
            "moves": moves,
        }

    @app.get("/")
    def landing(request: Request):
        return html_page(request, "index.html")

    @app.get("/play")
    def play(request: Request):
        return html_page(request, "play.html")

    @app.get("/leaderboard")
    def leaderboard_page(request: Request):
        return html_page(request, "leaderboard.html")

    @app.get("/about")
    def about_page(request: Request):
        return html_page(request, "about.html")

    @app.get("/clubs")
    def clubs_page(request: Request):
        return html_page(request, "clubs.html")

    @app.get("/join/{code}")
    def club_join_page(request: Request, code: str):
        return html_page(request, "clubs.html")  # the page reads the code from its URL

    @app.get("/settings")
    def settings_page(request: Request):
        return html_page(request, "settings.html")

    @app.get("/profile")
    def profile_page(request: Request):
        return html_page(request, "profile.html")

    @app.get("/player/{public_id}")
    def player_page(request: Request, public_id: str, conn=Depends(get_conn)):
        # The page reads the id from its URL; the link preview names the player.
        p = profiles.public_profile(conn, public_id)
        og = None
        if p:
            bits = [f"Rating {p['rating']['elo']}{'?' if p['rating']['provisional'] else ''}",
                    f"{p['passes']} puzzles solved"]
            if p["streak"]["best"]:
                bits.append(f"best streak {p['streak']['best']}")
            og = {"title": f"{p['name']} on Don't Blunder??",
                  "description": " · ".join(bits) + ". Chess training from real blunders."}
        return html_page(request, "profile.html", og=og)

    @app.get("/storm")
    def storm_page(request: Request):
        return html_page(request, "storm.html")

    @app.get("/import")
    def import_page(request: Request):
        return html_page(request, "import.html")

    def legal_page(request: Request, name: str) -> HTMLResponse:
        contact = os.environ.get("CONTACT_EMAIL", "").strip()
        contact_html = (f'<a href="mailto:{escape(contact)}">{escape(contact)}</a>' if contact
                        else "the contact address that will be published on this page")
        return html_page(request, f"{name}.html", extra={"CONTACT": contact_html})

    @app.get("/terms")
    def terms(request: Request):
        return legal_page(request, "terms")

    @app.get("/privacy")
    def privacy(request: Request):
        return legal_page(request, "privacy")

    # Browsers and home-screen installs look for these at the site root.
    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return FileResponse(STATIC / "brand" / "favicon.ico")

    @app.get("/manifest.webmanifest", include_in_schema=False)
    def manifest():
        return FileResponse(STATIC / "manifest.webmanifest",
                            media_type="application/manifest+json")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app
