"""Puzzle Storm: solve as many positions as you can against one clock.

* A run lasts DURATION seconds. A wrong move costs PENALTY seconds; every
  BONUS_EVERY correct moves in a row earns BONUS seconds.
* Positions get harder as you go: the target rating starts well below the
  player's and rises with each solve.
* Only positions with few passing moves are used, so playing any
  safe-looking move doesn't rack up points.
* The server owns the clock (``started_at + duration``); the browser only
  displays it.
* Runs are unrated: pressure rises within a run, so attempts aren't comparable
  with rated ones. Positions seen in a storm are kept out of rated play.
"""

from __future__ import annotations

import random
import secrets
import time
from dataclasses import dataclass

from . import trueskill
from .db import Connection
from .grading import DEFAULT_THRESHOLDS, Outcome, classify, outcome_for
from .timemodel import GRACE_SECONDS

DURATION = 180.0
PENALTY = 10.0
BONUS_EVERY = 5
BONUS = 5.0
START_BELOW = 2.5 * trueskill.BETA  # first target: ~500 Elo below the player
STEP = 0.25 * trueskill.BETA  # +~50 Elo per solve
MAX_OK = 3  # at most this many passing moves...
MAX_OK_SHARE = 0.25  # ...and at most this share of the legal moves
CANDIDATES = 8


class StormError(Exception):
    pass


@dataclass
class MoveResult:
    correct: bool
    classification: str
    played_san: str
    best_san: str
    best_uci: str
    run: dict
    ended: bool


def remaining(run: dict, now: float | None = None) -> float:
    now = now or time.time()
    return run["started_at"] + run["duration"] - now


def _target_mu(user: dict, solved: int) -> float:
    return user["mu"] - START_BELOW + STEP * solved


def pick(conn: Connection, user: dict, run_id: str, solved: int,
         rng: random.Random | None = None) -> dict | None:
    """The next position: few passing moves, near the ramping target, preferring
    ones this player has never seen, and never one already in this run."""
    rng = rng or random.Random()
    target = _target_mu(user, solved)
    in_run = "SELECT position_id FROM storm_moves WHERE run_id = ?"
    seen = ("SELECT position_id FROM attempts WHERE user_id = ? "
            "UNION SELECT position_id FROM storm_moves WHERE user_id = ?")
    queries = [  # strictest first
        (f"n_ok <= ? AND n_ok <= n_legal * ? AND id NOT IN ({seen})",
         (MAX_OK, MAX_OK_SHARE, user["id"], user["id"])),
        ("n_ok <= ? AND n_ok <= n_legal * ?", (MAX_OK, MAX_OK_SHARE)),
        ("1 = 1", ()),
    ]
    for where, params in queries:
        rows = conn.execute(
            f"""SELECT * FROM positions WHERE disabled = 0 AND {where} AND id NOT IN ({in_run})
                AND id <> COALESCE((SELECT current FROM storm_runs WHERE id = ?), -1)
                ORDER BY ABS(mu - ?), RANDOM() LIMIT ?""",
            (*params, run_id, run_id, target, CANDIDATES),
        ).fetchall()
        if rows:
            return rng.choice(rows)
    return None


def get_run(conn: Connection, user: dict, run_id: str) -> dict:
    run = conn.execute("SELECT * FROM storm_runs WHERE id = ? AND user_id = ?",
                       (run_id, user["id"])).fetchone()
    if run is None:
        raise StormError("unknown run")
    return run


def _show(conn: Connection, run_id: str, pos: dict | None, now: float) -> None:
    conn.execute("UPDATE storm_runs SET current = ?, current_since = ? WHERE id = ?",
                 (pos["id"] if pos else None, now, run_id))


def start(conn: Connection, user: dict, now: float | None = None,
          rng: random.Random | None = None) -> tuple[dict, dict | None]:
    """Begin a run (ending any unfinished one). Returns (run, first position)."""
    now = now or time.time()
    conn.execute("UPDATE storm_runs SET ended_at = ? WHERE user_id = ? AND ended_at IS NULL",
                 (now, user["id"]))
    run_id = secrets.token_urlsafe(16)
    conn.execute("INSERT INTO storm_runs (id, user_id, started_at, duration) VALUES (?,?,?,?)",
                 (run_id, user["id"], now, DURATION))
    pos = pick(conn, user, run_id, 0, rng)
    _show(conn, run_id, pos, now)
    if pos is None:
        conn.execute("UPDATE storm_runs SET ended_at = ? WHERE id = ?", (now, run_id))
    conn.commit()
    return get_run(conn, user, run_id), pos


def move(conn: Connection, user: dict, run_id: str, position_id: int, uci: str,
         now: float | None = None, rng: random.Random | None = None
         ) -> tuple[MoveResult, dict | None]:
    """Grade a move in a run. Returns (result, next position or None if the run ended)."""
    now = now or time.time()
    run = get_run(conn, user, run_id)
    if run["ended_at"] is not None:
        raise StormError("this run has ended")
    if remaining(run, now) < -GRACE_SECONDS:
        finish(conn, user, run_id, now)
        raise StormError("time's up")
    if run["current"] != position_id:
        raise StormError("that isn't the current position")
    played = conn.execute("SELECT * FROM position_moves WHERE position_id = ? AND uci = ?",
                          (position_id, uci)).fetchone()
    if played is None:
        raise ValueError("illegal move")
    best = conn.execute(
        "SELECT * FROM position_moves WHERE position_id = ? ORDER BY loss, win DESC LIMIT 1",
        (position_id,)).fetchone()
    pos = conn.execute("SELECT mu FROM positions WHERE id = ?", (position_id,)).fetchone()
    cls = classify(played["loss"], DEFAULT_THRESHOLDS)
    correct = outcome_for(cls) is Outcome.PASS  # an inaccuracy is a miss here

    seq = conn.execute("SELECT COUNT(*) AS n FROM storm_moves WHERE run_id = ?",
                       (run_id,)).fetchone()["n"]
    conn.execute(
        """INSERT INTO storm_moves (run_id, seq, user_id, position_id, uci, outcome, loss, time_used)
           VALUES (?,?,?,?,?,?,?,?)""",
        (run_id, seq, user["id"], position_id, uci, "pass" if correct else "fail",
         played["loss"], max(now - (run["current_since"] or now), 0.0)),
    )
    if correct:
        streak = run["streak"] + 1
        bonus = BONUS if streak % BONUS_EVERY == 0 else 0.0
        conn.execute(
            """UPDATE storm_runs SET solved = solved + 1, streak = ?, duration = duration + ?,
                   best_streak = CASE WHEN ? > best_streak THEN ? ELSE best_streak END,
                   top_mu = CASE WHEN top_mu IS NULL OR ? > top_mu THEN ? ELSE top_mu END
               WHERE id = ?""",
            (streak, bonus, streak, streak, pos["mu"], pos["mu"], run_id),
        )
    else:
        conn.execute("""UPDATE storm_runs SET mistakes = mistakes + 1, streak = 0,
                            duration = duration - ? WHERE id = ?""", (PENALTY, run_id))
    run = get_run(conn, user, run_id)
    nxt = pick(conn, user, run_id, run["solved"], rng) if remaining(run, now) > 0 else None
    _show(conn, run_id, nxt, now)
    conn.commit()
    if nxt is None:
        run = finish(conn, user, run_id, now)
    return MoveResult(correct, cls.value, played["san"], best["san"], best["uci"], run,
                      ended=nxt is None), nxt


def finish(conn: Connection, user: dict, run_id: str, now: float | None = None) -> dict:
    """End a run (idempotent): when the clock runs out or the player stops."""
    now = now or time.time()
    run = get_run(conn, user, run_id)
    if run["ended_at"] is None:
        end = min(now, run["started_at"] + max(run["duration"], 0.0))
        conn.execute("UPDATE storm_runs SET ended_at = ?, current = NULL WHERE id = ?",
                     (end, run_id))
        conn.commit()
    return get_run(conn, user, run_id)


def summary(conn: Connection, user: dict, run: dict) -> dict:
    best = records(conn, user)
    mistakes = conn.execute(
        """SELECT m.seq, m.uci, p.id AS position_id, p.fen, p.game_url,
                  (SELECT san FROM position_moves WHERE position_id = m.position_id AND uci = m.uci) AS played,
                  (SELECT san FROM position_moves WHERE position_id = m.position_id
                   ORDER BY loss, win DESC LIMIT 1) AS best
           FROM storm_moves m JOIN positions p ON p.id = m.position_id
           WHERE m.run_id = ? AND m.outcome = 'fail' ORDER BY m.seq""", (run["id"],)).fetchall()
    return {
        "solved": run["solved"], "mistakes": run["mistakes"], "best_streak": run["best_streak"],
        "top_elo": round(trueskill.to_elo(run["top_mu"])) if run["top_mu"] is not None else None,
        "new_best": run["solved"] > best["previous_best"],
        "records": {k: best[k] for k in ("all_time", "today", "runs")},
        "missed": [{"n": m["seq"] + 1, "id": m["position_id"], "fen": m["fen"], "played": m["played"],
                    "best": m["best"], "url": m["game_url"]} for m in mistakes],
    }


def records(conn: Connection, user: dict, now: float | None = None) -> dict:
    """Personal bests: all time, the last 24 hours, and the best before the latest run."""
    now = now or time.time()
    rows = conn.execute(
        """SELECT solved, started_at FROM storm_runs
           WHERE user_id = ? AND ended_at IS NOT NULL ORDER BY started_at""",
        (user["id"],)).fetchall()
    scores = [r["solved"] for r in rows]
    return {
        "all_time": max(scores, default=0),
        "today": max((r["solved"] for r in rows if r["started_at"] > now - 86400), default=0),
        "previous_best": max(scores[:-1], default=0),
        "runs": len(rows),
    }


def run_json(run: dict, now: float | None = None) -> dict:
    return {"id": run["id"], "remaining": round(max(remaining(run, now), 0.0), 2),
            "solved": run["solved"], "mistakes": run["mistakes"], "streak": run["streak"],
            "ended": run["ended_at"] is not None}
