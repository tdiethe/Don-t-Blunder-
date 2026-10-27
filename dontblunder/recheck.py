"""Re-verify puzzles mined before move verification existed.

Puzzles used to be graded from a single MultiPV search at depth 12, where one
overrated line could make the "best" move look far better than it is, and so
make safe moves look like mistakes. ``recheck`` re-evaluates each puzzle with
the verified analysis (``Engine.evaluate_all_moves``), most-played first:

* every move's evaluation, win% and loss are rewritten;
* a puzzle whose game move turns out not to be a blunder is taken out of play;
* past attempts on it are regraded, so a later ``rerate`` (Admin → Model →
  Recompute all ratings) rebuilds ratings from the corrected results.

Progress is the ``positions.verified`` flag, so runs can stop and resume.
"""

from __future__ import annotations

import multiprocessing
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass

import chess

from .db import Connection
from .engine import Engine, MoveEval
from .grading import DEFAULT_THRESHOLDS, Outcome, classify, outcome_for

BATCH = 50
SYSTEM_ADMIN = "system:recheck"  # admin_log entries made by this job

_worker: dict = {}


@dataclass
class RecheckStats:
    checked: int = 0
    changed: int = 0  # puzzles where some move's pass/fail verdict flipped
    flips: int = 0  # moves whose verdict flipped
    disabled: int = 0  # game move no longer a blunder: taken out of play
    regraded: int = 0  # past attempts whose outcome changed
    out_of_time: bool = False


def _init(engine_path: str | None, threads: int, hash_mb: int) -> None:
    import signal
    import threading

    signal.signal(signal.SIGINT, signal.SIG_IGN)
    engine = Engine(engine_path, threads=threads, hash_mb=hash_mb, own_process_group=True)
    _worker["engine"] = engine
    threading._register_atexit(engine.close)


def _evaluate(fen: str, depth: int) -> list[MoveEval]:
    return _worker["engine"].evaluate_all_moves(chess.Board(fen), depth)


def _verdict(loss: float) -> Outcome:
    return outcome_for(classify(loss, DEFAULT_THRESHOLDS))


def apply(conn: Connection, pos: dict, moves: list[MoveEval], stats: RecheckStats) -> None:
    """Store a puzzle's re-verified analysis and regrade its attempts (no commit)."""
    pid = pos["id"]
    old = {r["uci"]: r["loss"] for r in conn.execute(
        "SELECT uci, loss FROM position_moves WHERE position_id = ?", (pid,))}
    flips = sum(1 for m in moves if m.uci in old and _verdict(old[m.uci]) is not _verdict(m.loss))
    stats.checked += 1
    stats.flips += flips
    stats.changed += bool(flips)
    conn.execute("DELETE FROM position_moves WHERE position_id = ?", (pid,))
    conn.executemany(
        "INSERT INTO position_moves (position_id, uci, san, cp, mate, win, loss) VALUES (?,?,?,?,?,?,?)",
        [(pid, m.uci, m.san, m.cp, m.mate, round(m.win, 2), m.loss) for m in moves])
    loss = {m.uci: m.loss for m in moves}
    played = loss.get(pos["blunder_uci"])
    n_ok = sum(1 for m in moves if _verdict(m.loss) is Outcome.PASS)
    still_blunder = played is not None and classify(played, DEFAULT_THRESHOLDS).value == "blunder"
    conn.execute(
        """UPDATE positions SET best_win = ?, n_ok = ?, blunder_loss = COALESCE(?, blunder_loss),
               verified = 1, disabled = CASE WHEN ? THEN disabled ELSE 1 END WHERE id = ?""",
        (moves[0].win, n_ok, played, still_blunder, pid))
    if not still_blunder and not pos["disabled"]:
        stats.disabled += 1
        conn.execute("INSERT INTO admin_log (admin_id, action, target, detail, at) VALUES (?,?,?,?,?)",
                     (SYSTEM_ADMIN, "disable_puzzle", f"puzzle:{pid}",
                      f"re-verified: the game move loses {played or 0:.0f}% win chance, not a blunder",
                      time.time()))
    # Regrade past attempts (timeouts stay failures; skips stay skips).
    for a in conn.execute(
            """SELECT id, uci, outcome FROM attempts WHERE position_id = ? AND uci <> ''
               AND timed_out = 0 AND outcome IN ('pass', 'partial', 'fail')""", (pid,)).fetchall():
        if a["uci"] in loss:
            new = _verdict(loss[a["uci"]]).value
            if new != a["outcome"]:
                stats.regraded += 1
            conn.execute("UPDATE attempts SET loss = ?, outcome = ? WHERE id = ?", (loss[a["uci"]], new, a["id"]))


def recheck(conn: Connection, minutes: float, depth: int = 12, workers: int = 1, threads: int = 1,
            hash_mb: int = 128, engine_path: str | None = None, limit: int | None = None,
            log=print) -> RecheckStats:
    """Re-verify unverified puzzles for about ``minutes``, most-played first."""
    deadline = time.monotonic() + minutes * 60
    stats = RecheckStats()
    left = conn.execute("SELECT COUNT(*) AS n FROM positions WHERE verified = 0").fetchone()["n"]
    log(f"{left:,} puzzles to re-verify")
    executor = ProcessPoolExecutor(max_workers=workers, initializer=_init,
                                   initargs=(engine_path, threads, hash_mb),
                                   mp_context=multiprocessing.get_context("spawn"))
    try:
        while True:
            if time.monotonic() >= deadline:
                stats.out_of_time = True
                break
            n = BATCH if limit is None else min(BATCH, limit - stats.checked)
            if n <= 0:
                break
            batch = conn.execute(
                """SELECT id, fen, blunder_uci, disabled FROM positions WHERE verified = 0
                   ORDER BY attempts DESC, id DESC LIMIT ?""", (n,)).fetchall()
            if not batch:
                break
            futures = [(pos, executor.submit(_evaluate, pos["fen"], depth)) for pos in batch]
            for pos, fut in futures:
                moves = fut.result()
                if moves:
                    apply(conn, pos, moves, stats)
                else:  # no legal moves: nothing to puzzle about
                    conn.execute("UPDATE positions SET verified = 1, disabled = 1 WHERE id = ?", (pos["id"],))
            conn.commit()
            log(f"  {stats.checked:,} re-verified: {stats.changed:,} changed ({stats.flips:,} move verdicts), "
                f"{stats.disabled:,} taken out of play, {stats.regraded:,} attempts regraded")
    finally:
        executor.shutdown(wait=True, cancel_futures=True)
    return stats
