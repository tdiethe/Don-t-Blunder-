import json
import time

import pytest
from fastapi.testclient import TestClient

from dontblunder import accounts, db, storm
from dontblunder.app import create_app
from dontblunder.puzzles_json import DEMO_PUZZLES, load_puzzles


@pytest.fixture
def client(db_target):
    conn = db.connect(db_target)
    load_puzzles(conn, json.loads(DEMO_PUZZLES.read_text()))
    conn.close()
    return TestClient(create_app(db_target))


@pytest.fixture
def clock(monkeypatch):
    """Server time under the test's control."""
    t = {"now": time.time()}
    monkeypatch.setattr(time, "time", lambda: t["now"])
    return t


def pass_and_fail(db_target, position_id):
    """(the best move, the worst move) of a position."""
    conn = db.connect(db_target)
    rows = conn.execute("SELECT uci, loss FROM position_moves WHERE position_id = ? ORDER BY loss",
                        (position_id,)).fetchall()
    conn.close()
    return rows[0]["uci"], rows[-1]["uci"]


def play(client, db_target, run, puzzle, good=True):
    good_uci, bad_uci = pass_and_fail(db_target, puzzle["id"])
    return client.post(f"/api/storm/{run['id']}/move",
                       json={"position_id": puzzle["id"], "uci": good_uci if good else bad_uci})


def test_a_run(client, db_target, clock):
    info = client.get("/api/storm").json()
    assert info["records"] is None and info["rules"]["duration"] == storm.DURATION
    s = client.post("/api/storm/start").json()
    run, puzzle = s["run"], s["puzzle"]
    assert run["remaining"] == storm.DURATION and puzzle["legal"]

    clock["now"] += 2
    r = play(client, db_target, run, puzzle).json()
    assert r["correct"] and r["run"]["solved"] == 1 and r["run"]["streak"] == 1
    assert r["run"]["remaining"] == pytest.approx(storm.DURATION - 2)
    first = puzzle["id"]
    puzzle = r["puzzle"]
    assert puzzle["id"] != first

    r = play(client, db_target, run, puzzle, good=False).json()
    assert not r["correct"] and r["best"] and r["run"]["streak"] == 0
    assert r["run"]["remaining"] == pytest.approx(storm.DURATION - 2 - storm.PENALTY)
    puzzle = r["puzzle"]

    # Stale or illegal moves are refused.
    assert client.post(f"/api/storm/{run['id']}/move",
                       json={"position_id": first, "uci": "e2e4"}).status_code == 409
    assert client.post(f"/api/storm/{run['id']}/move",
                       json={"position_id": puzzle["id"], "uci": "a1a8"}).status_code == 400

    # Five in a row earns the bonus.
    for _ in range(storm.BONUS_EVERY):
        r = play(client, db_target, run, puzzle).json()
        puzzle = r["puzzle"]
    assert r["run"]["streak"] == storm.BONUS_EVERY
    assert r["run"]["remaining"] == pytest.approx(
        storm.DURATION - 2 - storm.PENALTY + storm.BONUS)

    end = client.post(f"/api/storm/{run['id']}/end").json()
    assert end["run"]["ended"] and end["summary"]["solved"] == 6
    assert end["summary"]["mistakes"] == 1 and end["summary"]["best_streak"] == 5
    assert len(end["summary"]["missed"]) == 1 and end["summary"]["new_best"]
    assert end["summary"]["records"]["all_time"] == 6
    assert client.post(f"/api/storm/{run['id']}/move",
                       json={"position_id": puzzle["id"], "uci": "e2e4"}).status_code == 409

    # A worse run isn't a new best.
    s = client.post("/api/storm/start").json()
    end = client.post(f"/api/storm/{s['run']['id']}/end").json()
    assert not end["summary"]["new_best"] and end["summary"]["records"]["runs"] == 2


def test_clock_is_the_servers(client, db_target, clock):
    s = client.post("/api/storm/start").json()
    clock["now"] += storm.DURATION + 5  # the browser didn't stop in time
    r = play(client, db_target, s["run"], s["puzzle"])
    assert r.status_code == 409 and "time" in r.json()["detail"]
    end = client.post(f"/api/storm/{s['run']['id']}/end").json()
    assert end["run"]["ended"] and end["summary"]["solved"] == 0


def test_penalties_can_end_the_run(client, db_target, clock):
    s = client.post("/api/storm/start").json()
    run, puzzle = s["run"], s["puzzle"]
    clock["now"] += storm.DURATION - storm.PENALTY + 1
    r = play(client, db_target, run, puzzle, good=False).json()
    assert r["run"]["ended"] and r["puzzle"] is None and r["summary"]["mistakes"] == 1


def test_runs_are_private_and_unrated(client, db_target):
    s = client.post("/api/storm/start").json()
    other = TestClient(client.app)
    assert other.post(f"/api/storm/{s['run']['id']}/end").status_code == 404
    play(client, db_target, s["run"], s["puzzle"])
    me = client.get("/api/me").json()["user"]
    assert me["attempts"] == 0 and me["rating"]["elo"] == 1500  # ratings untouched
    # A position seen in a storm isn't served (or rated) in rated play.
    for _ in range(3):
        p = client.get("/api/puzzle/next").json()
        assert p["id"] != s["puzzle"]["id"]


def test_difficulty_ramps_and_positions_dont_repeat(db_target):
    conn = db.connect(db_target)
    load_puzzles(conn, json.loads(DEMO_PUZZLES.read_text()))
    # Spread the puzzles' ratings so the ramp has something to follow.
    ids = [r["id"] for r in conn.execute("SELECT id FROM positions ORDER BY id")]
    for i, pid in enumerate(ids):
        conn.execute("UPDATE positions SET mu = ? WHERE id = ?", (10 + i * 0.6, pid))
    conn.commit()
    user = accounts.new_user(conn)
    run, pos = storm.start(conn, user)
    seen, mus = {pos["id"]}, [pos["mu"]]
    for _ in range(12):
        good = conn.execute("SELECT uci FROM position_moves WHERE position_id = ? ORDER BY loss LIMIT 1",
                            (pos["id"],)).fetchone()["uci"]
        res, pos = storm.move(conn, user, run["id"], pos["id"], good)
        assert pos["id"] not in seen
        seen.add(pos["id"])
        mus.append(pos["mu"])
    assert sum(mus[-4:]) / 4 > sum(mus[:4]) / 4  # harder as you go
