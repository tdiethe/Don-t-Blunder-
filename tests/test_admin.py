import json
import time

import pytest
from fastapi.testclient import TestClient

from dontblunder import accounts, admin, db, imports
from dontblunder.app import create_app
from dontblunder.auth import Profile
from dontblunder.puzzles_json import DEMO_PUZZLES, load_puzzles


@pytest.fixture
def site(db_target, monkeypatch):
    """Demo puzzles, an admin (lichess:Boss), a signed-in player (carol) and a guest."""
    monkeypatch.setenv("ADMINS", "lichess:boss, google:ignored, chesscom:")
    monkeypatch.delenv("GITHUB_DISPATCH_TOKEN", raising=False)
    conn = db.connect(db_target)
    load_puzzles(conn, json.loads(DEMO_PUZZLES.read_text()))
    app = create_app(db_target)

    def client_for(user_id):
        c = TestClient(app)
        c.cookies.set("dbs", accounts.start_session(conn, user_id), domain="testserver.local")
        return c

    boss = accounts.sign_in(conn, "lichess", Profile("b1", "Boss"), None)
    carol = accounts.sign_in(conn, "lichess", Profile("c1", "carol"), None)
    guest = accounts.new_user(conn)["id"]
    yield {"conn": conn, "boss": client_for(boss), "carol": client_for(carol),
           "guest": client_for(guest), "carol_id": carol, "boss_id": boss}
    conn.close()


def play(client, n=1, conn=None):
    """Play n puzzles: the best move if ``conn`` is given, else the first legal one."""
    for _ in range(n):
        p = client.get("/api/puzzle/next").json()
        uci = conn.execute("SELECT uci FROM position_moves WHERE position_id = ? ORDER BY loss LIMIT 1",
                           (p["id"],)).fetchone()["uci"] if conn else p["legal"][0]
        client.post(f"/api/puzzle/{p['id']}/attempt",
                    json={"ticket": p["ticket"], "uci": uci, "time_used": 1})


def carol_pid(site):
    return site["carol"].get("/api/profile").json()["player"]


def test_admins_come_only_from_the_environment(site, monkeypatch):
    assert admin.admins_from_env({"ADMINS": "lichess:Boss, google:x, chesscom:y ,bad"}) == {
        ("lichess", "boss"), ("chesscom", "y")}
    for who in ("carol", "guest"):
        c = site[who]
        assert c.get("/admin").status_code == 404
        assert c.get("/api/admin/overview").status_code == 404
        assert c.post("/api/admin/imports/start-worker").status_code == 404
        assert not c.get("/api/me").json()["user"] or not c.get("/api/me").json()["user"].get("admin")
    assert TestClient(site["boss"].app).get("/api/admin/overview").status_code == 404  # signed out
    boss = site["boss"]
    assert boss.get("/admin").status_code == 200
    assert boss.get("/api/me").json()["user"]["admin"]
    monkeypatch.delenv("ADMINS")
    assert boss.get("/api/admin/overview").status_code == 404


def test_overview_and_puzzles(site):
    boss, carol = site["boss"], site["carol"]
    play(carol, 3)
    o = boss.get("/api/admin/overview").json()
    assert o["puzzles"]["total"] == 50 and o["puzzles"]["active"] == 50
    assert o["puzzles"]["by_source"] == [{"source": "demo", "n": 50, "active": 50}]
    assert o["players"]["signed_in"] == 2 and o["activity"]["attempts_day"] == 3
    assert o["puzzles"]["unplayed"] == 47
    assert o["storage"]["bytes"] > 0 and o["storage"]["per_puzzle"] > 0

    listing = boss.get("/api/admin/puzzles?sort=played").json()
    assert listing["total"] == 50 and len(listing["rows"]) == 50 and listing["sources"] == ["demo"]
    top = listing["rows"][0]
    assert top["attempts"] == 1 and top["pass_rate"] is not None and "elo" in top
    assert boss.get("/api/admin/puzzles?status=unplayed").json()["total"] == 47
    assert boss.get(f"/api/admin/puzzles?q={top['id']}").json()["rows"][0]["id"] == top["id"]

    d = boss.get(f"/api/admin/puzzles/{top['id']}").json()
    assert d["fen"] and d["moves"] and [p["n"] for p in d["history"]] == [0, 1]
    assert d["history"][1]["sd"] < d["history"][0]["sd"]  # the puzzle's rating got surer
    assert sum(m["played"] for m in d["moves"]) == 1 and len(d["recent"]) == 1
    assert "user_id" not in d["recent"][0] and d["recent"][0]["player"]
    assert d["recent"][0]["name"] == "carol"
    assert boss.get("/api/admin/puzzles/999999").status_code == 404


def test_disabling_a_puzzle_takes_it_out_of_play(site):
    boss, conn = site["boss"], site["conn"]
    keep = conn.execute("SELECT id FROM positions ORDER BY id LIMIT 1").fetchone()["id"]
    conn.execute("UPDATE positions SET disabled = 1 WHERE id <> ?", (keep,))
    conn.commit()
    r = boss.post(f"/api/admin/puzzles/{keep}", json={"disabled": True, "reason": "wrong eval"}).json()
    assert r["disabled"] == 1 and r["log"][0]["action"] == "disable_puzzle"
    assert r["log"][0]["detail"] == "wrong eval" and r["log"][0]["admin"] == "Boss"
    assert site["carol"].get("/api/puzzle/next").status_code == 404  # nothing left in play
    assert site["carol"].post("/api/storm/start").status_code == 404
    boss.post(f"/api/admin/puzzles/{keep}", json={"disabled": False})
    assert site["carol"].get("/api/puzzle/next").json()["id"] == keep


def test_blocking_a_player(site):
    boss, carol = site["boss"], site["carol"]
    play(carol, 12, site["conn"])
    pid = carol_pid(site)
    assert any(e["player"] == pid for e in carol.get("/api/leaderboard").json()["entries"])
    found = boss.get("/api/admin/users?q=CAR").json()
    assert [r["name"] for r in found["rows"]] == ["carol"] and found["rows"][0]["player"] == pid
    u = boss.get(f"/api/admin/users/{pid}").json()
    assert u["signals"]["rated"] == 12 and u["signals"]["median_pass_time"] is not None
    assert not u["blocked"]

    assert boss.post(f"/api/admin/users/{pid}/block", json={"reason": " "}).status_code == 400
    u = boss.post(f"/api/admin/users/{pid}/block", json={"reason": "engine use"}).json()
    assert u["blocked"] and u["blocked_reason"] == "engine use" and u["log"][0]["action"] == "block"

    # Blocked: no playing, importing or settings; still sees why, and can delete their data.
    for r in (carol.get("/api/puzzle/next"), carol.post("/api/storm/start"),
              carol.post("/api/imports", json={"provider": "lichess", "username": "carol",
                                               "max_games": 25, "agree": True}),
              carol.post("/api/settings", json={"leaderboard": True})):
        assert r.status_code == 403 and "blocked" in r.json()["detail"]
    assert carol.get("/api/me").json()["user"]["blocked"]
    assert not any(e["player"] == pid for e in boss.get("/api/leaderboard").json()["entries"])
    assert boss.get(f"/api/players/{pid}").status_code == 404
    assert boss.get("/api/admin/users?status=blocked").json()["total"] == 1
    assert boss.get("/api/admin/overview").json()["players"]["blocked"] == 1

    boss.post(f"/api/admin/users/{pid}/unblock", json={"reason": "appeal upheld"})
    assert carol.get("/api/puzzle/next").status_code == 200
    log = boss.get("/api/admin/log").json()
    assert [(e["action"], e["target"]) for e in log[:2]] == [
        ("unblock", f"player:{pid}"), ("block", f"player:{pid}")]

    boss.post(f"/api/admin/users/{pid}/block", json={"reason": "again"})
    assert carol.post("/account/delete", follow_redirects=False).status_code == 303  # GDPR: always
    assert boss.get(f"/api/admin/users/{pid}").status_code == 404


def test_admins_cannot_be_blocked(site):
    boss = site["boss"]
    me = boss.get("/api/profile").json()["player"]
    r = boss.post(f"/api/admin/users/{me}/block", json={"reason": "oops"})
    assert r.status_code == 400 and "ADMINS" in r.json()["detail"]
    assert boss.post("/api/admin/users/nobody/block", json={"reason": "x"}).status_code == 404


def test_import_queue(site):
    boss, conn, carol_id = site["boss"], site["conn"], site["carol_id"]
    a = imports.request_import(conn, carol_id, "lichess", "carol", 50, now=time.time() - 600)
    conn.execute("UPDATE imports SET status = 'failed', error = 'boom' WHERE id = ?", (a["id"],))
    b = imports.request_import(conn, carol_id, "chesscom", "carol", 25)
    conn.execute("""INSERT INTO ingest_runs (source_file, games_seen, puzzles_added)
                    VALUES ('https://database.lichess.org/x-2026-09.pgn.zst', 1000, 12),
                           ('import:1', 5, 1)""")
    conn.commit()
    v = boss.get("/api/admin/imports").json()
    assert v["counts"]["queued"] == 1 and v["counts"]["failed"] == 1
    assert v["counts"]["games_queued"] == 25 and v["counts"]["oldest_wait"] is not None
    assert [r["status"] for r in v["rows"]] == ["queued", "failed"] and v["rows"][0]["player"]
    assert v["rows"][0]["name"] == "carol"
    assert [m["source_file"] for m in v["mining"]] == ["https://database.lichess.org/x-2026-09.pgn.zst"]

    assert boss.post(f"/api/admin/imports/{a['id']}/cancel").status_code == 400  # not queued
    assert boss.post(f"/api/admin/imports/{b['id']}/retry").status_code == 400  # not failed
    boss.post(f"/api/admin/imports/{b['id']}/cancel")
    v = boss.post(f"/api/admin/imports/{a['id']}/retry").json()
    st = {r["id"]: (r["status"], r["error"]) for r in v["rows"]}
    assert st[a["id"]] == ("queued", None) and st[b["id"]] == ("failed", "Cancelled by an admin.")
    r = boss.post("/api/admin/imports/start-worker").json()
    assert r["started"] is False and not r["counts"]["worker_on_demand"]  # no token configured
    assert [e["action"] for e in boss.get("/api/admin/log").json()[:3]] == [
        "start_worker", "retry_import", "cancel_import"]


def test_puzzle_list_sorts_by_every_column(site):
    boss, conn = site["boss"], site["conn"]
    # Give the puzzles varied stats so every column has something to order.
    ids = [r["id"] for r in conn.execute("SELECT id FROM positions ORDER BY id")]
    for i, pid in enumerate(ids):
        attempts = i % 7
        conn.execute(
            """UPDATE positions SET mu = ?, sigma = ?, attempts = ?, passes = ?, disabled = ?,
                   white = ?, source = ? WHERE id = ?""",
            (20 + (i * 37) % 13, 2 + (i * 11) % 6, attempts, (i * 3) % (attempts + 1),
             int(i % 9 == 0), f"p{(i * 29) % 50:02d}", "lichess" if i % 2 else "demo", pid))
    conn.commit()
    key = {
        "id": lambda r: r["id"], "loss": lambda r: r["blunder_loss"], "rating": lambda r: r["elo"],
        "sd": lambda r: r["sd"], "played": lambda r: r["attempts"], "source": lambda r: r["source"],
        "status": lambda r: r["disabled"], "game": lambda r: (r["white"] or "").lower(),
    }
    for col, get in key.items():
        for direction in ("asc", "desc"):
            rows = boss.get(f"/api/admin/puzzles?sort={col}&dir={direction}").json()["rows"]
            values = [get(r) for r in rows]
            assert values == sorted(values, reverse=direction == "desc"), (col, direction)
    for direction in ("asc", "desc"):
        rates = [r["pass_rate"] for r in
                 boss.get(f"/api/admin/puzzles?sort=safe&dir={direction}").json()["rows"]]
        played = [x for x in rates if x is not None]
        assert rates[len(played):] == [None] * (len(rates) - len(played))  # unplayed last, both ways
        assert played == sorted(played, reverse=direction == "desc")
    # Unknown columns fall back to newest first rather than erroring.
    rows = boss.get("/api/admin/puzzles?sort=;drop table positions&dir=sideways").json()["rows"]
    assert [r["id"] for r in rows] == sorted(ids, reverse=True)


def test_puzzle_list_rating_minus_two_sigma(site):
    boss, conn = site["boss"], site["conn"]
    ids = [r["id"] for r in conn.execute("SELECT id FROM positions ORDER BY id LIMIT 3")]
    # Highest rating, but so uncertain that rating − 2σ ranks it last of the three.
    for pid, (mu, sigma) in zip(ids, [(34, 6), (30, 1), (27, 2)]):
        conn.execute("UPDATE positions SET mu = ?, sigma = ? WHERE id = ?", (mu, sigma, pid))
    conn.execute("UPDATE positions SET mu = 10, sigma = 1 WHERE id NOT IN (?, ?, ?)", ids)
    conn.commit()
    rows = boss.get("/api/admin/puzzles?sort=low&dir=desc").json()["rows"]
    assert [r["id"] for r in rows[:3]] == [ids[1], ids[2], ids[0]]
    lows = [r["elo"] - 2 * r["sd"] for r in rows]
    assert lows == sorted(lows, reverse=True)
