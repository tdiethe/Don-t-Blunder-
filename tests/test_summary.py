import datetime as dt
import json

import pytest
from fastapi.testclient import TestClient

from dontblunder import accounts, db, mail, summary
from dontblunder.app import create_app
from dontblunder.auth import Profile

ENV = {"RESEND_API_KEY": "re_test", "NOTIFY_EMAIL": "me@example.org"}


class Outbox:
    """Stands in for Resend: records what would have been sent."""

    def __init__(self, ok=True):
        self.sent, self.ok = [], ok

    def __call__(self, req, timeout=None):
        self.sent.append(json.loads(req.data))
        status = 200 if self.ok else 500
        return type("R", (), {"status": status, "__enter__": lambda s: s, "__exit__": lambda s, *a: None})()


@pytest.fixture
def site(db_target):
    conn = db.connect(db_target)
    app = create_app(db_target)
    TestClient(app).get("/api/health")
    yield conn, app
    conn.close()


def test_overview_counts_new_players(site):
    conn, _ = site
    for name in ("ann", "bo"):
        accounts.sign_in(conn, "lichess", Profile(name, name), None)
    accounts.new_user(conn)  # a guest
    conn.execute("UPDATE users SET created_at = '2020-01-01 00:00:00' WHERE id IN "
                 "(SELECT user_id FROM identities WHERE username = 'bo')")
    conn.execute("UPDATE identities SET created_at = '2020-01-01 00:00:00' WHERE username = 'bo'")
    conn.commit()
    from dontblunder import admin
    u = admin.overview(conn)["players"]
    assert (u["new_day"], u["signed_up_day"], u["new_week"]) == (2, 1, 2)  # ann + the guest; bo is old


def test_summary_content(site):
    conn, _ = site
    accounts.sign_in(conn, "lichess", Profile("ann", "ann"), None)
    conn.execute("INSERT INTO feedback (message, page, created_at) VALUES (?, ?, 1)",
                 ("Puzzle #4342: hard to tell en passant is available\nmore detail", "/puzzle/4342"))
    conn.commit()
    subject, text, html = summary.build(conn, "https://dontblunder.example", dt.datetime(2026, 10, 31, 7, 17))
    assert subject == "Don't Blunder?? daily: 1 new player, 0 puzzles played"
    assert "New today: 1 (1 signed up)" in text and "NEW SIGN-UPS: ann" in text
    assert "hard to tell en passant" in text and "more detail" not in text
    assert "https://dontblunder.example/admin" in html and "<script" not in html
    assert "Sat 31 October 2026" in text


def test_sends_once_a_day(site):
    conn, _ = site
    assert summary.send_daily(conn, "https://x", env={})["sent"] is False  # not set up
    box = Outbox()
    day = dt.datetime(2026, 10, 31, 7, 17, tzinfo=dt.timezone.utc)
    r = summary.send_daily(conn, "https://x", env=ENV, now=day, opener=box)
    assert r["sent"] and r["to"] == "me@example.org" and len(box.sent) == 1
    assert box.sent[0]["to"] == ["me@example.org"] and "html" in box.sent[0]
    again = summary.send_daily(conn, "https://x", env=ENV, now=day, opener=box)
    assert not again["sent"] and again["error"] == "Already sent today." and len(box.sent) == 1
    assert summary.send_daily(conn, "https://x", env=ENV, now=day, opener=box, force=True)["sent"]
    assert summary.send_daily(conn, "https://x", env=ENV, now=day + dt.timedelta(days=1), opener=box)["sent"]
    assert summary.last_sent(conn) == "2026-11-01"
    # SUMMARY_EMAIL takes precedence.
    assert summary.recipient({**ENV, "SUMMARY_EMAIL": "daily@example.org"}) == "daily@example.org"


def test_a_failed_send_is_retried(site):
    conn, _ = site
    day = dt.datetime(2026, 10, 31, 7, 17, tzinfo=dt.timezone.utc)
    assert not summary.send_daily(conn, "https://x", env=ENV, now=day, opener=Outbox(ok=False))["sent"]
    assert summary.send_daily(conn, "https://x", env=ENV, now=day, opener=Outbox())["sent"]


def test_cron_endpoint(site, monkeypatch):
    conn, app = site
    sent = []
    monkeypatch.setattr(mail, "send", lambda to, subject, text, html=None, **kw: sent.append(subject) or True)
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    c = TestClient(app)
    assert c.get("/api/cron/daily-summary").status_code == 404  # no CRON_SECRET: switched off
    monkeypatch.setenv("CRON_SECRET", "s3cret")
    assert c.get("/api/cron/daily-summary").status_code == 401
    assert c.get("/api/cron/daily-summary", headers={"Authorization": "Bearer nope"}).status_code == 401
    r = c.get("/api/cron/daily-summary", headers={"Authorization": "Bearer s3cret"}).json()
    assert r["sent"] and len(sent) == 1
    r = c.get("/api/cron/daily-summary", headers={"Authorization": "Bearer s3cret"}).json()
    assert not r["sent"] and len(sent) == 1  # once a day


def test_admin_can_send_one_now(site, monkeypatch):
    conn, app = site
    monkeypatch.setenv("ADMINS", "lichess:boss")
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(mail, "send", lambda *a, **kw: True)
    boss_id = accounts.sign_in(conn, "lichess", Profile("boss", "boss"), None)
    boss = TestClient(app)
    boss.cookies.set("dbs", accounts.start_session(conn, boss_id), domain="testserver.local")
    assert TestClient(app).post("/api/admin/summary").status_code in (403, 404)
    assert boss.get("/api/admin/overview").json()["summary"]["configured"]
    assert boss.post("/api/admin/summary").json()["sent"]
