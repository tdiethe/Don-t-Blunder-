"""Sign in with Apple, from the iOS app.

The app gets an identity token from Apple (a JWT signed with RS256) and sends
it here. We check Apple's signature with Apple's published keys, that it was
issued for our app (``aud``: the bundle id), hasn't expired, and carries the
nonce the app chose (so a token can't be replayed). Its ``sub`` is the stable
Apple user id.

No third-party crypto library: verifying an RSA PKCS#1 v1.5 signature is one
modular exponentiation and a comparison with the exact expected encoding.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import time
import urllib.request

ISSUER = "https://appleid.apple.com"
KEYS_URL = "https://appleid.apple.com/auth/keys"
DEFAULT_AUDIENCE = "com.dontblunder.app"  # the iOS app's bundle id
LEEWAY = 60  # seconds of clock skew allowed
# DER prefix of DigestInfo for SHA-256 (RFC 8017, 9.2 note 1).
SHA256_PREFIX = bytes.fromhex("3031300d060960864801650304020105000420")

_keys: dict[str, tuple[int, int]] = {}  # kid -> (n, e), cached per process


class AppleError(Exception):
    """The token isn't valid for us; the message is for logs, not players."""


def audiences(env=os.environ) -> set[str]:
    return {a.strip() for a in env.get("APPLE_BUNDLE_IDS", DEFAULT_AUDIENCE).split(",") if a.strip()}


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
