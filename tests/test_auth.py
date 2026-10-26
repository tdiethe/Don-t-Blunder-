"""Sign-in flows against a fake OAuth server standing in for lichess/Google/Chess.com."""

import base64
import json
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from dontblunder import auth, db
from dontblunder.app import create_app

from .test_app import FEN


class FakeOAuth:
    """Token + profile endpoints. Codes are registered by the test, as if the
    user had approved the request at the provider's authorize page."""

    def __init__(self):
        self.codes = {}  # code -> (user, code_challenge, redirect_uri)
        self.revoked = []
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _json(self, status, body):
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                form = dict(urllib.parse.parse_qsl(
                    self.rfile.read(int(self.headers["Content-Length"])).decode()))
                entry = fake.codes.pop(form.get("code"), None)
                if (entry is None or auth.challenge(form.get("code_verifier", "")) != entry[1]
                        or form.get("redirect_uri") != entry[2]):
                    return self._json(400, {"error": "invalid_grant"})
                user = entry[0]
                if self.path == "/api/token":  # lichess
                    return self._json(200, {"access_token": f"tok-{user}", "token_type": "Bearer"})
                if form.get("client_secret") != "shh":
                    return self._json(401, {"error": "invalid_client"})
                claims = {"sub": f"sub-{user}", "name": user.title()}
                jwt = ".".join(base64.urlsafe_b64encode(json.dumps(x).encode()).decode().rstrip("=")
                               for x in ({"alg": "RS256"}, claims)) + ".sig"
                return self._json(200, {"access_token": "x", "id_token": jwt})

            def do_GET(self):
                if self.path == "/api/account":
                    user = self.headers["Authorization"].removeprefix("Bearer tok-")
                    return self._json(200, {"id": user, "username": user.title(),
                                            "perfs": {"rapid": {"rating": 1650}}})
                self._json(404, {})

            def do_DELETE(self):
                fake.revoked.append(self.headers["Authorization"])
                self.send_response(204)
                self.end_headers()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()


@pytest.fixture
def fake():
    f = FakeOAuth()
    yield f
    f.server.shutdown()


@pytest.fixture
def make_client(db_target, fake):
    conn = db.connect(db_target)
    pid = conn.execute(
        """INSERT INTO positions (epd, fen, blunder_uci, blunder_san, blunder_loss, best_win,
               n_legal, n_ok, source, engine_depth) VALUES (?,?,?,?,?,?,?,?,?,?) RETURNING id""",
        (FEN.rsplit(" ", 2)[0], FEN, "g2g4", "g4", 48.0, 48.0, 2, 1, "test", 12),
    ).fetchone()["id"]
    conn.executemany(
        "INSERT INTO position_moves (position_id, uci, san, cp, mate, win, loss) VALUES (?,?,?,?,?,?,?)",
        [(pid, "e2e4", "e4", -20, None, 48.0, 0.0), (pid, "g2g4", "g4", None, -1, 0.0, 48.0)],
    )
    conn.commit()
    conn.close()
    providers = auth.providers_from_env({
        "LICHESS_HOST": fake.url,
        "GOOGLE_CLIENT_ID": "gid", "GOOGLE_CLIENT_SECRET": "shh",
        "GOOGLE_AUTHORIZE_URL": f"{fake.url}/authorize", "GOOGLE_TOKEN_URL": f"{fake.url}/token",
        "CHESSCOM_CLIENT_ID": "cid", "CHESSCOM_CLIENT_SECRET": "shh",
        "CHESSCOM_AUTHORIZE_URL": f"{fake.url}/authorize", "CHESSCOM_TOKEN_URL": f"{fake.url}/token",
    })
    app = create_app(db_target, providers=providers)
    return lambda: TestClient(app)


def sign_in(client, fake, provider, user, next="/play"):
    r = client.get(f"/auth/{provider}/login", params={"next": next}, follow_redirects=False)
    assert r.status_code == 302
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(r.headers["location"]).query))
    assert q["code_challenge_method"] == "S256" and q["response_type"] == "code"
    fake.codes["the-code"] = (user, q["code_challenge"], q["redirect_uri"])
    return client.get(f"/auth/{provider}/callback",
                      params={"code": "the-code", "state": q["state"]}, follow_redirects=False)


def play_one(client):
    p = client.get("/api/puzzle/next").json()
    client.post(f"/api/puzzle/{p['id']}/attempt", json={"ticket": p["ticket"], "uci": "e2e4"})


def me(client):
    return client.get("/api/me").json()["user"]


def test_providers_listed_only_when_configured(make_client):
    keys = [p["key"] for p in make_client().get("/api/auth/providers").json()]
    assert keys == ["lichess", "google", "chesscom"]
    assert list(auth.providers_from_env({})) == ["lichess"]  # Google/Chess.com need credentials


def test_guest_progress_carries_over_to_lichess_account(make_client, fake):
    c = make_client()
    assert me(c) is None  # visiting doesn't create anyone
    play_one(c)
    assert me(c)["attempts"] == 1 and not me(c)["signed_in"]

    r = sign_in(c, fake, "lichess", "magnus")
    assert r.status_code == 303 and r.headers["location"] == "/play"
    u = me(c)
    assert u["signed_in"] and u["name"] == "Magnus" and u["attempts"] == 1
    assert u["accounts"] == [{"provider": "lichess", "username": "Magnus"}]
    assert fake.revoked == ["Bearer tok-magnus"]  # we don't keep lichess tokens

    # Another browser signing in to the same lichess account gets the same player.
    other = make_client()
    sign_in(other, fake, "lichess", "magnus")
    assert me(other)["attempts"] == 1


def test_logout_ends_the_session(make_client, fake):
    c = make_client()
    sign_in(c, fake, "lichess", "hikaru")
    play_one(c)
    r = c.post("/auth/logout", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/"
    assert me(c) is None
    sign_in(c, fake, "lichess", "hikaru")
    assert me(c)["attempts"] == 1  # back to the same account


@pytest.mark.parametrize("provider", ["google", "chesscom"])
def test_openid_providers(make_client, fake, provider):
    c = make_client()
    r = sign_in(c, fake, provider, "judit")
    assert r.status_code == 303
    u = me(c)
    assert u["signed_in"] and u["name"] == "Judit" and u["accounts"][0]["provider"] == provider


def test_linking_a_second_provider_keeps_one_player(make_client, fake):
    c = make_client()
    sign_in(c, fake, "lichess", "anna")
    play_one(c)
    sign_in(c, fake, "google", "anna")
    u = me(c)
    assert [a["provider"] for a in u["accounts"]] == ["lichess", "google"] and u["attempts"] == 1


def test_rejects_bad_state_and_cancelled_logins(make_client, fake):
    c = make_client()
    r = c.get("/auth/lichess/login", follow_redirects=False)
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(r.headers["location"]).query))
    fake.codes["c"] = ("eve", q["code_challenge"], q["redirect_uri"])
    r = c.get("/auth/lichess/callback", params={"code": "c", "state": "forged"}, follow_redirects=False)
    assert r.headers["location"] == "/?login_error=expired" and me(c) is None
    # The forged attempt also ended that sign-in: replaying the real state fails.
    r = c.get("/auth/lichess/callback", params={"code": "c", "state": q["state"]},
              follow_redirects=False)
    assert r.headers["location"] == "/?login_error=expired" and me(c) is None
    # The user declining at lichess.
    r = c.get("/auth/lichess/login", follow_redirects=False)
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(r.headers["location"]).query))
    r = c.get("/auth/lichess/callback", params={"error": "access_denied", "state": q["state"]},
              follow_redirects=False)
    assert r.headers["location"] == "/?login_error=cancelled"
    # A callback with no sign-in in progress (no cookie) is refused too.
    fresh = make_client()
    r = fresh.get("/auth/lichess/callback", params={"code": "c", "state": q["state"]},
                  follow_redirects=False)
    assert r.headers["location"] == "/?login_error=expired" and me(fresh) is None


def test_token_exchange_failure_is_reported(make_client, fake):
    c = make_client()
    r = c.get("/auth/lichess/login", follow_redirects=False)
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(r.headers["location"]).query))
    fake.codes["c"] = ("eve", "wrong-challenge", q["redirect_uri"])  # PKCE won't verify
    r = c.get("/auth/lichess/callback", params={"code": "c", "state": q["state"]},
              follow_redirects=False)
    assert r.headers["location"] == "/?login_error=failed" and me(c) is None


def test_no_open_redirect_after_sign_in(make_client, fake):
    c = make_client()
    for evil in ("https://evil.example", "//evil.example", "/\\evil.example"):
        r = sign_in(c, fake, "lichess", "zed", next=evil)
        assert r.headers["location"] == "/play"


def test_legacy_cookie_is_migrated_to_a_session(make_client, db_target):
    # A player from before sign-in existed: only an id cookie, no session row.
    conn = db.connect(db_target)
    conn.execute("INSERT INTO users (id, attempts) VALUES ('old-player', 7)")
    conn.commit()
    conn.close()
    c = make_client()
    c.cookies.set("dbuid", "old-player", domain="testserver.local")
    assert me(c)["attempts"] == 7  # recognised...
    assert c.cookies.get("dbs") and not c.cookies.get("dbuid")  # ...and moved to a session
    assert me(c)["attempts"] == 7


def test_unknown_provider_404(make_client):
    assert make_client().get("/auth/myspace/login", follow_redirects=False).status_code == 404
