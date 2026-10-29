import json
import re

import chess.pgn
import pytest
from fastapi.testclient import TestClient

import dontblunder.app as app_module
from dontblunder import accounts, db, security
from dontblunder.app import STATIC, create_app
from dontblunder.auth import Profile
from dontblunder.ingest import game_url
from dontblunder.puzzles_json import DEMO_PUZZLES, load_puzzles


@pytest.fixture
def site(db_target, monkeypatch):
    monkeypatch.delenv("DONATE_URL", raising=False)
    monkeypatch.setenv("ADMINS", "lichess:boss")
    conn = db.connect(db_target)
    load_puzzles(conn, json.loads(DEMO_PUZZLES.read_text()))
    app = create_app(db_target)
    yield conn, app
    conn.close()


def signed_in(conn, app, provider, subject, name):
    user_id = accounts.sign_in(conn, provider, Profile(subject, name), None)
    c = TestClient(app)
    c.cookies.set("dbs", accounts.start_session(conn, user_id), domain="testserver.local")
    return c, user_id


def test_security_headers(site):
    conn, app = site
    c = TestClient(app)
    for path in ("/", "/play", "/api/health", "/static/app.js", "/nope"):
        h = c.get(path).headers
        assert "script-src 'self'" in h["content-security-policy"], path
        assert "frame-ancestors 'none'" in h["content-security-policy"]
        assert h["x-content-type-options"] == "nosniff" and h["x-frame-options"] == "DENY"
        assert "strict-transport-security" not in h  # plain http here
    assert "strict-transport-security" in c.get("/", headers={"x-forwarded-proto": "https"}).headers


def test_pages_have_no_inline_script(site):
    """The CSP allows only our own script files, so pages must not rely on inline code."""
    for page in STATIC.glob("*.html"):
        html = page.read_text()
        assert not re.search(r"\son[a-z]+=", html), page.name
        assert not re.search(r"<script>(?!</script>)", html), page.name
        assert "/static/site.js" in html and 'href="/feedback"' in html, page.name


def test_cross_site_posts_are_refused(site):
    conn, app = site
    c, _ = signed_in(conn, app, "lichess", "c1", "carol")
    evil = {"origin": "https://evil.example"}
    for path, body in (("/api/feedback", {"message": "hi there"}), ("/auth/logout", None),
                       ("/account/delete", None), ("/api/settings", {"leaderboard": False})):
        r = c.post(path, json=body, headers=evil, follow_redirects=False)
        assert r.status_code == 403 and "Cross-site" in r.json()["detail"], path
    assert c.post("/api/feedback", json={"message": "x" * 5}, headers={"origin": "null"}).status_code == 403
    assert c.post("/api/feedback", json={"message": "hello"},
                  headers={"sec-fetch-site": "cross-site"}).status_code == 403
    # Same-site browsers and non-browser clients are fine; reading cross-site is fine.
    assert c.post("/api/feedback", json={"message": "hello"},
                  headers={"origin": "http://testserver"}).status_code == 200
    assert c.get("/api/me", headers=evil).status_code == 200
    assert c.get("/api/me").json()["user"]["signed_in"]  # still signed in: nothing went through


def test_legacy_cookie_never_opens_a_signed_in_account(site):
    conn, app = site
    _, carol_id = signed_in(conn, app, "lichess", "c1", "carol")
    c = TestClient(app)
    c.cookies.set("dbuid", carol_id, domain="testserver.local")
    me = c.get("/api/me").json()["user"]
    assert me is None  # not carol (and no new guest just for looking)
    p = c.get("/api/puzzle/next").json()
    assert not c.get("/api/me").json()["user"]["signed_in"]  # a fresh guest instead
    assert p["id"]


def test_new_guests_are_rate_limited_per_network(site, monkeypatch):
    conn, app = site
    monkeypatch.setattr(app_module, "NEW_GUESTS_PER_HOUR", 3)
    clients = [TestClient(app) for _ in range(4)]
    codes = [c.get("/api/puzzle/next").status_code for c in clients]
    assert codes == [200, 200, 200, 429]
    assert clients[0].get("/api/puzzle/next").status_code == 200  # existing players carry on
    assert "network" in clients[3].get("/api/puzzle/next").json()["detail"]


def test_rate_limit_windows(site):
    conn, _ = site
    assert [security.allow(conn, "k", 2, 60, now=1000 + i) for i in range(3)] == [True, True, False]
    assert security.allow(conn, "k", 2, 60, now=1061)  # a new window
    assert security.allow(conn, "other", 2, 60, now=1000)
    assert "1.2.3.4" not in str(conn.execute("SELECT * FROM rate_limits").fetchall())


def test_safe_urls():
    assert security.safe_url("https://lichess.org/abc") == "https://lichess.org/abc"
    for bad in ("javascript:alert(1)", 'https://x.org/"onmouseover="alert(1)', "https://x.org/<b>",
                "data:text/html,hi", "//evil.example", "", None, "https:///nohost"):
        assert security.safe_url(bad) is None, bad
    h = chess.pgn.Headers()
    h["Site"] = 'https://lichess.org/x"><script>alert(1)</script>'
    h["Link"] = "https://www.chess.com/game/live/1"
    assert game_url(h) == "https://www.chess.com/game/live/1"


def test_suggestions(site, monkeypatch):
    conn, app = site
    c, carol_id = signed_in(conn, app, "lichess", "c1", "carol")
    boss, _ = signed_in(conn, app, "lichess", "b1", "boss")
    assert c.get("/feedback").status_code == 200
    assert c.post("/api/feedback", json={"message": "x"}).status_code == 400
    assert c.post("/api/feedback", json={"message": "x" * 2001}).status_code == 400
    r = c.post("/api/feedback", json={"message": "Add <b>dark</b> boards", "contact": "carol@example.org",
                                      "page": "//evil.example/x"})
    assert r.status_code == 200
    guest = TestClient(app)
    assert guest.post("/api/feedback", json={"message": "No account, still useful"}).status_code == 200
    assert TestClient(app).get("/api/admin/feedback").status_code == 404
    fb = boss.get("/api/admin/feedback").json()
    assert fb["new"] == 2 and [f["message"] for f in fb["rows"]] == [
        "No account, still useful", "Add <b>dark</b> boards"]
    mine = fb["rows"][1]
    assert mine["name"] == "carol" and mine["page"] is None and mine["contact"] == "carol@example.org"
    assert "player" not in fb["rows"][0]
    assert boss.get("/api/admin/overview").json()["feedback_new"] == 2
    boss.post(f"/api/admin/feedback/{mine['id']}", json={"status": "done"})
    assert boss.get("/api/admin/feedback").json()["new"] == 1
    assert boss.post(f"/api/admin/feedback/{mine['id']}", json={"status": "bogus"}).status_code == 400
    assert boss.get("/api/admin/log").json()[0]["action"] == "feedback_done"
    # Deleting your data deletes your suggestions.
    c.post("/account/delete")
    assert [f["message"] for f in boss.get("/api/admin/feedback?status=all").json()["rows"]] == [
        "No account, still useful"]


def test_suggestions_are_rate_limited(site, monkeypatch):
    conn, app = site
    monkeypatch.setattr(app_module, "FEEDBACK_PER_HOUR", 2)
    c = TestClient(app)
    codes = [c.post("/api/feedback", json={"message": f"idea {i}"}).status_code for i in range(3)]
    assert codes == [200, 200, 429]


def test_donate_link(site, monkeypatch):
    conn, app = site
    c = TestClient(app)
    off = {"donate": False, "donate_url": None, "donate_via": None}

    def donation():
        return {k: v for k, v in c.get("/api/site").json().items() if k.startswith("donate")}

    assert donation() == off
    assert c.get("/donate").status_code == 200  # the page says it isn't set up yet
    assert c.get("/donate/qr.svg").status_code == 404
    for bad in ("http://ko-fi.com/x", "javascript:alert(1)"):
        monkeypatch.setenv("DONATE_URL", bad)
        assert donation() == off
    url = "https://checkout.revolut.com/pay/8f5cb5f7-f940-4877-aa4d-b664c7b950f0"
    monkeypatch.setenv("DONATE_URL", url)
    assert donation() == {"donate": True, "donate_url": url, "donate_via": "Revolut"}
    page = c.get("/donate")
    assert page.status_code == 200 and "donate.js" in page.text
    qr = c.get("/donate/qr.svg")
    assert qr.headers["content-type"].startswith("image/svg+xml")
    assert qr.text.startswith("<svg") and "viewBox" in qr.text
    import segno  # the code encodes exactly the link: same modules drawn
    expected = segno.make(url, error="m").svg_inline(scale=1, border=4, omitsize=True)
    assert re.search(r' d="([^"]+)"', expected).group(1) in qr.text
    monkeypatch.setenv("DONATE_URL", "https://ko-fi.com/dontblunder")
    assert c.get("/api/site").json()["donate_via"] == "Ko-fi"
