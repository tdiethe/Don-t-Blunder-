import pytest
from fastapi.testclient import TestClient

from dontblunder import accounts, db, service
from dontblunder.app import create_app
from dontblunder.auth import Profile

from .test_matchmaking import add_positions

PASS, FAIL = "a2a3", "a1b1"  # the test positions' safe move and blunder


@pytest.fixture
def site(db_target):
    conn = db.connect(db_target)
    add_positions(conn, [(25.0, 3.0)] * 30)
    app = create_app(db_target)
    clients = {}
    for name in ("ann", "bo"):
        uid = accounts.sign_in(conn, "lichess", Profile(name, name), None)
        c = TestClient(app)
        c.cookies.set("dbs", accounts.start_session(conn, uid), domain="testserver.local")
        clients[name] = c
    yield conn, app, clients
    conn.close()


def play(c, uci):
    p = c.get("/api/puzzle/next").json()
    return c.post(f"/api/puzzle/{p['id']}/attempt", json={"ticket": p["ticket"], "uci": uci}).json()


def skip(c):
    p = c.get("/api/puzzle/next").json()
    c.post(f"/api/puzzle/{p['id']}/skip", json={"ticket": p["ticket"]})


def streak(c):
    return c.get("/api/profile").json()["streak"]


def test_streaks(site):
    conn, app, c = site
    ann, bo = c["ann"], c["bo"]
    results = [play(ann, m)["streak"] for m in (PASS, PASS, PASS)]
    assert [r["current"] for r in results] == [1, 2, 3] and all(r["new_best"] for r in results)
    r = play(ann, FAIL)["streak"]
    assert r == {"current": 0, "best": 3, "new_best": False, "ended": 3}
    play(ann, PASS)
    r = play(ann, PASS)["streak"]
    assert (r["current"], r["best"], r["new_best"]) == (2, 3, False)
    assert {k: streak(ann)[k] for k in ("current", "best")} == {"current": 2, "best": 3}

    # Pausing mid-puzzle ends a streak.
    skip(ann)
    assert streak(ann)["current"] == 0

    # bo reaches 3 later: ties go to whoever got there first.
    for _ in range(3):
        play(bo, PASS)
    board = ann.get("/api/leaderboard?board=streak").json()
    assert [(e["name"], e["value"], e["current"]) for e in board["entries"]] == [("ann", 3, 0), ("bo", 3, 3)]
    play(bo, PASS)
    board = ann.get("/api/leaderboard?board=streak").json()
    assert [(e["name"], e["value"]) for e in board["entries"]] == [("bo", 4), ("ann", 3)]
    assert bo.get("/api/profile").json()["ranks"]["streak"] == 1

    # Club boards too.
    club = ann.post("/api/clubs", json={"name": "Streakers"}).json()
    club_board = ann.get(f"/api/leaderboard?board=streak&club={club['id']}").json()
    assert [e["name"] for e in club_board["entries"]] == ["ann"]


def test_unrated_replays_dont_count(db_target):
    conn = db.connect(db_target)
    add_positions(conn, [(25.0, 3.0)])  # one puzzle: the second attempt is an unrated replay
    c = TestClient(create_app(db_target))
    assert play(c, PASS)["streak"]["current"] == 1
    again = play(c, FAIL)
    assert not again["rated"] and again["streak"] is None
    assert conn.execute("SELECT current_streak FROM users").fetchone()["current_streak"] == 1
    conn.close()


def test_history_is_backfilled_once_and_rebuilt_by_rerate(site, db_target):
    conn, app, c = site
    for m in (PASS, PASS, FAIL, PASS):
        play(c["ann"], m)
    assert {k: streak(c["ann"])[k] for k in ("current", "best")} == {"current": 1, "best": 2}

    def ann():
        return conn.execute("SELECT current_streak, best_streak, best_streak_at FROM users u "
                            "JOIN identities i ON i.user_id = u.id WHERE i.username = 'ann'").fetchone()

    # As if streaks had never been tracked: the next app start fills them in from the attempts.
    conn.execute("UPDATE users SET current_streak = 0, best_streak = 0, best_streak_at = NULL")
    conn.execute("DELETE FROM model_params WHERE name = ?", (service.STREAKS_MARKER,))
    conn.commit()
    TestClient(create_app(db_target)).get("/api/health")
    row = ann()
    assert (row["current_streak"], row["best_streak"]) == (1, 2) and row["best_streak_at"] > 0

    conn.execute("UPDATE users SET best_streak = 99")
    conn.commit()
    TestClient(create_app(db_target)).get("/api/health")  # only once
    assert ann()["best_streak"] == 99
    service.rerate(conn)  # rebuilt from the attempts (outcomes can change on re-checks)
    assert ann()["best_streak"] == 2
