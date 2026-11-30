import os
import re
import time

import pytest
from fastapi.testclient import TestClient

from dontblunder import db, service, timemodel
from dontblunder.app import create_app

FEN = "rnbqkbnr/pppp1ppp/8/4p3/8/5P2/PPPPP1PP/RNBQKBNR w KQkq - 0 2"


@pytest.fixture
def client(db_target):
    conn = db.connect(db_target)
    pid = conn.execute(
        """INSERT INTO positions (epd, fen, blunder_uci, blunder_san, blunder_loss, best_win,
               n_legal, n_ok, source, engine_depth) VALUES (?,?,?,?,?,?,?,?,?,?) RETURNING id""",
        (FEN.rsplit(" ", 2)[0], FEN, "g2g4", "g4", 48.0, 48.0, 3, 1, "test", 12),
    ).fetchone()["id"]
    conn.executemany(
        "INSERT INTO position_moves (position_id, uci, san, cp, mate, win, loss) VALUES (?,?,?,?,?,?,?)",
        [(pid, "e2e4", "e4", -20, None, 48.0, 0.0),
         (pid, "a2a3", "a3", -100, None, 35.0, 13.0),
         (pid, "g2g4", "g4", None, -1, 0.0, 48.0)],
    )
    conn.commit()
    conn.close()
    return TestClient(create_app(db_target))


def attempt(client, p, uci, time_used=4.0):
    return client.post(f"/api/puzzle/{p['id']}/attempt",
                       json={"ticket": p["ticket"], "uci": uci, "time_used": time_used})


def test_puzzle_flow(client):
    p = client.get("/api/puzzle/next").json()
    assert p["fen"] == FEN
    assert sorted(p["legal"]) == ["a2a3", "e2e4", "g2g4"]
    assert "blunder_uci" not in p  # answer isn't leaked before the attempt
    assert timemodel.T_MIN <= p["time_limit"] <= timemodel.T_MAX

    r = attempt(client, p, "e2e4", time_used=0.01).json()  # server elapsed is tiny too
    assert r["outcome"] == "pass" and r["classification"] == "best" and r["rated"]
    assert r["user"]["after"]["mu"] > r["user"]["before"]["mu"]
    assert r["puzzle"]["after"]["mu"] < r["puzzle"]["before"]["mu"]
    assert r["game"]["blunder_san"] == "g4"
    assert [m["uci"] for m in r["moves"]] == ["e2e4", "a2a3", "g2g4"]
    assert not r["time"]["timed_out"]
    assert r["time"]["scored_at"] == p["time_limit"]  # rated at the clock it was given

    me = client.get("/api/me").json()["user"]
    assert me["attempts"] == 1 and me["passes"] == 1

    assert attempt(client, p, "g2g4").status_code == 409  # ticket already used
    p2 = client.get("/api/puzzle/next").json()  # only one puzzle: replayed
    again = attempt(client, p2, "g2g4").json()
    assert again["outcome"] == "fail" and not again["rated"]
    assert client.get("/api/me").json()["user"]["attempts"] == 1
    assert client.get("/api/model").json()["gamma"]["n"] == 1


def test_fail_and_partial(client):
    p = client.get("/api/puzzle/next").json()
    r = attempt(client, p, "g2g4").json()
    assert r["outcome"] == "fail"
    assert r["user"]["after"]["mu"] < r["user"]["before"]["mu"]
    assert r["time"]["scored_at"] == p["time_limit"]  # fails are scored at full time

    other = TestClient(client.app)  # a fresh user (no cookie)
    p = other.get("/api/puzzle/next").json()
    r = attempt(other, p, "a2a3").json()
    assert r["outcome"] == "partial" and r["classification"] == "inaccuracy"


def test_timeouts(client):
    p = client.get("/api/puzzle/next").json()
    r = attempt(client, p, None).json()
    assert r["outcome"] == "fail" and r["classification"] == "timeout" and r["time"]["timed_out"]


def test_late_move_is_a_timeout_even_if_good(client, monkeypatch):
    p = client.get("/api/puzzle/next").json()
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + p["time_limit"] + 10)
    r = attempt(client, p, "e2e4", time_used=1.0).json()  # client claims 1s; server saw more
    assert r["outcome"] == "fail" and r["time"]["timed_out"]
    assert r["classification"] == "best"  # the move itself is still graded for feedback


def test_errors(client):
    p = client.get("/api/puzzle/next").json()
    assert attempt(client, p, "e2e5").status_code == 400
    assert client.post("/api/puzzle/999/attempt", json={"ticket": p["ticket"], "uci": "e2e4"}).status_code == 404
    assert attempt(client, {**p, "ticket": "nope"}, "e2e4").status_code == 409


def test_index_served(client):
    assert "Don't Blunder" in client.get("/").text


def test_seed_demo_fills_only_an_empty_database(db_target, monkeypatch):
    def positions(client):
        return client.get("/api/stats").json()["positions"]

    assert positions(TestClient(create_app(db_target))) == 0  # off by default
    monkeypatch.setenv("SEED_DEMO", "1")
    assert positions(TestClient(create_app(db_target))) == 50
    assert positions(TestClient(create_app(db_target))) == 50  # not loaded twice
    p = TestClient(create_app(db_target)).get("/api/puzzle/next").json()
    assert p["legal"] and p["time_limit"]


def test_seed_demo_leaves_real_puzzles_alone(client, monkeypatch):
    monkeypatch.setenv("SEED_DEMO", "1")
    assert TestClient(client.app).get("/api/stats").json()["positions"] == 1


def test_vercel_without_database_explains_instead_of_crashing(monkeypatch):
    for key in list(os.environ):
        if key.endswith(("DATABASE_URL", "POSTGRES_URL")):
            monkeypatch.delenv(key)
    monkeypatch.setenv("VERCEL", "1")
    client = TestClient(create_app())  # must not raise at startup
    h = client.get("/api/health").json()
    assert not h["ok"] and h["database"] == "none" and "DATABASE_URL" in h["error"]
    r = client.get("/api/puzzle/next")
    assert r.status_code == 503 and "DATABASE_URL" in r.json()["detail"]
    assert client.get("/").status_code == 200  # the page itself still loads


def test_unreachable_database_reports_503(monkeypatch):
    client = TestClient(create_app("postgresql://nobody:x@127.0.0.1:1/none"))
    r = client.get("/api/puzzle/next")
    assert r.status_code == 503 and "Couldn't connect" in r.json()["detail"]
    h = client.get("/api/health").json()
    assert not h["ok"] and "x@" not in str(h)  # no credentials leaked


def test_health_ok(client):
    h = client.get("/api/health").json()
    assert h["ok"] and h["positions"] == 1 and h["error"] is None


def test_prefixed_database_env_vars(monkeypatch):
    for key in list(os.environ):
        if key.endswith(("DATABASE_URL", "POSTGRES_URL")):
            monkeypatch.delenv(key)
    assert db.postgres_url_from_env() is None
    monkeypatch.setenv("STORAGE_DATABASE_URL_UNPOOLED", "postgres://u:p@direct/db")
    monkeypatch.setenv("STORAGE_DATABASE_URL", "postgres://u:p@pooled/db")
    assert db.postgres_url_from_env() == "postgres://u:p@pooled/db"
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@main/db")
    assert db.postgres_url_from_env() == "postgresql://u:p@main/db"


def test_concurrent_cold_starts_share_one_setup(db_target, monkeypatch):
    """Serverless cold start: several instances initialise one database at once.

    Before setup was serialised this deadlocked on Postgres (concurrent DDL).
    """
    if not db.is_postgres(db_target):
        pytest.skip("the race is specific to Postgres")
    import threading

    monkeypatch.setenv("SEED_DEMO", "1")
    statuses, errors = [], []

    def instance():
        try:
            c = TestClient(create_app(db_target))
            statuses.extend(c.get(p).status_code for p in ("/api/puzzle/next", "/api/health"))
        except Exception as e:  # pragma: no cover - reported below
            errors.append(e)

    threads = [threading.Thread(target=instance) for _ in range(8)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors and statuses == [200] * 16
    assert TestClient(create_app(db_target)).get("/api/stats").json()["positions"] == 50


def test_brand_icons_are_served(client):
    for page in ("/", "/play"):
        html = client.get(page).text
        assert '/static/brand/app-icon-192.png' in html and 'rel="manifest"' in html
    icon = client.get("/static/brand/app-icon-192.png")
    assert icon.status_code == 200 and icon.headers["content-type"] == "image/png"
    assert icon.content[16:24] == (192).to_bytes(4, "big") * 2  # PNG IHDR: 192 x 192
    assert client.get("/favicon.ico").status_code == 200
    m = client.get("/manifest.webmanifest")
    assert m.headers["content-type"].startswith("application/manifest+json")
    assert {"src": "/static/brand/app-icon-192.png", "sizes": "192x192",
            "type": "image/png"} in m.json()["icons"]
    for i in m.json()["icons"]:
        assert client.get(i["src"]).status_code == 200


def test_legal_pages(client, monkeypatch):
    monkeypatch.delenv("CONTACT_EMAIL", raising=False)
    for page in ("/terms", "/privacy"):
        r = client.get(page)
        assert r.status_code == 200 and "{{CONTACT}}" not in r.text and "mailto:" not in r.text
    assert "England and Wales" in client.get("/terms").text
    monkeypatch.setenv("CONTACT_EMAIL", "hello@example.org")
    assert '<a href="mailto:hello@example.org">' in client.get("/privacy").text
    for page in ("/", "/play"):
        assert 'href="/privacy"' in client.get(page).text


def test_fonts_are_self_hosted(client):
    for page in ("/", "/play", "/terms", "/privacy"):
        assert "googleapis" not in client.get(page).text
    css = client.get("/static/fonts/fonts.css").text
    for url in set(re.findall(r"url\((/static/fonts/[^)]+)\)", css)):
        r = client.get(url)
        assert r.status_code == 200 and r.content[:4] == b"wOF2"


def test_delete_my_data(client, db_target):
    p = client.get("/api/puzzle/next").json()
    attempt(client, p, "e2e4")
    client.get("/api/puzzle/next")  # leaves an open issue too
    assert client.get("/api/me").json()["user"]["attempts"] == 1
    r = client.post("/account/delete", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/?deleted=1"
    assert client.get("/api/me").json()["user"] is None
    conn = db.connect(db_target)
    for table in ("users", "sessions", "attempts", "issues", "identities"):
        assert conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"] == 0, table
    assert conn.execute("SELECT attempts FROM positions").fetchone()["attempts"] == 1
    conn.close()
    # Without an account it's a harmless no-op.
    assert TestClient(client.app).post("/account/delete", follow_redirects=False).status_code == 303


def test_sounds_are_served(client):
    assert '/static/sounds.js' in client.get("/play").text
    js = client.get("/static/sounds.js")
    assert js.status_code == 200 and "AudioContext" in js.text


def test_clock_modes_are_rated_and_recorded(client, db_target):
    p = client.get("/api/puzzle/next?clock=10").json()
    assert p["time_limit"] == 10 and p["clock"] == "10"
    r = attempt(client, p, "e2e4", time_used=1.0).json()
    assert r["rated"] and r["time"]["limit"] == 10
    conn = db.connect(db_target)
    assert conn.execute("SELECT clock_mode FROM attempts").fetchone()["clock_mode"] == "10"
    conn.close()
    other = TestClient(client.app)
    p = other.get("/api/puzzle/next?clock=adaptive").json()
    assert p["clock"] == "adaptive" and timemodel.T_MIN <= p["time_limit"] <= timemodel.T_MAX
    p = other.get("/api/puzzle/next?clock=bogus").json()
    assert p["clock"] == "varied"


def test_migration_leaves_busy_tables_alone(db_target):
    """A deploy adds tables while the miner is mid-transaction on positions.

    Setup used to re-run the whole schema script, locking every table, so it
    deadlocked with the miner and the site returned 503 until mining stopped.
    """
    if not db.is_postgres(db_target):
        pytest.skip("Postgres locking")
    import psycopg

    conn = db.connect(db_target)
    conn.close()
    with psycopg.connect(db_target, autocommit=True) as c:  # an older schema: no clubs yet
        c.execute("DROP TABLE club_members, clubs")
    miner = psycopg.connect(db_target)
    miner.execute("""INSERT INTO positions (epd, fen, blunder_uci, blunder_san, blunder_loss, best_win,
                       n_legal, n_ok, source, engine_depth) VALUES ('x', 'x', 'a', 'a', 1, 1, 1, 1, 'x', 1)""")
    miner.execute("UPDATE ingest_runs SET games_seen = games_seen")
    try:
        start = time.monotonic()
        c = TestClient(create_app(db_target))
        assert c.get("/api/clubs").status_code == 200
        assert time.monotonic() - start < 4  # nothing waited on the miner's locks
        assert db.connect(db_target, init=False)._pg_pending() == []
    finally:
        miner.rollback()
        miner.close()


def test_about_page(client):
    html = client.get("/about").text
    assert "How it works" in html and "rating − 3σ" in html and "about.js" in html
    assert 'href="/about"' in client.get("/").text


def test_untimed_clock_never_times_out_and_leaves_gamma_alone(client, monkeypatch):
    p = client.get("/api/puzzle/next?clock=untimed").json()
    assert p["clock"] == "untimed" and p["time_limit"] == timemodel.UNTIMED_SECONDS
    gamma = client.get("/api/model").json()["gamma"]
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() + 600)  # ten minutes' thought
    r = attempt(client, p, "e2e4", time_used=590.0).json()
    assert r["outcome"] == "pass" and not r["time"]["timed_out"] and r["rated"]
    assert r["time"]["scored_at"] == timemodel.UNTIMED_SECONDS  # rated as if it had 2 minutes
    assert r["user"]["after"]["mu"] > r["user"]["before"]["mu"]
    after = client.get("/api/model").json()["gamma"]
    assert (after["mu"], after["n"]) == (gamma["mu"], gamma["n"])  # gamma learns nothing from it


def test_puzzles_say_when_the_king_starts_in_check(client):
    assert client.get("/api/puzzle/next").json()["check"] is False
    assert service.in_check("4k3/8/8/8/8/8/4R3/4K3 b - - 0 1")
    assert not service.in_check("4k3/8/8/8/8/8/3R4/4K3 b - - 0 1")
    assert not service.in_check("not a fen")


def test_static_files_and_footer_numbers_are_cacheable(client):
    r = client.get("/static/app.js")
    assert r.status_code == 200 and "s-maxage" in r.headers["cache-control"]
    assert "s-maxage" in client.get("/api/stats").headers["cache-control"]
    assert "s-maxage" in client.get("/api/model").headers["cache-control"]
    # Pages and personal data aren't.
    assert "s-maxage" not in client.get("/api/me").headers.get("cache-control", "")
    assert "s-maxage" not in client.get("/play").headers.get("cache-control", "")
