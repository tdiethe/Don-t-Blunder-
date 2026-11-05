"""Puzzle priors from features: fitting, the honest comparison, switching on and off."""

import math
import random

import pytest

from dontblunder import accounts, db, priors, service, timemodel, trueskill
from dontblunder.trueskill import Rating

N_PUZZLES = 160
N_USERS = 25


def _position(conn, i, n_legal, n_ok, mover_elo, attempts=0):
    pieces = "rnbqkbnr/pppppppp/8/8/8/8/PPPPPPPP/RNBQKBNR"
    cur = conn.execute(
        """INSERT INTO positions (epd, fen, blunder_uci, blunder_san, blunder_loss, best_win, n_legal, n_ok,
               source, engine_depth, mover_elo, attempts) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id""",
        (f"{pieces} w - - {i}", f"{pieces} w KQkq - 0 1", "e2e4", "e4", 40.0, 60.0, n_legal, n_ok,
         "test", 12, mover_elo, attempts))
    return cur.fetchone()["id"]


@pytest.fixture
def world(db_target):
    """Puzzles whose true difficulty depends on their safe-move share and on how
    strong the blunderer was, played by players of known strength."""
    conn = db.connect(db_target)
    from dontblunder.app import create_app
    create_app(db_target)  # schema
    rng = random.Random(7)
    truth = {}
    for i in range(N_PUZZLES):
        n_legal = rng.randint(10, 40)
        n_ok = rng.randint(1, n_legal)
        elo = rng.choice([None, *range(1000, 2400, 100)])
        x = priors._logit((n_ok + 0.5) / (n_legal + 1))
        mu = 25 - 4.0 * x + (1.5 * (elo - 1500) / 400 if elo else 0) + rng.gauss(0, 1.5)
        truth[_position(conn, i, n_legal, n_ok, elo)] = mu
    users = []
    for _ in range(N_USERS):
        u = accounts.new_user(conn)
        users.append((u["id"], rng.gauss(25, 5)))
    played = list(truth)[: N_PUZZLES * 3 // 4]  # a quarter stay unplayed
    eps = trueskill.draw_margin()
    for pid in played:
        for uid, skill in rng.sample(users, rng.randint(1, 6)):
            c = math.sqrt(2 * trueskill.BETA ** 2 + 4.0)
            t = (skill - truth[pid]) / c
            p_pass, p_fail = trueskill._cdf(t - eps / c), trueskill._cdf(-t - eps / c)
            r = rng.random()
            outcome = "pass" if r < p_pass else "fail" if r < p_pass + p_fail else "partial"
            conn.execute(
                """INSERT INTO attempts (user_id, position_id, uci, loss, outcome, rated, user_mu_before,
                       user_sigma_before, user_mu_after, user_sigma_after, pos_mu_before, pos_sigma_before,
                       pos_mu_after, pos_sigma_after, time_limit, gamma_mu_before, gamma_sigma_before)
                   VALUES (?,?,?,?,?,1,?,?,?,?,?,?,?,?,?,?,?)""",
                (uid, pid, "e2e4", 0.0, outcome, skill, 2.0, skill, 2.0, 25.0, trueskill.SIGMA,
                 25.0, trueskill.SIGMA, timemodel.T_REF, 0.0, 0.01))
        conn.execute("UPDATE positions SET attempts = (SELECT COUNT(*) FROM attempts WHERE position_id = ?) "
                     "WHERE id = ?", (pid, pid))
    conn.commit()
    yield conn, truth, played
    conn.close()


def test_fit_finds_what_makes_puzzles_hard_and_beats_the_flat_prior(world, monkeypatch):
    conn, truth, _ = world
    monkeypatch.setattr(priors, "MIN_ATTEMPTS", 50)
    report = priors.run(conn)
    w = {x["name"]: x["elo"] for x in report["weights"]}
    assert w["safe_share"] < -100  # more safe moves: easier (true: -4 μ ≈ -192 rating points)
    assert w["mover_elo"] > 20  # stronger players blundered: harder (true: +1.5 μ ≈ +72)
    assert report["tau_elo"] < report["flat_sigma_elo"] / 2  # far less unexplained spread than ±420
    assert report["explained"] > 0.5
    ev = report["evaluation"]
    assert ev["features"]["n"] == ev["flat"]["n"] > 50
    assert ev["log_loss_gain"] > 0  # better predictions of fresh puzzles than the flat prior
    assert priors.latest(conn)["attempts"] == report["attempts"]


def test_too_little_data_only_reports(world, monkeypatch):
    conn, *_ = world
    monkeypatch.setattr(priors, "MIN_ATTEMPTS", 10**6)
    priors.set_enabled(conn, True)
    out = priors.daily(conn, log=lambda *_: None)
    assert "Too few rated attempts" in out["report"]["error"] and "model" not in out["report"]
    assert out == {"report": out["report"], "applied": False}
    assert conn.execute("SELECT COUNT(*) AS n FROM positions WHERE prior_mu IS NOT NULL").fetchone()["n"] == 0


def test_apply_clear_and_rerate(world, monkeypatch):
    conn, truth, played = world
    monkeypatch.setattr(priors, "MIN_ATTEMPTS", 50)
    unplayed = [pid for pid in truth if pid not in played]
    before = {r["id"]: (r["mu"], r["sigma"]) for r in conn.execute("SELECT id, mu, sigma FROM positions")}

    # Off (the default): the daily job reports but changes nothing.
    out = priors.daily(conn, log=lambda *_: None)
    assert out["cleared"] == 0
    assert {r["id"]: (r["mu"], r["sigma"]) for r in conn.execute("SELECT id, mu, sigma FROM positions")} == before

    # On: unplayed puzzles start from their feature prior; played ones keep their ratings.
    priors.set_enabled(conn, True)
    out = priors.daily(conn, log=lambda *_: None)
    assert out["unplayed_updated"] == len(unplayed)
    rows = {r["id"]: r for r in conn.execute("SELECT * FROM positions")}
    assert all(rows[p]["prior_mu"] is not None for p in truth)
    assert all((rows[p]["mu"], rows[p]["sigma"]) == (rows[p]["prior_mu"], rows[p]["prior_sigma"]) for p in unplayed)
    assert all((rows[p]["mu"], rows[p]["sigma"]) == before[p] for p in played)
    err_flat = sum((25 - truth[p]) ** 2 for p in unplayed) / len(unplayed)
    err_prior = sum((rows[p]["mu"] - truth[p]) ** 2 for p in unplayed) / len(unplayed)
    assert err_prior < err_flat / 3  # unplayed puzzles are now near their true ratings
    assert all(rows[p]["sigma"] < trueskill.SIGMA for p in unplayed)

    # A rerate replays played puzzles from their priors.
    service.rerate(conn)
    p = played[0]
    first = conn.execute("SELECT pos_mu_before, pos_sigma_before FROM attempts WHERE position_id = ? ORDER BY id",
                         (p,)).fetchone()
    assert (first["pos_mu_before"], first["pos_sigma_before"]) == pytest.approx(
        (rows[p]["prior_mu"], rows[p]["prior_sigma"]))

    # Off again: unplayed puzzles go back to the flat prior.
    priors.set_enabled(conn, False)
    out = priors.daily(conn, log=lambda *_: None)
    assert out["cleared"] == len(truth)
    rows = {r["id"]: r for r in conn.execute("SELECT * FROM positions")}
    assert all((rows[p]["mu"], rows[p]["sigma"]) == (trueskill.MU, trueskill.SIGMA) for p in unplayed)
    assert all(rows[p]["prior_mu"] is None for p in truth)


def test_features_use_repeat_blunders_and_blunder_rate():
    base = {"fen": "8/8/8/8/8/8/8/K6k w - - 0 1", "n_legal": 20, "n_ok": 5, "mover_elo": 1500,
            "blunder_loss": 40, "best_win": 60, "occurrences": 1, "seen_games": 0, "seen_blunders": 0,
            "blunder_elo_sum": 0, "blunder_elo_n": 0, "forcing_safe": 1}
    f = dict(zip([n for n, _ in priors.FEATURES], priors.features(base, 0.05)))
    assert f["blunder_rate"] == 0 and f["repeat_blunders"] == 0 and f["repeat_elo"] == 0
    assert f["forcing_safe"] == 0.2 and f["pieces"] == 2 / 32
    # Reached by 41 games, blundered in 21: far above a 5% average, even shrunk.
    hard = {**base, "occurrences": 21, "seen_games": 41, "seen_blunders": 21,
            "blunder_elo_sum": 20 * 1900, "blunder_elo_n": 20}
    f = dict(zip([n for n, _ in priors.FEATURES], priors.features(hard, 0.05)))
    assert f["blunder_rate"] > 2 and f["repeat_blunders"] == pytest.approx(math.log(21))
    assert f["repeat_elo"] == 1.0
    # The one game that made it a puzzle doesn't count towards its rate.
    once = {**base, "seen_games": 1, "seen_blunders": 1}
    assert priors.features(once, 0.05)[-1] == 0
    assert priors.average_rate([hard, once]) == pytest.approx(21 / 50)


def test_admin_switch(db_target, monkeypatch):
    from fastapi.testclient import TestClient

    from dontblunder.app import create_app
    from dontblunder.auth import Profile

    monkeypatch.setenv("ADMINS", "lichess:boss")
    app = create_app(db_target)
    TestClient(app).get("/api/health")
    conn = db.connect(db_target)
    boss = TestClient(app)
    boss.cookies.set("dbs", accounts.start_session(conn, accounts.sign_in(conn, "lichess", Profile("boss", "boss"), None)),
                     domain="testserver.local")
    assert TestClient(app).get("/api/admin/priors").status_code in (403, 404)
    assert boss.get("/api/admin/priors").json() == {"enabled": False, "applied": 0, "report": None}
    priors.run(conn)  # too little data: a report with an error
    r = boss.post("/api/admin/priors", json={"enabled": True}).json()
    assert r["enabled"] and "Too few" in r["report"]["error"]
    assert priors.enabled(conn)
    assert not boss.post("/api/admin/priors", json={"enabled": False}).json()["enabled"]
    conn.close()
