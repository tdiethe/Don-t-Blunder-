"""Stockfish wrapper: evaluate *every* legal move in a position."""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass

import chess
import chess.engine

from .grading import win_percent


def find_stockfish() -> str:
    path = os.environ.get("STOCKFISH_PATH") or shutil.which("stockfish")
    if not path and os.path.exists("/usr/games/stockfish"):
        path = "/usr/games/stockfish"
    if not path:
        raise RuntimeError("Stockfish not found: install it or set STOCKFISH_PATH")
    return path


VERIFY_TOP = 3  # moves re-searched individually after the MultiPV pass
VERIFY_EXTRA_DEPTH = 4
MAX_VERIFIED = 8


@dataclass(frozen=True)
class MoveEval:
    uci: str
    san: str
    cp: int | None  # from the mover's point of view
    mate: int | None
    win: float  # mover's win% after this move
    loss: float = 0.0  # win% lost vs the best move


def _split(score: chess.engine.Score) -> tuple[int | None, int | None]:
    if score == chess.engine.MateGiven:
        return None, 1
    if score.is_mate():
        return None, score.mate()
    return score.score(), None


class Engine:
    def __init__(self, path: str | None = None, threads: int = 1, hash_mb: int = 128,
                 own_process_group: bool = False):
        # own_process_group: Ctrl-C in the terminal doesn't reach the engine,
        # leaving shutdown to the program.
        self._engine = chess.engine.SimpleEngine.popen_uci(
            path or find_stockfish(), setpgrp=own_process_group
        )
        self._engine.configure({"Threads": threads, "Hash": hash_mb})

    def close(self) -> None:
        try:
            self._engine.quit()
        except chess.engine.EngineTerminatedError:
            pass
        finally:
            self._engine.close()  # also stops python-chess' background event-loop thread

    def __enter__(self) -> "Engine":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def evaluate(self, board: chess.Board, depth: int, fresh: bool = False) -> chess.engine.PovScore:
        """Single-PV evaluation of the position (used for quick scanning).
        ``fresh`` clears the engine's hash first (a new "game")."""
        info = self._engine.analyse(board, chess.engine.Limit(depth=depth),
                                    game=object() if fresh else None)
        return info["score"]

    def evaluate_all_moves(self, board: chess.Board, depth: int, verify: int = VERIFY_TOP,
                           verify_depth: int | None = None) -> list[MoveEval]:
        """Evaluate every legal move, best first, with win% loss filled in.

        One MultiPV search scores every move cheaply, but at low depth a single
        line can come out badly overrated, and every other move is graded
        against the best one: one inflated line turns safe moves into
        "mistakes". So the top ``verify`` moves are re-searched one at a time,
        deeper, on a clean hash, until the best move is a verified one.
        """
        mover = board.turn
        legal = list(board.legal_moves)
        if not legal:
            return []
        infos = self._engine.analyse(
            board, chess.engine.Limit(depth=depth), multipv=len(legal),
            game=object(),  # a new game: no hash left over from earlier positions
        )
        scores: dict[chess.Move, chess.engine.Score] = {}
        for info in infos:
            if "pv" in info and info["pv"]:
                scores[info["pv"][0]] = info["score"].pov(mover)
        # MultiPV can occasionally drop lines; evaluate any stragglers directly.
        for move in legal:
            if move not in scores:
                board.push(move)
                try:
                    if board.is_game_over():
                        outcome = board.outcome()
                        if outcome and outcome.winner == mover:
                            scores[move] = chess.engine.Mate(1)  # this move mates
                        else:
                            scores[move] = chess.engine.Cp(0)
                    else:
                        scores[move] = self.evaluate(board, depth).pov(mover)
                finally:
                    board.pop()
        if verify:
            self._verify_top(board, scores, verify, verify_depth or depth + VERIFY_EXTRA_DEPTH)
        return rank_moves(board, scores)

    def _verify_top(self, board: chess.Board, scores: dict, k: int, depth: int) -> None:
        mover = board.turn
        checked: set[chess.Move] = set()

        def ranked() -> list[chess.Move]:
            return sorted(scores, key=lambda m: -win_percent(*_split(scores[m])))

        while True:
            todo = [m for m in ranked()[:k] if m not in checked]
            if not todo or len(checked) >= MAX_VERIFIED:
                return
            for move in todo:
                checked.add(move)
                board.push(move)
                try:
                    if not board.is_game_over():
                        scores[move] = self.evaluate(board, depth, fresh=True).pov(mover)
                finally:
                    board.pop()
            if ranked()[0] in checked:  # the reference move has been confirmed
                return


def rank_moves(board: chess.Board, scores: dict[chess.Move, chess.engine.Score]) -> list[MoveEval]:
    evals = []
    for move, score in scores.items():
        cp, mate = _split(score)
        evals.append(
            MoveEval(move.uci(), board.san(move), cp, mate, win_percent(cp=cp, mate=mate))
        )
    best = max(e.win for e in evals)
    ranked = [
        MoveEval(e.uci, e.san, e.cp, e.mate, e.win, round(best - e.win, 2)) for e in evals
    ]
    # Sort by win%, then by raw score to order e.g. several winning moves sensibly.
    def key(e: MoveEval) -> tuple[float, float]:
        raw = e.cp if e.cp is not None else (100_000 - e.mate if e.mate > 0 else -100_000 - e.mate)
        return (-e.win, -raw)

    ranked.sort(key=key)
    return ranked
