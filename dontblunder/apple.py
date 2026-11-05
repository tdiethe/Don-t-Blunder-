"""Sign in with Apple, from the iOS app.

The app gets an identity token from Apple (a JWT signed with RS256) and sends
it here. We check Apple's signature with Apple's published keys, that it was
issued for our app (``aud``: the bundle id), hasn't expired, and carries the
nonce the app chose (so a token can't be replayed). Its ``sub`` is the stable
Apple user id.

No third-party crypto library for that: verifying an RSA PKCS#1 v1.5 signature
is one modular exponentiation and a comparison with the exact expected encoding.

Revoking (Apple requires it when a player deletes their account): at sign-in the
app also sends Apple's one-off authorization code, which we exchange for a
refresh token and keep with the identity. Deleting the account (or unlinking
Apple) sends that token to Apple's revoke endpoint. Both calls authenticate with
a client secret: a short-lived JWT signed (ES256) with our Sign in with Apple
key, from ``APPLE_TEAM_ID``, ``APPLE_KEY_ID`` and ``APPLE_PRIVATE_KEY`` (the
.p8 file's contents). Without them, sign-in still works but nothing is revoked.
Signing uses the ``cryptography`` package: making signatures with a private key
is not something to hand-roll.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.parse
import urllib.request

ISSUER = "https://appleid.apple.com"
KEYS_URL = "https://appleid.apple.com/auth/keys"
TOKEN_URL = "https://appleid.apple.com/auth/token"
REVOKE_URL = "https://appleid.apple.com/auth/revoke"
SECRET_TTL = 300  # seconds a client secret is valid (Apple allows up to 6 months)
DEFAULT_AUDIENCE = "com.dontblunder.app"  # the iOS app's bundle id
LEEWAY = 60  # seconds of clock skew allowed
# DER prefix of DigestInfo for SHA-256 (RFC 8017, 9.2 note 1).
SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")

_keys: dict[str, tuple[int, int]] = {}  # kid -> (n, e), cached per process


class AppleError(Exception):
    """The token isn't valid for us; the message is for logs, not players."""


def _bundle_ids(env) -> list[str]:
    return [a.strip() for a in env.get("APPLE_BUNDLE_IDS", DEFAULT_AUDIENCE).split(",") if a.strip()]


def audiences(env=os.environ) -> set[str]:
    return set(_bundle_ids(env))


def client_id(env=os.environ) -> str:
    """The app our refresh tokens were issued to: the first of APPLE_BUNDLE_IDS."""
    return (_bundle_ids(env) or [DEFAULT_AUDIENCE])[0]


def _b64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _int(s: str) -> int:
    return int.from_bytes(_b64(s), "big")


def fetch_keys() -> dict[str, tuple[int, int]]:
    req = urllib.request.Request(KEYS_URL, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        data = json.loads(resp.read())
    return {k["kid"]: (_int(k["n"]), _int(k["e"])) for k in data["keys"]
            if k.get("kty") == "RSA" and k.get("alg", "RS256") == "RS256"}


def _key(kid: str, fetch) -> tuple[int, int]:
    if kid not in _keys:  # Apple rotates keys: refetch on an unknown id
        _keys.clear()
        _keys.update(fetch())
    if kid not in _keys:
        raise AppleError(f"unknown signing key {kid!r}")
    return _keys[kid]


def rsa_sha256_verify(message: bytes, signature: bytes, n: int, e: int) -> bool:
    k = (n.bit_length() + 7) // 8
    s = int.from_bytes(signature, "big")
    if len(signature) != k or s >= n:
        return False
    em = pow(s, e, n).to_bytes(k, "big")
    t = SHA256_PREFIX + hashlib.sha256(message).digest()
    if k < len(t) + 11:
        return False
    expected = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
    return hmac.compare_digest(em, expected)


def nonce_hash(raw_nonce: str) -> str:
    """What the app gives Apple: the SHA-256 (hex) of its raw nonce."""
    return hashlib.sha256(raw_nonce.encode()).hexdigest()


def verify(token: str, raw_nonce: str, env=os.environ, now: float | None = None,
           fetch=None) -> dict:
    """The token's claims, if it's a valid Apple identity token for this app."""
    try:
        head_b64, body_b64, sig_b64 = token.split(".")
        header = json.loads(_b64(head_b64))
        claims = json.loads(_b64(body_b64))
        signature = _b64(sig_b64)
    except (ValueError, json.JSONDecodeError) as e:
        raise AppleError(f"malformed token: {e}") from None
    if header.get("alg") != "RS256":
        raise AppleError(f"unexpected algorithm {header.get('alg')!r}")
    n, e = _key(str(header.get("kid")), fetch or fetch_keys)
    if not rsa_sha256_verify(f"{head_b64}.{body_b64}".encode(), signature, n, e):
        raise AppleError("bad signature")
    now = time.time() if now is None else now
    if claims.get("iss") != ISSUER:
        raise AppleError("wrong issuer")
    aud = claims.get("aud")
    if not (set(aud) if isinstance(aud, list) else {aud}) & audiences(env):
        raise AppleError(f"wrong audience {aud!r}")
    if not isinstance(claims.get("exp"), (int, float)) or claims["exp"] + LEEWAY < now:
        raise AppleError("expired")
    if not claims.get("sub"):
        raise AppleError("no subject")
    if not raw_nonce or not hmac.compare_digest(str(claims.get("nonce", "")), nonce_hash(raw_nonce)):
        raise AppleError("nonce mismatch")
    return claims


# --- Refresh tokens and revoking them ------------------------------------------


def revoking_configured(env=os.environ) -> bool:
    return all(env.get(k) for k in ("APPLE_TEAM_ID", "APPLE_KEY_ID", "APPLE_PRIVATE_KEY"))


def revoking_status(env=os.environ) -> str:
    """For /api/health: "off" (not set up), "bad key" (the key won't load) or "on"."""
    if not revoking_configured(env):
        return "off"
    try:
        client_secret(env)
    except Exception:
        return "bad key"
    return "on"


def _b64e(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def client_secret(env=os.environ, now: float | None = None) -> str:
    """A JWT, signed with our Sign in with Apple key, that identifies us to Apple."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

    now = int(time.time() if now is None else now)
    pem = env["APPLE_PRIVATE_KEY"].replace("\\n", "\n").strip().encode()  # one-line env values
    key = serialization.load_pem_private_key(pem, password=None)
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise AppleError("APPLE_PRIVATE_KEY isn't an EC key")
    header = {"alg": "ES256", "kid": env["APPLE_KEY_ID"]}
    claims = {"iss": env["APPLE_TEAM_ID"], "iat": now, "exp": now + SECRET_TTL,
              "aud": ISSUER, "sub": client_id(env)}
    signing = f"{_b64e(json.dumps(header).encode())}.{_b64e(json.dumps(claims).encode())}"
    r, s = decode_dss_signature(key.sign(signing.encode(), ec.ECDSA(hashes.SHA256())))
    return f"{signing}.{_b64e(r.to_bytes(32, 'big') + s.to_bytes(32, 'big'))}"


def _post(url: str, form: dict) -> bytes:
    req = urllib.request.Request(
        url, data=urllib.parse.urlencode(form).encode(),
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as resp:
        return resp.read()


def refresh_token(code: str, env=os.environ) -> str:
    """Exchange the app's authorization code (single use, valid 5 minutes)."""
    data = json.loads(_post(TOKEN_URL, {
        "client_id": client_id(env), "client_secret": client_secret(env),
        "code": code, "grant_type": "authorization_code"}))
    if not data.get("refresh_token"):
        raise AppleError("no refresh token in Apple's reply")
    return data["refresh_token"]


def revoke(token: str, env=os.environ) -> None:
    """Revoke a refresh token: the player's Apple ID is no longer tied to us."""
    _post(REVOKE_URL, {"client_id": client_id(env), "client_secret": client_secret(env),
                       "token": token, "token_type_hint": "refresh_token"})
