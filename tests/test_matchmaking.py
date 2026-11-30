import random
import statistics

import pytest
from fastapi.testclient import TestClient

from dontblunder import accounts, admin, db, service, timemodel, trueskill
from dontblunder.app import create_app
from dontblunder.auth import Profile
from dontblunder.trueskill import Rating

GAMMA = timemodel.GAMMA_PRIOR


def add_positions(conn, specs):
    """Positions with given (mu, sigma); one passing and one failing move each."""
    ids = []
    for i, (mu, sigma) in enumerate(specs):
        epd = f"pos{i}"
        pid = conn.execute(
            """INSERT INTO positions (epd, fen, blunder_uci, blunder_san, blunder_loss, best_win, n_legal,
                   n_ok, source, engine_depth, mu, sigma) VALUES (?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id""",
            (epd, "k7/8/8/8/8/8/P7/K7 w - - 0 1", "a1b1", "Kb1", 40.0, 60.0, 2, 1, "test", 12, mu, sigma),
        ).fetchone()["id"]
        conn.executemany(
            "INSERT INTO position_moves (position_id, uci, san, cp, mate, win, loss) VALUES (?,?,?,?,?,?,?)",
            [(pid, "a2a3", "a3", 100, None, 60.0, 0.0), (pid, "a1b1", "Kb1", -300, None, 20.0, 40.0)])
        ids.append(pid)
    conn.commit()
    return ids


@pytest.fixture
def conn(db_target):
    c = db.connect(db_target)
    yield c
    c.close()


def player(conn, mu=25.0, sigma=3.0):
    u = accounts.new_user(conn)
    conn.execute("UPDATE users SET mu = ?, sigma = ? WHERE id = ?", (mu, sigma, u["id"]))
    conn.commit()
    return accounts.get_user(conn, u["id"])


def test_expected_information_prefers_uncertainty_and_fair_matches():
    me = Rating(25, 3)
    settled, fresh = Rating(24, 1), Rating(24, trueskill.SIGMA)
    assert timemodel.expected_information(me, fresh, GAMMA, 15) > 5 * timemodel.expected_information(me, settled, GAMMA, 15)
    # A hopeless mismatch teaches less than a fair one with the same uncertainty.
    assert timemodel.expected_information(me, Rating(24, 3), GAMMA, 15) > \
        timemodel.expected_information(me, Rating(45, 3), GAMMA, 15)


def test_match_picks_aim_for_the_target_pass_chance(conn):
    rng = random.Random(1)
    add_positions(conn, [(rng.uniform(12, 38), 2.0) for _ in range(300)])
    me = player(conn)
    ps = [service.pick_puzzle(conn, me, rng, explore=0, clock_for=lambda p: 15)["_pick"] for _ in range(300)]
    assert {p["how"] for p in ps} == {"match"}
    mean = statistics.mean(p["p"] for p in ps)
    assert abs(mean - service.TARGET_PASS) < 0.04, mean
    assert sum(abs(p["p"] - service.TARGET_PASS) < 0.25 for p in ps) > 0.95 * len(ps)


def test_the_clock_changes_which_puzzles_are_picked(conn):
    rng = random.Random(2)
    add_positions(conn, [(rng.uniform(12, 38), 2.0) for _ in range(300)])
    me = player(conn)
    def mean_mu(seconds):
        return statistics.mean(
            service.pick_puzzle(conn, me, rng, explore=0, clock_for=lambda p: seconds)["mu"] for _ in range(200))
    assert mean_mu(5) < mean_mu(45) - 1.0  # less time: easier puzzles for the same pass chance


def test_explore_picks_are_fair_and_favour_uncertain_puzzles(conn):
    rng = random.Random(3)
    add_positions(conn, [(rng.uniform(15, 30), 1.0) for _ in range(100)] +
                        [(rng.uniform(15, 30), 7.0) for _ in range(100)])
    me = player(conn)
    picks = [service.pick_puzzle(conn, me, rng, explore=1.0) for _ in range(200)]
    assert {p["_pick"]["how"] for p in picks} == {"explore"}
    lo, hi = service.EXPLORE_RANGE
    assert all(lo <= p["_pick"]["p"] <= hi for p in picks)
    assert sum(p["sigma"] > 5 for p in picks) > 0.8 * len(picks)
    # About EXPLORE of ordinary picks explore.
    mix = [service.pick_puzzle(conn, me, rng)["_pick"]["how"] for _ in range(1000)]
    assert abs(mix.count("explore") / 1000 - service.EXPLORE) < 0.05


def test_selection_is_recorded(conn, db_target):
    add_positions(conn, [(22.0, 2.0)])
    c = TestClient(create_app(db_target))
    p = c.get("/api/puzzle/next").json()
    c.post(f"/api/puzzle/{p['id']}/attempt", json={"ticket": p["ticket"], "uci": "a2a3"})
    p2 = c.get("/api/puzzle/next").json()  # only one puzzle: a replay
    c.post(f"/api/puzzle/{p2['id']}/attempt", json={"ticket": p2["ticket"], "uci": "a2a3"})
    got = [r["selection"] for r in conn.execute("SELECT selection FROM attempts ORDER BY id")]
    assert got[0] in ("match", "explore") and got[1] == "replay"


def fake_attempt(conn, user_id, pid, me, puzzle, seconds, passed, selection="match"):
    conn.execute(
        """INSERT INTO attempts (user_id, position_id, uci, loss, outcome, rated, user_mu_before,
               user_sigma_before, pos_mu_before, pos_sigma_before, gamma_mu_before, gamma_sigma_before,
               time_limit, time_used, clock_mode, selection)
           VALUES (?,?,?,?,?,1,?,?,?,?,?,?,?,?,?,?)""",
        (user_id, pid, "a2a3", 0.0, "pass" if passed else "fail", me.mu, me.sigma, puzzle.mu, puzzle.sigma,
         GAMMA.mu, GAMMA.sigma, seconds, seconds / 2, "varied", selection))


def test_calibration(conn):
    (pid,) = add_positions(conn, [(25.0, 2.0)])
    u = player(conn)
    rng = random.Random(4)
    # Outcomes drawn from the model's own predictions: well calibrated.
    for _ in range(3000):
        me, pz = Rating(rng.uniform(15, 35), 3), Rating(rng.uniform(15, 35), 3)
        seconds = timemodel.sample_time_limit(rng)
        p = timemodel.pass_probability(me, pz, GAMMA, seconds)
        fake_attempt(conn, u["id"], pid, me, pz, seconds, rng.random() < p,
                     selection=rng.choice(["match", "explore"]))
    conn.commit()
    good = admin.calibration(conn)
    assert good["n"] == 3000 and sum(b["n"] for b in good["bins"]) == 3000
    assert good["metrics"]["ece"] < 0.04 and good["metrics"]["brier_skill"] > 0.1
    assert set(good["by_selection"]) == {"match", "explore"} and good["target"] == service.TARGET_PASS
    for b in good["bins"]:
        if b["n"] > 100:
            assert b["interval"][0] - 0.03 <= b["predicted"] <= b["interval"][1] + 0.03
    # Flip the outcomes: badly calibrated, and it shows.
    conn.execute("UPDATE attempts SET outcome = CASE WHEN outcome = 'pass' THEN 'fail' ELSE 'pass' END")
    conn.commit()
    bad = admin.calibration(conn)
    assert bad["metrics"]["ece"] > 0.2 and bad["metrics"]["brier_skill"] < 0


def test_calibration_page_is_admin_only(db_target, monkeypatch):
    monkeypatch.setenv("ADMINS", "lichess:boss")
    conn = db.connect(db_target)
    app = create_app(db_target)
    assert TestClient(app).get("/api/admin/calibration").status_code == 404
    boss = TestClient(app)
    uid = accounts.sign_in(conn, "lichess", Profile("b", "boss"), None)
    boss.cookies.set("dbs", accounts.start_session(conn, uid), domain="testserver.local")
    r = boss.get("/api/admin/calibration?days=7").json()
    assert r["n"] == 0 and len(r["bins"]) == admin.CALIBRATION_BINS
    conn.close()


def test_large_tables_use_the_banded_shortlist(conn, monkeypatch):
    """With plenty of puzzles the shortlist comes from a band around the target
    rating (no full sort), still skips seen puzzles, and still finds puzzles for
    a player far from all of them."""
    monkeypatch.setattr(service, "_ID_RANGE", {})
    rng = random.Random(3)
    ids = add_positions(conn, [(rng.uniform(15, 35), 2.0) for _ in range(600)])
    me = player(conn, mu=25.0)
    seen = set(ids[:300])
    conn.executemany(
        """INSERT INTO attempts (user_id, position_id, uci, loss, outcome, rated, user_mu_before, user_sigma_before,
               user_mu_after, user_sigma_after) VALUES (?,?,?,?,?,1,25,3,25,3)""",
        [(me["id"], pid, "a2a3", 0.0, "pass") for pid in seen])
    conn.commit()
    calls = []
    real = service._shortlist
    monkeypatch.setattr(service, "_shortlist", lambda *a: calls.append(1) or real(*a))
    picks = [service.pick_puzzle(conn, me, rng, explore=0) for _ in range(40)]
    assert len(calls) == 40 and all(p["id"] not in seen for p in picks)
    rows = real(conn, me, 24.0, rng)
    assert len(rows) >= service.CANDIDATE_POOL // 2
    assert all(abs(r["mu"] - 24.0) <= service.SHORTLIST_BANDS[-1] for r in rows)
    # Far above every puzzle: the nearest ones, by the rating index.
    far = real(conn, player(conn, mu=80.0), 78.0, rng)
    assert len(far) == service.CANDIDATE_POOL
    assert min(r["mu"] for r in far) > sorted(r["mu"] for r in conn.execute("SELECT mu FROM positions"))[-121] - 1e-9
