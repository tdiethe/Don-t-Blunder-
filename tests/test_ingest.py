import io

import chess
import pytest

from dontblunder import db
from dontblunder.engine import Engine, MoveEval
from dontblunder.ingest import (
    Candidate,
    IngestOptions,
    find_candidates,
    ingest_games,
    iter_game_texts,
    iter_games,
    store_position,
)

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
    assert conn.execute("SELECT COUNT(*) AS n FROM position_moves").fetchone()["n"] == 3
    assert store_position(conn, _cand(), _moves(48.2), opts) is None
    assert conn.execute("SELECT occurrences FROM positions").fetchone()["occurrences"] == 2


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
