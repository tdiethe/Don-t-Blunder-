import io
import json
import urllib.error

import pytest
from fastapi.testclient import TestClient

from dontblunder import accounts, db, imports
from dontblunder.app import create_app
from dontblunder.auth import Profile

from .conftest import needs_stockfish
from .test_ingest import FOOLS_MATE, SCHOLARS

OTHER_FEN = "4k3/8/8/8/8/8/4P3/4K3 w - - 0 1"  # not in the imported games
QUIET = lambda *a, **k: None  # noqa: E731


def add_other_puzzle(conn):
    pid = conn.execute(
        """INSERT INTO positions (epd, fen, blunder_uci, blunder_san, blunder_loss, best_win,
               n_legal, n_ok, source, engine_depth) VALUES (?,?,?,?,?,?,?,?,?,?) RETURNING id""",
        (OTHER_FEN.rsplit(" ", 2)[0], OTHER_FEN, "e1d1", "Kd1", 40.0, 90.0, 2, 1, "test", 12),
    ).fetchone()["id"]
    conn.executemany(
        "INSERT INTO position_moves (position_id, uci, san, cp, mate, win, loss) VALUES (?,?,?,?,?,?,?)",
        [(pid, "e2e4", "e4", 500, None, 90.0, 0.0), (pid, "e1d1", "Kd1", 0, None, 50.0, 40.0)],
    )
    conn.commit()
    return pid


@pytest.fixture
def setup(db_target, monkeypatch):
    """An app with one ordinary puzzle and a player signed in with Lichess as alice."""
    monkeypatch.delenv("GITHUB_DISPATCH_TOKEN", raising=False)
    conn = db.connect(db_target)
    add_other_puzzle(conn)
    user_id = accounts.sign_in(conn, "lichess", Profile("alice-id", "alice", 1500), None)
    token = accounts.start_session(conn, user_id)
    client = TestClient(create_app(db_target))
    client.cookies.set("dbs", token, domain="testserver.local")
    return client, conn, user_id


def start(client, **kw):
    body = {"provider": "lichess", "username": "alice", "max_games": 25, "agree": True, **kw}
    return client.post("/api/imports", json=body)


def test_request_validation(setup):
    client, conn, user_id = setup
    assert start(client, agree=False).status_code == 400
    assert start(client, provider="fide").status_code == 400
    assert start(client, username="../../etc").status_code == 400
    assert start(client, max_games=5000).status_code == 400
    r = start(client)
    assert r.status_code == 200 and r.json()["import"]["status"] == "queued"
    assert not r.json()["started"]  # no GitHub token configured
    again = start(client)
    assert again.status_code == 400 and "in progress" in again.json()["detail"]
    listed = client.get("/api/imports").json()
    assert listed["signed_in"] and listed["suggested"] == [{"provider": "lichess", "username": "alice"}]
    assert [i["status"] for i in listed["imports"]] == ["queued"]


def test_guests_must_sign_in(setup):
    client, conn, _ = setup
    guest = TestClient(client.app)
    assert start(guest).status_code == 403
    assert guest.get("/api/imports").json()["signed_in"] is False


def test_daily_limit(setup):
    _, conn, user_id = setup
    for i in range(imports.DAILY_LIMIT):
        imports.request_import(conn, user_id, "lichess", "alice", 25, now=1000.0 + i)
        conn.execute("UPDATE imports SET status = 'done'")
        conn.commit()
    with pytest.raises(imports.ImportRejected, match="tomorrow"):
        imports.request_import(conn, user_id, "lichess", "alice", 25, now=2000.0)
    imports.request_import(conn, user_id, "lichess", "alice", 25, now=1000.0 + 86400 + 10)


def test_claim_takes_each_import_once_and_requeues_abandoned_ones(setup):
    _, conn, user_id = setup
    imports.request_import(conn, user_id, "lichess", "alice", 25, now=100.0)
    first = imports.claim_next(conn, now=200.0)
    assert first["status"] == "running"
    assert imports.claim_next(conn, now=300.0) is None
    again = imports.claim_next(conn, now=200.0 + imports.STALE_AFTER + 1)  # the job died
    assert again["id"] == first["id"]


def test_unknown_player_fails_with_a_message(setup):
    client, conn, _ = setup
    start(client, username="nobody_here")

    def fetcher(provider, username, n):
        raise urllib.error.HTTPError("u", 404, "Not Found", {}, io.BytesIO())

    imports.process_imports(conn, fetcher=fetcher, log=QUIET)
    (i,) = client.get("/api/imports").json()["imports"]
    assert i["status"] == "failed" and "No Lichess player called nobody_here" in i["error"]


@needs_stockfish
def test_import_links_puzzles_and_your_games_pool(setup):
    client, conn, user_id = setup
    me = client.get("/api/me").json()["user"]
    assert me["your_puzzles"] == 0  # the switch stays hidden

    # Only the user's own pool is empty: asking for it falls back with a 404.
    assert client.get("/api/puzzle/next?pool=mine").status_code == 404

    start(client)
    fools = FOOLS_MATE.split("\n\n[Event")[0]  # alice blunders 2. g4??
    fetched = []

    def fetcher(provider, username, n):
        fetched.append((provider, username, n))
        return [fools, SCHOLARS]  # dave (alice's "opponent" here) blunders 3...Nf6??

    assert imports.process_imports(conn, fetcher=fetcher, log=QUIET, workers=1) == 1
    assert fetched == [("lichess", "alice", 25)]
    (i,) = client.get("/api/imports").json()["imports"]
    assert i["status"] == "done" and i["games"] == 2 and i["puzzles"] == 2
    links = {r["blunder_san"]: r["own_move"] for r in conn.execute(
        """SELECT p.blunder_san, up.own_move FROM user_positions up
           JOIN positions p ON p.id = up.position_id WHERE up.user_id = ?""", (user_id,))}
    assert links == {"g4": 1, "Nf6": 0}
    assert {r["source"] for r in conn.execute(
        "SELECT source FROM positions WHERE id IN (SELECT position_id FROM user_positions)")} \
        == {"import:lichess"}
    assert client.get("/api/me").json()["user"]["your_puzzles"] == 2

    # "Your games" serves only those two, then replays them.
    seen = set()
    for _ in range(2):
        p = client.get("/api/puzzle/next?pool=mine").json()
        assert p["from_your_games"]
        seen.add(p["your_blunder"])
        r = client.post(f"/api/puzzle/{p['id']}/attempt",
                        json={"ticket": p["ticket"], "uci": p["legal"][0]}).json()
        assert r["game"]["from_your_games"]
    assert seen == {True, False}
    replay = client.get("/api/puzzle/next?pool=mine").json()
    assert replay["from_your_games"]
    # Everyone's games still includes the ordinary puzzle.
    assert client.get("/api/stats").json()["positions"] == 3

    # Importing the same games again links nothing new.
    imports.request_import(conn, user_id, "lichess", "alice", 25, now=10**10)
    imports.process_imports(conn, fetcher=fetcher, log=QUIET, workers=1)
    assert client.get("/api/imports").json()["imports"][0]["puzzles"] == 0

    # Deleting your data removes the imports and links, not the shared puzzles.
    client.post("/account/delete")
    for table in ("imports", "user_positions"):
        assert conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"] == 0
    assert conn.execute("SELECT COUNT(*) AS n FROM positions").fetchone()["n"] == 3


def test_dispatch_worker():
    calls = []

    class Resp:
        status = 204

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def opener(req, timeout):
        calls.append(req)
        return Resp()

    assert not imports.dispatch_worker({}, opener)
    env = {"GITHUB_DISPATCH_TOKEN": "tok", "GITHUB_REPOSITORY": "me/repo"}
    assert imports.dispatch_worker(env, opener)
    (req,) = calls
    assert req.full_url == "https://api.github.com/repos/me/repo/actions/workflows/import-games.yml/dispatches"
    assert req.get_header("Authorization") == "Bearer tok"
    assert json.loads(req.data) == {"ref": "main"}

    def failing(req, timeout):
        raise urllib.error.URLError("down")

    assert not imports.dispatch_worker(env, failing)  # never raises
