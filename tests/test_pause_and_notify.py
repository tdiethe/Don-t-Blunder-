import json
import logging
import urllib.error

import pytest
from fastapi.testclient import TestClient

from dontblunder import accounts, admin, db, feedback, mail
from dontblunder.app import create_app
from dontblunder.auth import Profile
from dontblunder.puzzles_json import DEMO_PUZZLES, load_puzzles


@pytest.fixture
def site(db_target, monkeypatch):
    monkeypatch.setenv("ADMINS", "lichess:boss")
    for k in ("RESEND_API_KEY", "NOTIFY_EMAIL", "NOTIFY_FROM"):
        monkeypatch.delenv(k, raising=False)
    conn = db.connect(db_target)
    load_puzzles(conn, json.loads(DEMO_PUZZLES.read_text()))
    app = create_app(db_target)

    def client(provider=None, name=None):
        c = TestClient(app)
        if provider:
            uid = accounts.sign_in(conn, provider, Profile(name + "-id", name), None)
            c.cookies.set("dbs", accounts.start_session(conn, uid), domain="testserver.local")
        return c

    yield conn, client
    conn.close()


def test_pausing_sets_a_puzzle_aside_unrated(site):
    conn, client = site
    boss, carol = client("lichess", "boss"), client("lichess", "carol")
    p = carol.get("/api/puzzle/next").json()
    assert carol.post(f"/api/puzzle/{p['id']}/skip", json={"ticket": "nope"}).status_code == 409
    assert carol.post(f"/api/puzzle/{p['id']}/skip", json={"ticket": p["ticket"]}).json() == {"ok": True}
    # The ticket is spent: no answering after peeking and pausing.
    r = carol.post(f"/api/puzzle/{p['id']}/attempt", json={"ticket": p["ticket"], "uci": p["legal"][0]})
    assert r.status_code == 409
    me = carol.get("/api/me").json()["user"]
    assert me["attempts"] == 0 and me["rating"]["elo"] == 1500  # unrated
    # It doesn't come back while there are unseen puzzles...
    seen = {carol.get("/api/puzzle/next").json()["id"] for _ in range(5)}
    assert p["id"] not in seen
    # ...and admins see it as a skip, not a timeout or a play.
    d = boss.get(f"/api/admin/puzzles/{p['id']}").json()
    assert d["skips"] == 1 and d["timeouts"] == 0 and d["attempts"] == 0
    pid = carol.get("/api/profile").json()["player"]
    assert boss.get(f"/api/admin/users/{pid}").json()["signals"]["skips"] == 1
    assert boss.get("/api/admin/overview").json()["activity"]["attempts_day"] == 0
    assert carol.get("/api/profile").json()["recent"][0]["outcome"] == "skip"


def test_a_skipped_puzzle_replays_unrated(site):
    conn, client = site
    conn.execute("DELETE FROM positions WHERE id <> (SELECT MIN(id) FROM positions)")
    conn.commit()
    c = client()
    p = c.get("/api/puzzle/next").json()
    c.post(f"/api/puzzle/{p['id']}/skip", json={"ticket": p["ticket"]})
    again = c.get("/api/puzzle/next").json()  # nothing else left: it comes back...
    r = c.post(f"/api/puzzle/{again['id']}/attempt",
               json={"ticket": again["ticket"], "uci": again["legal"][0]}).json()
    assert again["id"] == p["id"] and not r["rated"]  # ...but unrated: you've seen it


def test_admins_setting_is_checked(site, caplog, monkeypatch):
    monkeypatch.setattr(admin, "_warned", set())  # warnings are once per instance
    valid, ignored = admin.parse_admins(" lichess:Boss, tdiethe ,google:me, chesscom:x,")
    assert valid == {("lichess", "boss"), ("chesscom", "x")} and ignored == ["tdiethe", "google:me"]
    with caplog.at_level(logging.WARNING, logger="dontblunder"):
        admin.admins_from_env({"ADMINS": "justaname"})
    assert "lichess:<username>" in caplog.text and "justaname" in caplog.text
    conn, client = site
    h = client().get("/api/health").json()
    assert h["admins"] == 1 and h["admins_ignored"] == 0 and h["suggestion_emails"] is False
    assert "boss" not in json.dumps(h)  # the health page is public: counts only


class FakeResend:
    def __init__(self, fail=False):
        self.requests, self.fail = [], fail

    def __call__(self, req, timeout):
        if self.fail:
            raise urllib.error.URLError("down")
        self.requests.append(req)
        resp = type("R", (), {"status": 200, "__enter__": lambda s: s, "__exit__": lambda s, *a: False})
        return resp()


def test_suggestion_email(site, monkeypatch):
    env = {"RESEND_API_KEY": "re_test", "NOTIFY_EMAIL": "me@example.org"}
    fake = FakeResend()
    row = {"message": "Storm needs a 5-minute mode\nand more", "contact": "c@example.org", "page": "/storm"}
    assert not feedback.notify(row, "carol", "https://x/admin#feedback", env={}, opener=fake)
    assert feedback.notify(row, "carol", "https://x/admin#feedback", env=env, opener=fake)
    (req,) = fake.requests
    body = json.loads(req.data)
    assert req.full_url == "https://api.resend.com/emails"
    assert req.get_header("Authorization") == "Bearer re_test"
    assert body["to"] == ["me@example.org"] and body["from"] == feedback.DEFAULT_FROM
    assert body["subject"] == "Suggestion: Storm needs a 5-minute mode"
    assert "From: carol" in body["text"] and "Reply to: c@example.org" in body["text"]
    assert "https://x/admin#feedback" in body["text"]
    assert not feedback.notify(row, "carol", "u", env=env, opener=FakeResend(fail=True))  # never raises


def test_suggestions_are_saved_even_if_email_fails(site, monkeypatch):
    conn, client = site
    monkeypatch.setenv("RESEND_API_KEY", "re_test")
    monkeypatch.setenv("NOTIFY_EMAIL", "me@example.org")
    sent = []
    monkeypatch.setattr(mail.urllib.request, "urlopen", lambda req, timeout: sent.append(req) or
                        (_ for _ in ()).throw(urllib.error.URLError("down")))
    c = client("lichess", "carol")
    assert c.post("/api/feedback", json={"message": "Great site"}).status_code == 200
    assert len(sent) == 1 and "From: carol" in json.loads(sent[0].data)["text"]
    assert conn.execute("SELECT COUNT(*) AS n FROM feedback").fetchone()["n"] == 1
    assert client().get("/api/health").json()["suggestion_emails"] is True
