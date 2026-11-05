import io
import json

import chess
import pytest

from dontblunder import db
from dontblunder.engine import Engine, MoveEval
from dontblunder.ingest import (
    Candidate,
    IngestOptions,
    find_candidates,
    ingest_games,
    ingest_texts,
    iter_game_texts,
    iter_games,
    open_text,
    prefilter,
    reached_positions,
    store_position,
)

from dontblunder.puzzles_json import DEMO_PUZZLES

from .conftest import needs_stockfish

# Black's 2...g5?? allows Qh4#; evals in lichess' comment format.
FOOLS_MATE = """[Event "Rated Blitz game"]
[Site "https://lichess.org/abcdefgh"]
[White "alice"]
[Black "bob"]
[WhiteElo "1500"]
[BlackElo "1420"]
[Result "0-1"]
[TimeControl "180+0"]

1. f3 { [%eval -0.4] [%clk 0:03:00] } 1... e5 { [%eval -0.3] [%clk 0:03:00] }
2. g4?? { [%eval #-1] [%clk 0:02:58] } 2... Qh4# { [%clk 0:02:57] } 0-1

[Event "No evals"]
[White "carol"]
[Black "dave"]
[Result "*"]

1. e4 e5 *
"""


def games(**kw):
    return list(iter_games(iter_game_texts(io.StringIO(FOOLS_MATE)), **kw))


def test_split_and_filter_games():
    assert len(games()) == 2
    assert len(games(require_evals=True)) == 1


def test_find_candidates_from_evals():
    cands = find_candidates(games()[0], IngestOptions())
    assert len(cands) == 1
    c = cands[0]
    assert c.move.uci() == "g2g4"
    assert c.mover_elo == 1500
    assert c.clock == 178
    assert c.board.turn == chess.WHITE
    assert (c.prev_uci, c.prev_san) == ("e7e5", "e5")  # the move that led to the position


def test_no_evals_and_no_engine_yields_nothing():
    assert find_candidates(games()[1], IngestOptions()) == []


def _cand():
    return find_candidates(games()[0], IngestOptions())[0]


def _moves(blunder_loss):
    return [
        MoveEval("e2e4", "e4", -20, None, 48.2, 0.0),
        MoveEval("d2d4", "d4", -30, None, 47.2, 1.0),
        MoveEval("g2g4", "g4", None, -1, 0.0, blunder_loss),
    ]


def test_store_position_and_dedupe(db_target):
    conn = db.connect(db_target)
    opts = IngestOptions(depth=12, source="lichess")
    pid = store_position(conn, _cand(), _moves(48.2), opts)
    row = conn.execute("SELECT * FROM positions WHERE id = ?", (pid,)).fetchone()
    assert row["blunder_san"] == "g4"
    assert row["n_ok"] == 2
    assert row["game_url"] == "https://lichess.org/abcdefgh"
    assert (row["prev_uci"], row["prev_san"]) == ("e7e5", "e5")
    assert conn.execute("SELECT COUNT(*) AS n FROM position_moves").fetchone()["n"] == 3
    assert store_position(conn, _cand(), _moves(48.2), opts) is None
    assert conn.execute("SELECT occurrences FROM positions").fetchone()["occurrences"] == 2


def test_repeat_blunders_and_reaches_are_counted(db_target):
    """Mining with reach tracking: each repeat blunder is counted with its
    player's rating; reaches are added by ingest_texts (seen_games)."""
    import dataclasses

    conn = db.connect(db_target)
    opts = dataclasses.replace(IngestOptions(depth=12, source="lichess"), track_reached=True)
    pid = store_position(conn, _cand(), _moves(48.2), opts)
    row = conn.execute("SELECT * FROM positions WHERE id = ?", (pid,)).fetchone()
    assert (row["seen_games"], row["seen_blunders"], row["blunder_elo_n"]) == (1, 1, 0)
    again = dataclasses.replace(_cand(), mover_elo=1900)
    assert store_position(conn, again, _moves(48.2), opts) is None
    row = conn.execute("SELECT * FROM positions WHERE id = ?", (pid,)).fetchone()
    assert (row["occurrences"], row["seen_blunders"]) == (2, 2)
    assert (row["blunder_elo_sum"], row["blunder_elo_n"]) == (1900, 1)
    # Without tracking (e.g. a player's own imported games), reaches aren't known,
    # so blunders aren't counted towards the rate either.
    store_position(conn, again, _moves(48.2), IngestOptions())
    row = conn.execute("SELECT * FROM positions WHERE id = ?", (pid,)).fetchone()
    assert (row["occurrences"], row["seen_blunders"]) == (3, 2)


def test_reached_positions_apply_the_player_filters():
    game = games()[0]
    seen = reached_positions(game, IngestOptions())
    assert _cand().board.epd() in seen
    assert chess.Board().epd() in seen  # the start (1. f3 was played from it)
    assert len(seen) == 4  # four moves, four positions before them
    # White (1500) is filtered out by a minimum rating; black (1420) too.
    assert reached_positions(game, IngestOptions(min_elo=1600)) == set()
    only_white = reached_positions(game, IngestOptions(min_elo=1450))
    assert _cand().board.epd() in only_white and len(only_white) == 2


def test_store_rejects_if_deep_analysis_disagrees():
    conn = db.connect(":memory:")
    assert store_position(conn, _cand(), _moves(15.0), IngestOptions()) is None


@needs_stockfish
def test_engine_evaluates_every_move():
    board = chess.Board("r1bqkb1r/pppp1ppp/2n2n2/4p2Q/2B1P3/8/PPPP1PPP/RNB1K1NR w KQkq - 4 4")
    with Engine() as engine:
        moves = engine.evaluate_all_moves(board, depth=8)
    assert {m.uci for m in moves} == {m.uci() for m in board.legal_moves}
    assert moves[0].san == "Qxf7#"
    assert moves[0].mate == 1 and moves[0].loss == 0
    assert all(m.loss >= 0 for m in moves)


@needs_stockfish
def test_end_to_end_ingest_with_engine(db_target):
    conn = db.connect(db_target)
    with Engine() as engine:
        n = ingest_games(conn, games(), engine, IngestOptions(depth=8), log=lambda *_: None)
    assert n == 1
    row = conn.execute("SELECT * FROM positions").fetchone()
    assert row["blunder_uci"] == "g2g4" and row["mover_elo"] == 1500


# Black's 3...Nf6?? allows Qxf7#.
SCHOLARS = """[Event "Rated Rapid game"]
[Site "https://lichess.org/scholars1"]
[White "carol"]
[Black "dave"]
[WhiteElo "1600"]
[BlackElo "1550"]
[TimeControl "600+0"]
[Result "1-0"]

1. e4 { [%eval 0.3] } 1... e5 { [%eval 0.3] } 2. Bc4 { [%eval 0.2] } 2... Nc6 { [%eval 0.3] }
3. Qh5 { [%eval 0.0] } 3... Nf6?? { [%eval #1] } 4. Qxf7# 1-0
"""
BULLET = FOOLS_MATE.split("\n\n[Event")[0].replace('[TimeControl "180+0"]', '[TimeControl "60+0"]')


def test_prefilter():
    g = FOOLS_MATE.split("\n\n[Event")[0]
    assert prefilter(g, IngestOptions())
    assert prefilter(g, IngestOptions(require_evals=True, min_base_time=180, min_elo=1450))
    assert not prefilter(g, IngestOptions(min_elo=1600))  # both players below
    assert not prefilter(BULLET, IngestOptions(min_base_time=180))
    assert not prefilter(g.replace("[Result", '[Variant "Atomic"]\n[Result'), IngestOptions())
    assert not prefilter("[Event \"x\"]\n\n1. e4 e5 *\n", IngestOptions(require_evals=True))


def _texts():
    return list(iter_game_texts(io.StringIO(FOOLS_MATE + "\n" + SCHOLARS + "\n" + BULLET + "\n")))


@needs_stockfish
def test_parallel_ingest_resumes_from_checkpoint(db_target):
    conn = db.connect(db_target)
    opts = IngestOptions(depth=8, min_base_time=180)
    quiet = dict(workers=2, log=lambda *_: None, checkpoint="games.pgn")

    first = ingest_texts(conn, _texts(), opts, limit=1, **quiet)
    assert first.added == 1
    run = conn.execute("SELECT * FROM ingest_runs").fetchone()
    assert run["games_seen"] == 1 and run["puzzles_added"] == 1 and not run["finished"]

    second = ingest_texts(conn, _texts(), opts, **quiet)
    assert second.games_read == 3  # the first game was skipped, not re-read
    assert second.added == 1  # scholar's mate; the bullet game is filtered out
    run = conn.execute("SELECT * FROM ingest_runs").fetchone()
    assert run["finished"] and run["games_seen"] == 4 and run["puzzles_added"] == 2

    blunders = {r["blunder_san"] for r in conn.execute("SELECT blunder_san FROM positions")}
    assert blunders == {"g4", "Nf6"}
    occ = conn.execute("SELECT SUM(occurrences) AS n FROM positions").fetchone()["n"]
    assert occ == 2  # nothing double-counted across the resume

    assert ingest_texts(conn, _texts(), opts, **quiet).games_read == 0  # finished: skipped


# Reaches the position of FOOLS_MATE's blunder (after 1. f3 e5), but doesn't blunder.
SAFE_AFTER_F3 = """[Event "Rated Blitz game"]
[White "erin"]
[Black "fred"]
[WhiteElo "1600"]
[BlackElo "1600"]
[Result "*"]
[TimeControl "180+0"]

1. f3 { [%eval -0.4] [%clk 0:03:00] } 1... e5 { [%eval -0.3] [%clk 0:03:00] }
2. e4 { [%eval -0.4] [%clk 0:02:58] } 2... Nc6 { [%eval -0.3] [%clk 0:02:57] } *
"""


@needs_stockfish
def test_mining_counts_games_reaching_a_puzzle(db_target):
    conn = db.connect(db_target)
    quiet = dict(workers=1, log=lambda *_: None)
    texts = lambda pgn: list(iter_game_texts(io.StringIO(pgn)))  # noqa: E731
    ingest_texts(conn, texts(FOOLS_MATE), IngestOptions(depth=8), checkpoint="a", **quiet)
    row = conn.execute("SELECT * FROM positions WHERE blunder_san = 'g4'").fetchone()
    assert (row["seen_games"], row["seen_blunders"]) == (1, 1)
    # Another game blunders there, and one gets there and doesn't.
    ingest_texts(conn, texts(FOOLS_MATE + "\n" + SAFE_AFTER_F3), IngestOptions(depth=8), checkpoint="b", **quiet)
    row = conn.execute("SELECT * FROM positions WHERE blunder_san = 'g4'").fetchone()
    assert (row["seen_games"], row["seen_blunders"], row["occurrences"]) == (3, 2, 2)
    assert (row["blunder_elo_sum"], row["blunder_elo_n"]) == (1500, 1)


@needs_stockfish
def test_ingest_streams_a_compressed_url(tmp_path, db_target):
    import functools
    import http.server
    import threading

    zstandard = pytest.importorskip("zstandard")
    (tmp_path / "games.pgn.zst").write_bytes(
        zstandard.ZstdCompressor().compress((FOOLS_MATE + "\n" + SCHOLARS).encode())
    )
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    handler.log_message = lambda *a: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_port}/games.pgn.zst"
        conn = db.connect(db_target)
        with open_text(url) as fh:
            stats = ingest_texts(conn, iter_game_texts(fh), IngestOptions(depth=8), workers=1,
                                 checkpoint=url, log=lambda *_: None)
        assert stats.added == 2
        assert conn.execute("SELECT finished FROM ingest_runs").fetchone()["finished"]
    finally:
        server.shutdown()


def test_delete_source_removes_puzzles_and_their_attempts(db_target):
    from fastapi.testclient import TestClient

    from dontblunder.app import create_app
    from dontblunder.puzzles_json import delete_source, load_puzzles

    conn = db.connect(db_target)
    demo = json.loads(DEMO_PUZZLES.read_text())[:3]
    load_puzzles(conn, demo)
    store_position(conn, _cand(), _moves(48.2), IngestOptions(source="lichess"))
    conn.commit()
    client = TestClient(create_app(db_target))
    for _ in range(4):  # play everything, so attempts reference demo puzzles
        p = client.get("/api/puzzle/next").json()
        client.post(f"/api/puzzle/{p['id']}/attempt", json={"ticket": p["ticket"], "uci": p["legal"][0]})
    assert delete_source(conn, "demo") == 3
    rows = conn.execute("SELECT source FROM positions").fetchall()
    assert [r["source"] for r in rows] == ["lichess"]
    assert conn.execute("SELECT COUNT(*) AS n FROM attempts").fetchone()["n"] == 1
    assert client.get("/api/me").json()["user"]["attempts"] == 4  # ratings history is kept
