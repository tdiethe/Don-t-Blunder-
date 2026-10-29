"""Sign-in with Lichess, Google and Chess.com (OAuth 2.0 authorization code + PKCE).

Providers are configured from the environment:

* Lichess: always available. Lichess needs no app registration; the client id
  is any name (``LICHESS_CLIENT_ID``, default "dont-blunder").
* Google: when ``GOOGLE_CLIENT_ID`` and ``GOOGLE_CLIENT_SECRET`` are set (from
  Google Cloud Console → Credentials → OAuth client, type "Web application").
* Chess.com: when ``CHESSCOM_CLIENT_ID`` is set (``CHESSCOM_CLIENT_SECRET`` if
  chess.com issued one). Chess.com grants OAuth access on application; the
  endpoints default to oauth.chess.com and can be overridden.

Google and Chess.com identify the user with an OpenID Connect ``id_token``. It
comes straight from the provider's token endpoint over TLS, so its claims are
read without verifying the signature (OpenID Connect Core §3.1.3.7).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Callable

from .fetch import USER_AGENT


@dataclass(frozen=True)
class Profile:
    subject: str  # stable id at the provider
    username: str
    rating: int | None = None


@dataclass(frozen=True)
class Provider:
    key: str
    label: str
    authorize_url: str
    token_url: str
    client_id: str
    scope: str
    profile: Callable[["Provider", dict], Profile]
    client_secret: str | None = None
    revoke: Callable[["Provider", str], None] | None = None


# --- HTTP helpers -----------------------------------------------------------

def _request(url: str, data: dict | None = None, token: str | None = None,
             method: str | None = None) -> dict:
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req, timeout=20) as resp:
        raw = resp.read()
    return json.loads(raw) if raw else {}


def jwt_claims(token: str) -> dict:
    payload = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


# --- PKCE / state -------------------------------------------------------------

def new_verifier() -> str:
    return secrets.token_urlsafe(48)


def challenge(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode()).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def authorize_redirect(p: Provider, redirect_uri: str, state: str, verifier: str) -> str:
    params = {
        "response_type": "code", "client_id": p.client_id, "redirect_uri": redirect_uri,
        "state": state, "code_challenge": challenge(verifier), "code_challenge_method": "S256",
    }
    if p.scope:
        params["scope"] = p.scope
    return f"{p.authorize_url}?{urllib.parse.urlencode(params)}"


def exchange_code(p: Provider, code: str, redirect_uri: str, verifier: str) -> dict:
    data = {"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri,
            "client_id": p.client_id, "code_verifier": verifier}
    if p.client_secret:
        data["client_secret"] = p.client_secret
    return _request(p.token_url, data)


# --- Providers ----------------------------------------------------------------

def _lichess_profile(p: Provider, tokens: dict) -> Profile:
    host = p.token_url.rsplit("/api/", 1)[0]
    account = _request(f"{host}/api/account", token=tokens["access_token"])
    perfs = account.get("perfs") or {}
    rating = next((perfs[k]["rating"] for k in ("rapid", "blitz", "classical")
                   if isinstance(perfs.get(k), dict) and "rating" in perfs[k]), None)
    return Profile(account["id"], account.get("username") or account["id"], rating)


def _lichess_revoke(p: Provider, access_token: str) -> None:
    # We only needed the token to read the account; don't keep it alive.
    try:
        _request(p.token_url, token=access_token, method="DELETE")
    except Exception:
        pass


def _oidc_profile(p: Provider, tokens: dict) -> Profile:
    claims = jwt_claims(tokens["id_token"])
    name = next((claims[k] for k in ("preferred_username", "username", "name", "nickname",
                                     "given_name") if claims.get(k)), None)
    return Profile(str(claims["sub"]), name or f"{p.label} player")


def providers_from_env(env=os.environ) -> dict[str, Provider]:
    lichess_host = env.get("LICHESS_HOST", "https://lichess.org").rstrip("/")
    out = {
        "lichess": Provider(
            "lichess", "Lichess", f"{lichess_host}/oauth", f"{lichess_host}/api/token",
            env.get("LICHESS_CLIENT_ID", "dont-blunder"), "", _lichess_profile,
            revoke=_lichess_revoke,
        ),
    }
    if env.get("GOOGLE_CLIENT_ID") and env.get("GOOGLE_CLIENT_SECRET"):
        out["google"] = Provider(
            "google", "Google",
            env.get("GOOGLE_AUTHORIZE_URL", "https://accounts.google.com/o/oauth2/v2/auth"),
            env.get("GOOGLE_TOKEN_URL", "https://oauth2.googleapis.com/token"),
            env["GOOGLE_CLIENT_ID"], "openid profile", _oidc_profile,
            client_secret=env["GOOGLE_CLIENT_SECRET"],
        )
    if env.get("CHESSCOM_CLIENT_ID"):
        out["chesscom"] = Provider(
            "chesscom", "Chess.com",
            env.get("CHESSCOM_AUTHORIZE_URL", "https://oauth.chess.com/authorize"),
            env.get("CHESSCOM_TOKEN_URL", "https://oauth.chess.com/token"),
            env["CHESSCOM_CLIENT_ID"], env.get("CHESSCOM_SCOPE", "openid profile"),
            _oidc_profile, client_secret=env.get("CHESSCOM_CLIENT_SECRET") or None,
        )
    return out


def safe_next(path: str | None) -> str:
    """Only allow same-site relative redirects after sign-in."""
    if path and path.startswith("/") and not path.startswith("//") and "\\" not in path:
        return path
    return "/profile"  # where you land after signing in, unless a page asked otherwise
