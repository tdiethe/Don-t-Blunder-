import datetime as dt
import time

import pytest
from fastapi.testclient import TestClient

from dontblunder import accounts, badges, db, trueskill
from dontblunder.app import create_app
from dontblunder.auth import Profile

from .test_matchmaking import add_positions

PASS, FAIL = "a2a3", "a1b1"
LAST_MONTH = "2026-09-15 12:00:00"  # a finished month (UTC)


@pytest.fixture
def site(db_target):
    conn = db.connect(db_target)
    add_positions(conn, [(25.0, 3.0)] * 80)
    app = create_app(db_target)

    def player(name, signed_in=True):
        uid = accounts.sign_in(conn, "lichess", Profile(name, name), None) if signed_in \
            else accounts.new_user(conn)["id"]
        c = TestClient(app)
        c.cookies.set("dbs", accounts.start_session(conn, uid), domain="testserver.local")
        return uid, c

    yield conn, player
    conn.close()


def play(c, uci):
    p = c.get("/api/puzzle/next").json()
    return c.post(f"/api/puzzle/{p['id']}/attempt", json={"ticket": p["ticket"], "uci": uci}).json()


def ids(c, path="/api/profile"):
    return [b["id"] for b in c.get(path).json()["badges"]["earned"]]


def test_milestones_and_announcements(site):
    conn, player = site
    uid, c = player("ann")
    assert ids(c) == ["beta"]  # signed in during the beta
    nxt = {b["family"]: (b["have"], b["need"]) for b in c.get("/api/profile").json()["badges"]["next"]}
    assert nxt["solved"] == (0, 10) and nxt["streak"] == (0, 5)

    announced = {}
    for i in range(1, 11):
        for b in play(c, PASS)["new_badges"]:
            announced[b["id"]] = i
    assert {k: v for k, v in announced.items() if not k.startswith("score-")} == \
        {"streak-5": 5, "solved-10": 10, "streak-10": 10}
    # TrueSkill badges only from the 10th rated puzzle, like the leaderboard.
    assert {v for k, v in announced.items() if k.startswith("score-")} <= {10}
    assert {"solved-10", "streak-10"} <= set(ids(c)) and "streak-5" not in ids(c)  # highest tier shown

    # TrueSkill score, Storm best.
    conn.execute("UPDATE users SET mu = ?, sigma = 2 WHERE id = ?", (trueskill.from_elo(1500) + 6, uid))
    conn.execute("INSERT INTO storm_runs (id, user_id, started_at, duration, ended_at, solved) "
                 "VALUES ('r', ?, ?, 180, ?, 23)", (uid, time.time() - 200, time.time()))
    conn.commit()
    earned = ids(c)
    assert "storm-20" in earned and any(i.startswith("score-") for i in earned)


def test_clubs(site):
    conn, player = site
    owner_id, owner = player("owner")
    club = owner.post("/api/clubs", json={"name": "Badge Club"}).json()
    members = [player(f"m{i}")[1] for i in range(3)]
    for m in members:
        m.post("/api/clubs/join", json={"code": club["code"]})
    earned = ids(owner)
    assert "mates-1" in earned and "founder" not in earned  # 4 members, owner included
    for i in (3, 4):
        members.append(player(f"m{i}")[1])
        members[-1].post("/api/clubs/join", json={"code": club["code"]})
    earned = ids(owner)
    assert "mates-5" in earned and "founder" in earned  # 6 members
    assert "mates-5" in ids(members[0])


def test_monthly(site):
    conn, player = site
    ann_id, ann = player("ann")
    bo_id, bo = player("bo")
    for _ in range(badges.MONTHLY_PUZZLES):
        play(ann, PASS)
    for _ in range(5):
        play(bo, PASS)
    conn.execute("UPDATE attempts SET created_at = ?", (LAST_MONTH,))
    conn.commit()
    assert {"month-2026-09", "top-2026-09"} <= set(ids(ann))
    top = next(b for b in ann.get("/api/profile").json()["badges"]["earned"] if b["id"] == "top-2026-09")
    assert top["name"] == "#1 in September 2026"
    assert "top-2026-09" in ids(bo) and "month-2026-09" not in ids(bo)  # 2nd of 2; too few to be "active"
    # Players who opt out of leaderboards aren't ranked.
    conn.execute("UPDATE users SET leaderboard = 0 WHERE id = ?", (bo_id,))
    conn.commit()
    assert "top-2026-09" not in ids(bo)


def test_public_view_and_guests(site):
    conn, player = site
    uid, c = player("ann")
    conn.execute("UPDATE users SET supporter_since = 1, supporter_badge = 0 WHERE id = ?", (uid,))
    conn.commit()
    assert "supporter" in ids(c)  # you see your own
    pid = c.get("/api/profile").json()["player"]
    public = c.get(f"/api/players/{pid}").json()["badges"]
    assert "supporter" not in [b["id"] for b in public["earned"]] and public["next"] == []
    _, guest = player("guest", signed_in=False)
    play(guest, PASS)
    assert "beta" not in ids(guest)
