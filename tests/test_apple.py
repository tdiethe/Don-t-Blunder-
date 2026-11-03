"""Sign in with Apple: checking Apple's identity tokens, and the app's endpoint."""

import base64
import hashlib
import json
import random
import time

import pytest

from dontblunder import apple

from .test_app_auth import app_client, app_sign_in, me
from .test_auth import fake, make_client, play_one  # noqa: F401 (fixtures)


def _prime(bits, rng):
    while True:
        n = rng.getrandbits(bits) | (1 << (bits - 1)) | 1
        d, r = n - 1, 0
        while d % 2 == 0:
            d, r = d // 2, r + 1
        for _ in range(24):
            x = pow(rng.randrange(2, n - 1), d, n)
            if x in (1, n - 1):
                continue
            for _ in range(r - 1):
                x = pow(x, 2, n)
                if x == n - 1:
                    break
            else:
                break
        else:
            return n


class Signer:
    """A stand-in for Apple: an RSA key (made here, test-only) that signs tokens."""

    def __init__(self, kid="test-key", seed=1):
        rng = random.Random(seed)
        self.e, self.kid = 65537, kid
        while True:
            p, q = _prime(512, rng), _prime(512, rng)
            phi = (p - 1) * (q - 1)
            if p != q and phi % self.e:
                break
        self.n, self.d = p * q, pow(self.e, -1, phi)

    def keys(self):
        return {self.kid: (self.n, self.e)}

    def token(self, nonce="raw-nonce", **claims):
        enc = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()  # noqa: E731
        body = {"iss": apple.ISSUER, "aud": apple.DEFAULT_AUDIENCE, "sub": "001234.abcd",
                "exp": time.time() + 600, "iat": time.time(), "nonce": apple.nonce_hash(nonce), **claims}
        signing = f"{enc({'alg': 'RS256', 'kid': self.kid})}.{enc(body)}"
        k = (self.n.bit_length() + 7) // 8
        t = apple.SHA256_PREFIX + hashlib.sha256(signing.encode()).digest()
        em = b"\x00\x01" + b"\xff" * (k - len(t) - 3) + b"\x00" + t
        sig = pow(int.from_bytes(em, "big"), self.d, self.n).to_bytes(k, "big")
        return f"{signing}.{base64.urlsafe_b64encode(sig).rstrip(b'=').decode()}"


@pytest.fixture
def signer(monkeypatch):
    s = Signer()
    apple._keys.clear()
    monkeypatch.setattr(apple, "fetch_keys", s.keys)
    return s


def test_verifies_a_good_token(signer):
    claims = apple.verify(signer.token(), "raw-nonce", env={}, fetch=signer.keys)
    assert claims["sub"] == "001234.abcd"


@pytest.mark.parametrize("change, why", [
    ({"aud": "com.someone.else"}, "audience"),
    ({"iss": "https://evil.example"}, "issuer"),
    ({"exp": time.time() - 3600}, "expired"),
    ({"nonce": apple.nonce_hash("other")}, "nonce"),
    ({"sub": ""}, "subject"),
])
def test_refuses_bad_claims(signer, change, why):
    with pytest.raises(apple.AppleError, match=why):
        apple.verify(signer.token(**change), "raw-nonce", env={}, fetch=signer.keys)


def test_refuses_forged_or_tampered_tokens(signer):
    good = signer.token()
    head, body, sig = good.split(".")
    other = json.loads(base64.urlsafe_b64decode(body + "=="))
    other["sub"] = "someone-else"
    forged_body = base64.urlsafe_b64encode(json.dumps(other).encode()).rstrip(b"=").decode()
    with pytest.raises(apple.AppleError, match="signature"):
        apple.verify(f"{head}.{forged_body}.{sig}", "raw-nonce", env={}, fetch=signer.keys)
    # Signed by a different key under the same key id.
    with pytest.raises(apple.AppleError, match="signature"):
        apple.verify(Signer(seed=2).token(), "raw-nonce", env={}, fetch=signer.keys)
    # Unsigned ("alg": "none") and garbage.
    none_head = base64.urlsafe_b64encode(b'{"alg":"none","kid":"test-key"}').rstrip(b"=").decode()
    with pytest.raises(apple.AppleError, match="algorithm"):
        apple.verify(f"{none_head}.{body}.", "raw-nonce", env={}, fetch=signer.keys)
    with pytest.raises(apple.AppleError, match="malformed"):
        apple.verify("not-a-token", "raw-nonce", env={}, fetch=signer.keys)


def test_unknown_key_refetches_once(signer):
    calls = []
    apple._keys.clear()
    apple._keys["old"] = (3, 3)

    def fetch():
        calls.append(1)
        return signer.keys()

    assert apple.verify(signer.token(), "raw-nonce", env={}, fetch=fetch)["sub"]
    assert apple.verify(signer.token(), "raw-nonce", env={}, fetch=fetch)["sub"]
    assert len(calls) == 1


def test_app_sign_in_with_apple(make_client, fake, signer):
    c, guest = app_client(make_client)
    play_one(c)
    r = c.post("/api/app/apple", json={"identity_token": signer.token(), "nonce": "raw-nonce", "name": "Ann  Lee"})
    assert r.status_code == 200 and r.json() == {"token": guest}  # the guest becomes the account
    u = me(c)
    assert u["signed_in"] and u["attempts"] == 1 and u["name"] == "Ann L."  # shortened in public, as for Google
    assert {"provider": "apple", "username": "Ann Lee"} in [
        {k: a[k] for k in ("provider", "username")} for a in u["accounts"]]

    # A new install signing in again (Apple doesn't send the name this time): same account, name kept.
    c2, _ = app_client(make_client)
    r = c2.post("/api/app/apple", json={"identity_token": signer.token(), "nonce": "raw-nonce"})
    c2.headers["Authorization"] = f"Bearer {r.json()['token']}"
    assert me(c2)["attempts"] == 1 and me(c2)["name"] == "Ann L."

    # Someone signed in with lichess on their own account: offered a merge.
    c3, _ = app_client(make_client)
    q = app_sign_in(c3, fake, "lichess", "bob")
    c3.headers["Authorization"] = f"Bearer {c3.post('/api/app/token', json={'code': q['code']}).json()['token']}"
    r = c3.post("/api/app/apple", json={"identity_token": signer.token(), "nonce": "raw-nonce"})
    assert "merge" in r.json()

    # Bad tokens and missing sessions.
    assert c.post("/api/app/apple", json={"identity_token": signer.token(), "nonce": "wrong"}).status_code == 400
    assert make_client().post("/api/app/apple", json={"identity_token": "x", "nonce": "y"}).status_code == 401
