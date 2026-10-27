"""Move verification, and re-verifying puzzles mined without it.

The position is real (puzzle 35324 on the live site): White to move, the game
went 26. g5?? but Ba3 is fine. Its stored analysis rated Kg2 at 74% win chance
(really about 50%), which turned Ba3 and most other moves into "mistakes".
"""

import chess
import chess.engine
import pytest

from dontblunder import db, service
from dontblunder.engine import Engine
from dontblunder.grading import win_percent
from dontblunder.recheck import recheck

from .conftest import needs_stockfish

FEN = "5rk1/1p4pp/4pp2/p2p4/3P2P1/1P3N2/PBr2P1P/1R4K1 w - - 1 26"


@needs_stockfish
def test_ba3_is_safe():
    with Engine() as e:
        moves = {m.san: m for m in e.evaluate_all_moves(chess.Board(FEN), 12)}
    assert moves["Ba3"].loss < 10  # Safe
    assert moves["g5"].loss >= 30  # the game move: a real blunder


@needs_stockfish
def test_verification_corrects_an_overrated_line():
    board = chess.Board(FEN)
    kg2 = board.parse_san("Kg2")
    with Engine() as e:
        scores = {m: chess.engine.Cp(0) for m in board.legal_moves}
        scores[kg2] = chess.engine.Cp(290)  # what the stored analysis said (~74%)
        e._verify_top(board, scores, 3, 14)
    assert win_percent(cp=scores[kg2].score()) < 62


def add_bad_puzzle(conn, game_move):
    """Puzzle 35324 as stored: Kg2 74%, Ba3 51% (loss 23: a 'mistake')."""
    board = chess.Board(FEN)
    pid = conn.execute(
        """INSERT INTO positions (epd, fen, blunder_uci, blunder_san, blunder_loss, best_win, n_legal, n_ok,
               source, engine_depth) VALUES (?,?,?,?,?,?,?,?,?,?) RETURNING id""",
        (board.epd(), FEN, game_move, "g5", 57.0, 74.0, board.legal_moves.count(), 1, "lichess", 12),
    ).fetchone()["id"]
    rows = []
    for m in board.legal_moves:
        san = board.san(m)
        win = {"Kg2": 74.0, "Ba3": 51.0, "g5": 17.0}.get(san, 40.0)
        rows.append((pid, m.uci(), san, 0, None, win, round(74.0 - win, 2)))
    conn.executemany("INSERT INTO position_moves (position_id, uci, san, cp, mate, win, loss) VALUES (?,?,?,?,?,?,?)", rows)
    conn.commit()
    return pid


@needs_stockfish
def test_recheck_fixes_the_puzzle_and_regrades_attempts(db_target):
    from dontblunder import accounts

    conn = db.connect(db_target)
    pid = add_bad_puzzle(conn, "g4g5")
    user = accounts.new_user(conn)
    # A player played Ba3 and was told it was a mistake (a fail).
    conn.execute(
        """INSERT INTO attempts (user_id, position_id, uci, loss, outcome, rated, user_mu_before, user_sigma_before,
               user_mu_after, user_sigma_after, pos_mu_before, pos_sigma_before, pos_mu_after, pos_sigma_after,
               time_limit, time_used, clock_mode)
           VALUES (?,?,?,?,?,1,25,8.33,22,7,25,8.33,28,7,33,5.6,'varied')""",
        (user["id"], pid, "b2a3", 23.0, "fail"))
    conn.execute("UPDATE users SET attempts = 1 WHERE id = ?", (user["id"],))
    conn.execute("UPDATE positions SET attempts = 1 WHERE id = ?", (pid,))
    conn.commit()

    stats = recheck(conn, minutes=5)
    assert stats.checked == 1 and stats.changed == 1 and stats.regraded == 1 and stats.disabled == 0
    pos = conn.execute("SELECT * FROM positions WHERE id = ?", (pid,)).fetchone()
    assert pos["verified"] == 1 and pos["disabled"] == 0 and pos["n_ok"] >= 3
    ba3 = conn.execute("SELECT loss FROM position_moves WHERE position_id = ? AND uci = 'b2a3'", (pid,)).fetchone()
    assert ba3["loss"] < 10
    attempt = conn.execute("SELECT outcome, loss FROM attempts").fetchone()
    assert attempt["outcome"] == "pass" and attempt["loss"] < 10

    # Ratings and pass counts follow once recomputed.
    service.rerate(conn)
    assert conn.execute("SELECT passes, mu FROM users WHERE id = ?", (user["id"],)).fetchone()["passes"] == 1
    assert conn.execute("SELECT mu FROM users WHERE id = ?", (user["id"],)).fetchone()["mu"] > 25
    assert recheck(conn, minutes=5).checked == 0  # nothing left to do
    conn.close()


@needs_stockfish
def test_recheck_takes_out_puzzles_that_were_not_blunders(db_target):
    conn = db.connect(db_target)
    pid = add_bad_puzzle(conn, "b2a3")  # pretend the game move was Ba3: not a blunder
    stats = recheck(conn, minutes=5)
    assert stats.disabled == 1
    assert conn.execute("SELECT disabled FROM positions WHERE id = ?", (pid,)).fetchone()["disabled"] == 1
    log = conn.execute("SELECT admin_id, action, target FROM admin_log").fetchone()
    assert (log["action"], log["target"]) == ("disable_puzzle", f"puzzle:{pid}")
    conn.close()
