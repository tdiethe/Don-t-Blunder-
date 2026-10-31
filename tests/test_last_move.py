"""The opponent's last move is shown on the board: without it, en passant is invisible."""

import chess
from fastapi.testclient import TestClient

from dontblunder import db
from dontblunder.app import create_app
from dontblunder.service import last_move


def fen_after(*sans):
    b = chess.Board()
    for s in sans:
        b.push_san(s)
    return b.fen()


def test_derived_from_the_en_passant_square():
    # Black's ...d5 lets White's e5 pawn take en passant: the FEN names d6.
    assert last_move({"fen": fen_after("e4", "a6", "e5", "d5")}) == {"uci": "d7d5", "san": "d5"}
    # White's d4 next to Black's e4 pawn: ...exd3 e.p. is possible, FEN names d3.
    assert last_move({"fen": fen_after("a3", "e5", "a4", "e4", "d4")}) == {"uci": "d2d4", "san": "d4"}
    # No en passant possible (python-chess only writes the square when it is): nothing to show.
    assert last_move({"fen": fen_after("e4", "a6")}) is None


def test_recorded_move_wins():
    pos = {"fen": fen_after("e4", "a6", "e5", "d5"), "prev_uci": "d7d5", "prev_san": "d5"}
    assert last_move(pos) == {"uci": "d7d5", "san": "d5"}
    assert last_move({"fen": chess.STARTING_FEN, "prev_uci": "g1f3", "prev_san": "Nf3"})["san"] == "Nf3"


def test_puzzles_carry_the_last_move(tmp_path):
    target = str(tmp_path / "t.sqlite3")
    conn = db.connect(target)
    fen = fen_after("e4", "a6", "e5", "d5")
    board = chess.Board(fen)
    pid = conn.execute(
        """INSERT INTO positions (epd, fen, blunder_uci, blunder_san, blunder_loss, best_win, n_legal, n_ok,
               source, engine_depth) VALUES (?,?,?,?,?,?,?,?,?,?) RETURNING id""",
        (board.epd(), fen, "a2a3", "a3", 40.0, 70.0, board.legal_moves.count(), 1, "test", 12)).fetchone()["id"]
    conn.executemany("INSERT INTO position_moves (position_id, uci, san, cp, mate, win, loss) VALUES (?,?,?,?,?,?,?)",
                     [(pid, m.uci(), board.san(m), 0, None, 50.0, 0.0 if m.uci() == "e5d6" else 40.0)
                      for m in board.legal_moves])
    conn.commit()
    c = TestClient(create_app(target))
    p = c.get("/api/puzzle/next").json()
    assert p["last_move"] == {"uci": "d7d5", "san": "d5"}
    assert "e5d6" in p["legal"]  # and en passant is one of the legal moves
    run = c.post("/api/storm/start").json()
    assert run["puzzle"]["last_move"]["uci"] == "d7d5"
    conn.close()
