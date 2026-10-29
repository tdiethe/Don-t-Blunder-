import json
import time

import pytest
from fastapi.testclient import TestClient

from dontblunder import accounts, db, profiles, trueskill
from dontblunder.app import create_app
from dontblunder.auth import Profile
from dontblunder.puzzles_json import DEMO_PUZZLES, load_puzzles


@pytest.fixture
def site(db_target):
    """Players: alice (Lichess), gina (Google only), a guest, and quiet (opted out)."""
    conn = db.connect(db_target)
    load_puzzles(conn, json.loads(DEMO_PUZZLES.read_text()))
    app = create_app(db_target)
    people = {}

    def player(provider, subject, username, mu, attempts):
        user_id = accounts.sign_in(conn, provider, Profile(subject, username), None) \
            if provider else accounts.new_user(conn)["id"]
        conn.execute("UPDATE users SET mu = ?, sigma = 3, attempts = ? WHERE id = ?",
                     (mu, attempts, user_id))
        conn.commit()
        client = TestClient(app)
        client.cookies.set("dbs", accounts.start_session(conn, user_id), domain="testserver.local")
        return user_id, client

    people["alice"] = player("lichess", "a1", "alice", 30.0, 25)
    people["gina"] = player("google", "g1", "Gina Smith", 28.0, 12)
    people["guest"] = player(None, None, None, 40.0, 50)  # strongest, but not signed in
    people["newbie"] = player("lichess", "n1", "newbie", 35.0, 3)  # too few attempts
    people["quiet"] = player("chesscom", "q1", "quiet", 32.0, 30)
    conn.execute("UPDATE users SET leaderboard = 0 WHERE id = ?", (people["quiet"][0],))
    now = time.time()
    for who, solved, ago in (("alice", 12, 3600), ("alice", 20, 10 * 86400), ("gina", 15, 60),
                             ("guest", 40, 60)):
        conn.execute(
            """INSERT INTO storm_runs (id, user_id, started_at, duration, ended_at, solved)
               VALUES (?,?,?,?,?,?)""",
            (f"{who}{solved}", people[who][0], now - ago, 180, now - ago + 180, solved))
    conn.commit()
    yield conn, people
    conn.close()


def names(board):
    return [(e["name"], e["value"]) for e in board["entries"]]


def score(mu, sigma=3.0):
    """The leaderboard score: the conservative rating mu - 3 sigma, in rating points."""
    return round(trueskill.to_elo(mu - 3 * sigma))


ALICE, GINA = score(30.0), score(28.0)


def test_rating_board_has_only_signed_in_opted_in_players(site):
    conn, people = site
    alice = people["alice"][1]
    board = alice.get("/api/leaderboard?board=rating").json()
    assert names(board) == [("alice", ALICE), ("Gina S.", GINA)]  # Google: first name + initial
    top = board["entries"][0]
    assert (top["elo"], top["sd"]) == (1740, round(3 * trueskill.ELO_PER_MU)) and board["k"] == 3
    assert board["entries"][0]["you"] and not board["entries"][1]["you"]
    assert board["min_attempts"] == profiles.MIN_RATED


def test_storm_board_periods(site):
    conn, people = site
    c = people["gina"][1]
    assert names(c.get("/api/leaderboard?board=storm").json()) == [("alice", 20), ("Gina S.", 15)]
    assert names(c.get("/api/leaderboard?board=storm&period=week").json()) == [
        ("Gina S.", 15), ("alice", 12)]
    assert names(c.get("/api/leaderboard?board=storm&period=day").json()) == [
        ("Gina S.", 15), ("alice", 12)]


def test_your_rank_beyond_the_top(site):
    conn, people = site
    gina_id = people["gina"][0]
    board = profiles.rating_board(conn, accounts.get_user(conn, gina_id), top=1)
    assert names(board) == [("alice", ALICE)] and board["you"]["rank"] == 2


def test_public_profiles_hide_private_things(site):
    conn, people = site
    alice_id, alice = people["alice"]
    mine = alice.get("/api/profile").json()
    assert mine["name"] == "alice" and mine["ranks"] == {"rating": 1, "storm": 1, "streak": None}
    assert mine["storm"]["all_time"] == 20 and "recent" in mine and "clocks" in mine
    public = TestClient(alice.app).get(f"/api/players/{mine['player']}")
    assert public.status_code == 200
    p = public.json()
    assert p["name"] == "alice" and p["rating"]["elo"] == 1740 and p["storm"]["all_time"] == 20
    for private in ("recent", "clocks", "display_name", "leaderboard", "your_puzzles"):
        assert private not in p
    assert alice_id not in public.text  # the private id signs people in: never show it
    # Leaderboards link by public id only.
    board = alice.get("/api/leaderboard").text
    assert alice_id not in board and mine["player"] in board

    # Guests and opted-out players have no public page.
    quiet_pid = profiles.ensure_public_id(conn, people["quiet"][0])
    assert alice.get(f"/api/players/{quiet_pid}").status_code == 404
    guest_pid = profiles.ensure_public_id(conn, people["guest"][0])
    assert alice.get(f"/api/players/{guest_pid}").status_code == 404
    assert alice.get("/api/players/nope").status_code == 404


def test_settings(site):
    conn, people = site
    alice = people["alice"][1]
    assert people["guest"][1].post("/api/settings", json={"leaderboard": False}).status_code == 403
    assert alice.post("/api/settings", json={"display_name": "<script>"}).status_code == 400
    assert alice.post("/api/settings", json={"display_name": "x"}).status_code == 400
    r = alice.post("/api/settings", json={"display_name": "  Alice   the  Great "})
    assert r.status_code == 200 and r.json()["name"] == "Alice the Great"
    assert alice.get("/api/me").json()["user"]["name"] == "Alice the Great"
    assert names(alice.get("/api/leaderboard").json())[0] == ("Alice the Great", ALICE)
    assert alice.post("/api/settings", json={"display_name": ""}).json()["name"] == "alice"

    alice.post("/api/settings", json={"leaderboard": False})
    assert names(alice.get("/api/leaderboard").json()) == [("Gina S.", GINA)]
    assert "ranks" not in alice.get("/api/profile").json()
    assert alice.post("/api/settings", json={"leaderboard": True}).json()["leaderboard"]


def test_guest_profile_and_pages(site):
    conn, people = site
    guest = people["guest"][1]
    p = guest.get("/api/profile").json()
    assert not p["signed_in"] and p["player"] is None and "ranks" not in p
    for page in ("/leaderboard", "/profile", "/settings", "/player/abc"):
        assert guest.get(page).status_code == 200


def test_rating_history(site, db_target):
    conn, people = site
    alice = people["alice"][1]
    for _ in range(3):
        p = alice.get("/api/puzzle/next").json()
        alice.post(f"/api/puzzle/{p['id']}/attempt",
                   json={"ticket": p["ticket"], "uci": p["legal"][0], "time_used": 2})
    prof = alice.get("/api/profile").json()
    h = prof["history"]
    assert [p["n"] for p in h] == [0, 1, 2, 3] and h[0]["elo"] == 1740  # starts where she was
    assert h[0]["sd"] == round(3 * 200 / (25 / 6))  # sigma 3, in rating points
    elos = [p["elo"] for p in h]
    assert prof["peak"] == max(elos) and prof["lowest"] == min(elos)
    assert h[-1]["elo"] == prof["rating"]["elo"]
    assert len(prof["recent"]) == 3 and sum(c["n"] for c in prof["clocks"]) == 3


def test_delete_my_data_removes_you_from_leaderboards(site):
    conn, people = site
    alice = people["alice"][1]
    alice.post("/account/delete")
    gina = people["gina"][1]
    assert names(gina.get("/api/leaderboard").json()) == [("Gina S.", GINA)]
    assert names(gina.get("/api/leaderboard?board=storm").json()) == [("Gina S.", 15)]


def test_history_window_and_shrinking_uncertainty(db_target):
    conn = db.connect(db_target)
    user = accounts.new_user(conn)
    load_puzzles(conn, json.loads(DEMO_PUZZLES.read_text()))
    pid = conn.execute("SELECT id FROM positions LIMIT 1").fetchone()["id"]
    mu, sigma = 25.0, 25 / 3
    for i in range(12):  # alternate wins and losses while sigma shrinks
        after = (mu + (1.5 if i % 2 == 0 else -1.0), sigma * 0.9)
        conn.execute(
            """INSERT INTO attempts (user_id, position_id, uci, loss, outcome, rated,
                   user_mu_before, user_sigma_before, user_mu_after, user_sigma_after)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (user["id"], pid, "e2e4", 0, "pass", 1, mu, sigma, *after))
        mu, sigma = after
    conn.commit()
    points, ext = profiles.rating_history(conn, user["id"], limit=5)
    assert [p["n"] for p in points] == [7, 8, 9, 10, 11, 12]  # the last 5, plus the one before
    sds = [p["sd"] for p in points]
    assert sds == sorted(sds, reverse=True)
    assert ext["lowest"] == 1500 and ext["peak"] > points[-1]["elo"] - 1  # all-time, not just the window
    assert profiles.rating_history(conn, accounts.new_user(conn)["id"]) == (
        [], {"peak": None, "lowest": None})
    conn.close()


def test_rating_board_ranks_by_the_conservative_rating(site):
    """A lucky newcomer (high mu, high sigma) ranks below a proven player."""
    conn, people = site
    lucky = accounts.sign_in(conn, "lichess", Profile("l1", "lucky"), None)
    conn.execute("UPDATE users SET mu = 34, sigma = 6, attempts = 10 WHERE id = ?", (lucky,))
    conn.commit()
    board = people["alice"][1].get("/api/leaderboard").json()
    assert names(board) == [("alice", ALICE), ("Gina S.", GINA), ("lucky", score(34, 6))]
    assert board["entries"][2]["elo"] > board["entries"][0]["elo"]  # higher rating, ranked lower
    prof = people["alice"][1].get("/api/profile").json()
    assert prof["rating"]["score"] == ALICE and prof["rating"]["k"] == 3
