import random

import pytest
from fastapi.testclient import TestClient

from dontblunder import accounts, db, service
from dontblunder.app import create_app
from dontblunder.auth import Profile

from .test_matchmaking import add_positions


def ratings(conn):
    users = {r["id"]: (r["mu"], r["sigma"]) for r in conn.execute("SELECT id, mu, sigma FROM users")}
    pos = {r["id"]: (r["mu"], r["sigma"]) for r in conn.execute("SELECT id, mu, sigma FROM positions")}
    g = service.get_gamma(conn)
    return users, pos, (g.mu, g.sigma)


def assert_same(a, b):
    for x, y in zip(a[:2], b[:2]):
        assert x.keys() == y.keys()
        for k in x:
            assert x[k] == pytest.approx(y[k], abs=1e-9)
    assert a[2] == pytest.approx(b[2], abs=1e-9)


@pytest.fixture
def played(db_target, monkeypatch):
    """Three players, each playing a dozen puzzles on varied clocks, some passing."""
    monkeypatch.setenv("ADMINS", "lichess:boss")
    conn = db.connect(db_target)
    rng = random.Random(5)
    add_positions(conn, [(rng.uniform(18, 32), 6.0) for _ in range(30)])
    app = create_app(db_target)
    clients = []
    for name in ("boss", "ann", "bo"):
        uid = accounts.sign_in(conn, "lichess", Profile(name, name), None)
        c = TestClient(app)
        c.cookies.set("dbs", accounts.start_session(conn, uid), domain="testserver.local")
        clients.append(c)
    for _ in range(12):
        for c in clients:
            p = c.get("/api/puzzle/next").json()
            c.post(f"/api/puzzle/{p['id']}/attempt",
                   json={"ticket": p["ticket"], "uci": rng.choice(["a2a3", "a1b1"]), "time_used": 1.0})
    # One skipped (paused) puzzle, which never counts.
    p = clients[1].get("/api/puzzle/next").json()
    clients[1].post(f"/api/puzzle/{p['id']}/skip", json={"ticket": p["ticket"]})
    yield conn, clients
    conn.close()


def test_rerate_reproduces_live_play(played):
    conn, _ = played
    live = ratings(conn)
    summary = service.rerate(conn)
    assert summary["attempts"] == 36 and summary["timed"] == 36 and summary["players"] == 3
    assert_same(ratings(conn), live)


def test_rerate_repairs_ratings(played):
    conn, _ = played
    live = ratings(conn)
    history = [dict(r) for r in conn.execute("SELECT * FROM attempts ORDER BY id")]
    # Scramble everything a replay should rebuild.
    conn.execute("UPDATE users SET mu = 3, sigma = 1")
    conn.execute("UPDATE positions SET mu = 40, sigma = 0.5 WHERE attempts > 0")
    conn.execute("UPDATE model_params SET mu = -3.3, sigma = 1 WHERE name = 'gamma'")
    conn.execute("UPDATE attempts SET user_mu_after = 0, pos_mu_after = 0, gamma_mu_after = -9 WHERE outcome <> 'skip'")
    conn.commit()
    service.rerate(conn)
    assert_same(ratings(conn), live)
    for before, after in zip(history, conn.execute("SELECT * FROM attempts ORDER BY id")):
        for col in ("user_mu_after", "pos_mu_after", "gamma_mu_after", "outcome", "time_limit"):
            assert after[col] == pytest.approx(before[col], abs=1e-9)


def test_rerate_handles_attempts_from_before_the_time_model(played):
    conn, _ = played
    first = conn.execute("SELECT id FROM attempts WHERE rated = 1 ORDER BY id LIMIT 1").fetchone()["id"]
    conn.execute("UPDATE attempts SET time_limit = NULL, gamma_mu_before = NULL WHERE id = ?", (first,))
    conn.commit()
    summary = service.rerate(conn)
    assert summary["timed"] == 35
    row = conn.execute("SELECT time_weight, gamma_mu_after FROM attempts WHERE id = ?", (first,)).fetchone()
    assert row["time_weight"] is None and row["gamma_mu_after"] is None


def test_admin_rerate_and_attempt_pages(played):
    conn, (boss, ann, _) = played
    assert ann.post("/api/admin/rerate").status_code == 404  # admins only
    r = boss.post("/api/admin/rerate").json()
    assert r["attempts"] == 36 and "elo" in r["gamma_after"]
    log = boss.get("/api/admin/log").json()
    assert any(e["action"] == "rerate" for e in log)

    pid = ann.get("/api/profile").json()["player"]
    page1 = boss.get(f"/api/admin/users/{pid}/attempts").json()
    assert page1["total"] == 13 and len(page1["rows"]) == 13  # 12 played + 1 skipped
    assert page1["rows"][0]["outcome"] == "skip"  # newest first
    assert all(a["best"] == "a3" for a in page1["rows"])
    assert {a["played"] for a in page1["rows"][1:]} <= {"a3", "Kb1"}
    page2 = boss.get(f"/api/admin/users/{pid}/attempts?offset=10").json()
    assert [a["id"] for a in page2["rows"]] == [a["id"] for a in page1["rows"][10:]]
    assert ann.get(f"/api/admin/users/{pid}/attempts").status_code == 404
    assert boss.get("/api/admin/users/nobody/attempts").status_code == 404


def test_rerate_reproduces_untimed_play(played):
    """Untimed attempts are rated at UNTIMED_SECONDS and never move gamma, live or replayed."""
    conn, clients = played
    g = service.get_gamma(conn)
    conn.commit()  # end the read, so the app can write (SQLite)
    for c in clients:
        p = c.get("/api/puzzle/next?clock=untimed").json()
        c.post(f"/api/puzzle/{p['id']}/attempt", json={"ticket": p["ticket"], "uci": "a2a3", "time_used": 90.0})
    assert (service.get_gamma(conn).mu, service.get_gamma(conn).sigma) == (g.mu, g.sigma)
    live = ratings(conn)
    summary = service.rerate(conn)
    assert summary["attempts"] == 39 and summary["timed"] == 36
    assert_same(ratings(conn), live)
