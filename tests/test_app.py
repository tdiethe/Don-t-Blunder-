import pytest
from fastapi.testclient import TestClient

from dontblunder import db
from dontblunder.app import create_app

FEN = "rnbqkbnr/pppp1ppp/8/4p3/8/5P2/PPPPP1PP/RNBQKBNR w KQkq - 0 2"


@pytest.fixture
def client(tmp_path):
    path = tmp_path / "t.sqlite3"
    conn = db.connect(path)
    cur = conn.execute(
        """INSERT INTO positions (epd, fen, blunder_uci, blunder_san, blunder_loss, best_win,
               n_legal, n_ok, source, engine_depth) VALUES (?,?,?,?,?,?,?,?,?,?)""",
        (FEN.rsplit(" ", 2)[0], FEN, "g2g4", "g4", 48.0, 48.0, 3, 1, "test", 12),
    )
    conn.executemany(
        "INSERT INTO position_moves (position_id, uci, san, cp, mate, win, loss) VALUES (?,?,?,?,?,?,?)",
        [(cur.lastrowid, "e2e4", "e4", -20, None, 48.0, 0.0),
         (cur.lastrowid, "a2a3", "a3", -100, None, 35.0, 13.0),
         (cur.lastrowid, "g2g4", "g4", None, -1, 0.0, 48.0)],
    )
    conn.commit()
    return TestClient(create_app(path))


def test_puzzle_flow(client):
    p = client.get("/api/puzzle/next").json()
    assert p["fen"] == FEN
    assert sorted(p["legal"]) == ["a2a3", "e2e4", "g2g4"]
    assert "blunder_uci" not in p  # answer isn't leaked before the attempt

    r = client.post(f"/api/puzzle/{p['id']}/attempt", json={"uci": "e2e4"}).json()
    assert r["outcome"] == "pass" and r["classification"] == "best" and r["rated"]
    assert r["user"]["after"]["mu"] > r["user"]["before"]["mu"]
    assert r["puzzle"]["after"]["mu"] < r["puzzle"]["before"]["mu"]
    assert r["game"]["blunder_san"] == "g4"
    assert [m["uci"] for m in r["moves"]] == ["e2e4", "a2a3", "g2g4"]

    me = client.get("/api/me").json()
    assert me["attempts"] == 1 and me["passes"] == 1

    again = client.post(f"/api/puzzle/{p['id']}/attempt", json={"uci": "g2g4"}).json()
    assert again["outcome"] == "fail" and not again["rated"]
    assert client.get("/api/me").json()["attempts"] == 1


def test_fail_and_partial(client):
    pid = client.get("/api/puzzle/next").json()["id"]
    r = client.post(f"/api/puzzle/{pid}/attempt", json={"uci": "g2g4"}).json()
    assert r["outcome"] == "fail"
    assert r["user"]["after"]["mu"] < r["user"]["before"]["mu"]

    other = TestClient(client.app)  # a fresh user (no cookie)
    r = other.post(f"/api/puzzle/{pid}/attempt", json={"uci": "a2a3"}).json()
    assert r["outcome"] == "partial" and r["classification"] == "inaccuracy"


def test_errors(client):
    pid = client.get("/api/puzzle/next").json()["id"]
    assert client.post(f"/api/puzzle/{pid}/attempt", json={"uci": "e2e5"}).status_code == 400
    assert client.post("/api/puzzle/999/attempt", json={"uci": "e2e4"}).status_code == 404


def test_index_served(client):
    assert "Don't Blunder" in client.get("/").text
