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


# --- Revoking Apple sign-in (Apple requires it when an account is deleted) ------


@pytest.fixture
def apple_key(monkeypatch):
    """Our Sign in with Apple key (made here, test-only), set as on Vercel."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    pem = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                            serialization.NoEncryption()).decode()
    monkeypatch.setenv("APPLE_TEAM_ID", "TEAM123")
    monkeypatch.setenv("APPLE_KEY_ID", "KEY123")
    monkeypatch.setenv("APPLE_PRIVATE_KEY", pem.replace("\n", "\\n"))  # as a one-line env value
    return key


@pytest.fixture
def apple_server(monkeypatch):
    """Stands in for Apple's token and revoke endpoints; records what we sent."""
    calls = []

    def post(url, form):
        calls.append((url, form))
        if calls[-1][0] == apple.TOKEN_URL:
            if form["code"] == "bad-code":
                raise OSError("Apple said no")
            return json.dumps({"refresh_token": f"rt-for-{form['code']}", "access_token": "at"}).encode()
        if form["token"] == "rt-for-flaky":
            raise OSError("Apple is down")
        return b""

    monkeypatch.setattr(apple, "_post", post)
    return calls


def test_client_secret_is_signed_with_our_key(apple_key):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

    secret = apple.client_secret(now=1000)
    head, body, sig = secret.split(".")
    dec = lambda s: base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))  # noqa: E731
    assert json.loads(dec(head)) == {"alg": "ES256", "kid": "KEY123"}
    assert json.loads(dec(body)) == {"iss": "TEAM123", "iat": 1000, "exp": 1000 + apple.SECRET_TTL,
                                     "aud": apple.ISSUER, "sub": apple.DEFAULT_AUDIENCE}
    raw = dec(sig)
    assert len(raw) == 64  # JWS wants r || s, not DER
    der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
    apple_key.public_key().verify(der, f"{head}.{body}".encode(), ec.ECDSA(hashes.SHA256()))  # raises if bad


def _apple_sign_in(c, signer, code, sub="001234.abcd"):
    r = c.post("/api/app/apple", json={"identity_token": signer.token(sub=sub), "nonce": "raw-nonce",
                                       "authorization_code": code})
    assert r.status_code == 200
    if "token" in r.json():
        c.headers["Authorization"] = f"Bearer {r.json()['token']}"
    return r.json()


def test_deleting_the_account_revokes_apple(make_client, signer, apple_key, apple_server):
    c, _ = app_client(make_client)
    _apple_sign_in(c, signer, "code-1")
    exchange = apple_server[0]
    assert exchange[0] == apple.TOKEN_URL and exchange[1]["grant_type"] == "authorization_code"
    assert exchange[1]["client_id"] == apple.DEFAULT_AUDIENCE and exchange[1]["code"] == "code-1"
    assert "rt-for-code-1" not in json.dumps(me(c))  # never sent back to the app
    assert c.post("/api/app/delete-account").json() == {"ok": True}
    url, form = apple_server[-1]
    assert url == apple.REVOKE_URL and form["token"] == "rt-for-code-1"
    assert form["token_type_hint"] == "refresh_token" and form["client_secret"].count(".") == 2


def test_signing_in_again_keeps_the_newest_token(make_client, signer, apple_key, apple_server):
    c, _ = app_client(make_client)
    _apple_sign_in(c, signer, "code-1")
    c2, _ = app_client(make_client)
    _apple_sign_in(c2, signer, "code-2")  # another install, same Apple ID
    _apple_sign_in(c2, signer, "bad-code")  # a failed exchange keeps the last good token
    c2.post("/api/app/delete-account")
    assert [f["token"] for u, f in apple_server if u == apple.REVOKE_URL] == ["rt-for-code-2"]


def test_unlinking_apple_revokes_it(make_client, fake, signer, apple_key, apple_server):
    c, _ = app_client(make_client)
    q = app_sign_in(c, fake, "lichess", "bob")
    c.headers["Authorization"] = f"Bearer {c.post('/api/app/token', json={'code': q['code']}).json()['token']}"
    _apple_sign_in(c, signer, "code-3", sub="bob.apple")  # links Apple to bob's account
    assert {a["provider"] for a in me(c)["accounts"]} == {"lichess", "apple"}
    revoked = lambda: [f["token"] for u, f in apple_server if u == apple.REVOKE_URL]  # noqa: E731
    assert c.post("/api/account/unlink", json={"provider": "apple"}).json() == {"ok": True}
    assert revoked() == ["rt-for-code-3"]
    _apple_sign_in(c, signer, "code-4", sub="bob.apple")  # linked again
    assert c.post("/api/account/unlink", json={"provider": "lichess"}).json() == {"ok": True}
    assert revoked() == ["rt-for-code-3"]  # unlinking another site leaves Apple alone


def test_deleting_goes_ahead_when_apple_cant_revoke(make_client, signer, apple_key, apple_server, monkeypatch):
    c, _ = app_client(make_client)
    _apple_sign_in(c, signer, "flaky")  # its revoke call fails
    assert c.post("/api/app/delete-account").json() == {"ok": True}  # deleted all the same
    assert apple_server[-1][0] == apple.REVOKE_URL  # (after trying)
    # Without the key configured: sign-in works, nothing is exchanged or revoked.
    for k in ("APPLE_TEAM_ID", "APPLE_KEY_ID", "APPLE_PRIVATE_KEY"):
        monkeypatch.delenv(k)
    apple_server.clear()
    c2, _ = app_client(make_client)
    _apple_sign_in(c2, signer, "code-5", sub="someone.new")
    assert c2.post("/api/app/delete-account").json() == {"ok": True}
    assert apple_server == []


def test_health_says_whether_revoking_works(make_client, apple_key, monkeypatch):
    assert make_client().get("/api/health").json()["apple_revoking"] == "on"
    monkeypatch.setenv("APPLE_PRIVATE_KEY", "-----BEGIN PRIVATE KEY-----\\nnot a key\\n-----END PRIVATE KEY-----")
    assert make_client().get("/api/health").json()["apple_revoking"] == "bad key"
    monkeypatch.delenv("APPLE_KEY_ID")
    assert make_client().get("/api/health").json()["apple_revoking"] == "off"
