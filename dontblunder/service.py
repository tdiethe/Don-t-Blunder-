"""Puzzle selection and attempt scoring (framework-agnostic)."""

from __future__ import annotations

import random
import time
import uuid
from dataclasses import dataclass

from . import timemodel, trueskill
from .db import Connection
from .grading import DEFAULT_THRESHOLDS, Outcome, Thresholds, classify, outcome_for
from .trueskill import Rating

# Serve puzzles a little below the user's level: ~60% success keeps people
# motivated, while still being informative for both ratings.
TARGET_OFFSET = 0.35 * trueskill.BETA
CANDIDATE_POOL = 60


@dataclass
class AttemptResult:
    outcome: Outcome
    classification: str
    loss: float | None
    rated: bool
    user_before: Rating
    user_after: Rating
    puzzle_before: Rating
    puzzle_after: Rating
    timed_out: bool
    time_limit: float
    time_used: float
    scored_at: float | None  # seconds the attempt was scored at (None if unrated)
    gamma_before: Rating
    gamma_after: Rating


def pick_puzzle(
    conn: Connection, user: dict, rng: random.Random | None = None, mine: bool = False
) -> dict | None:
    """Choose an unseen position, weighted by TrueSkill match quality.

    ``mine``: only positions from the user's own imported games."""
    rng = rng or random.Random()
    target = Rating(user["mu"] - TARGET_OFFSET, user["sigma"])
    only_mine = ("AND p.id IN (SELECT position_id FROM user_positions WHERE user_id = ?)"
                 if mine else "")
    extra = (user["id"],) if mine else ()
    # Unseen: neither attempted nor shown in a storm run (where the answer flashed by).
    rows = conn.execute(
        f"""SELECT * FROM positions p
            WHERE disabled = 0 AND id NOT IN (SELECT position_id FROM attempts WHERE user_id = ?)
              AND id NOT IN (SELECT position_id FROM storm_moves WHERE user_id = ?) {only_mine}
            ORDER BY ABS(mu - ?), RANDOM() LIMIT ?""",
        (user["id"], user["id"], *extra, target.mu, CANDIDATE_POOL),
    ).fetchall()
    if not rows:
        # Everything seen: replay (unrated) the least recently attempted, else one
        # only seen in a storm.
        return conn.execute(
            f"""SELECT p.* FROM positions p JOIN attempts a ON a.position_id = p.id
                WHERE a.user_id = ? AND p.disabled = 0 {only_mine}
                GROUP BY p.id ORDER BY MAX(a.id) LIMIT 1""",
            (user["id"], *extra),
        ).fetchone() or conn.execute(
            f"""SELECT * FROM positions p
                WHERE disabled = 0
                  AND id IN (SELECT position_id FROM storm_moves WHERE user_id = ?) {only_mine}
                ORDER BY RANDOM() LIMIT 1""",
            (user["id"], *extra),
        ).fetchone()
    weights = [trueskill.match_quality(target, Rating(r["mu"], r["sigma"])) ** 2 for r in rows]
    return rng.choices(rows, weights=weights, k=1)[0]


def legal_moves(conn: Connection, position_id: int) -> list[str]:
    return [r["uci"] for r in conn.execute(
        "SELECT uci FROM position_moves WHERE position_id = ?", (position_id,)
    )]


def move_table(conn: Connection, position_id: int) -> list[dict]:
    return conn.execute(
        "SELECT * FROM position_moves WHERE position_id = ? ORDER BY loss, win DESC",
        (position_id,),
    ).fetchall()


def get_gamma(conn: Connection, lock: bool = False) -> Rating:
    """The time coefficient's current belief. ``lock`` holds its row until commit
    (Postgres), so concurrent attempts don't overwrite each other's update."""
    g = timemodel.GAMMA_PRIOR
    conn.execute(
        "INSERT INTO model_params (name, mu, sigma) VALUES ('gamma', ?, ?) ON CONFLICT (name) DO NOTHING",
        (g.mu, g.sigma),
    )
    sql = "SELECT mu, sigma FROM model_params WHERE name = 'gamma'"
    if lock and conn.dialect == "postgres":
        sql += " FOR UPDATE"
    row = conn.execute(sql).fetchone()
    return Rating(row["mu"], row["sigma"])


def issue_puzzle(
    conn: Connection,
    user: dict,
    rng: random.Random | None = None,
    now: float | None = None,
    mine: bool = False,
    clock: str = "varied",
) -> tuple[dict, dict] | None:
    """Pick a puzzle and start its clock. Returns (position, issue).

    ``clock``: one of timemodel.CLOCK_MODES (varied, adaptive, or fixed seconds)."""
    rng = rng or random.Random()
    pos = pick_puzzle(conn, user, rng, mine=mine)
    if pos is None:
        return None
    if clock not in timemodel.CLOCK_MODES:
        clock = "varied"
    limit = timemodel.time_limit_for(
        clock, Rating(user["mu"], user["sigma"]), Rating(pos["mu"], pos["sigma"]),
        get_gamma(conn), rng)
    issue = {"id": uuid.uuid4().hex, "time_limit": limit, "clock_mode": clock}
    conn.execute(
        """INSERT INTO issues (id, user_id, position_id, time_limit, issued_at, clock_mode)
           VALUES (?,?,?,?,?,?)""",
        (issue["id"], user["id"], pos["id"], limit, now or time.time(), clock),
    )
    conn.commit()
    return pos, issue


class InvalidIssue(Exception):
    pass


def skip_puzzle(conn: Connection, user: dict, position_id: int, issue_id: str,
                now: float | None = None) -> None:
    """Set aside a served puzzle (the player paused). Unrated either way, but it
    counts as seen, so it won't come back as a rated puzzle. Recorded as an
    attempt with outcome "skip" so admins can see how often someone skips."""
    now = now or time.time()
    issue = conn.execute(
        "SELECT * FROM issues WHERE id = ? AND user_id = ? AND position_id = ? AND used = 0",
        (issue_id, user["id"], position_id),
    ).fetchone()
    if issue is None:
        raise InvalidIssue("unknown or already used puzzle ticket")
    conn.execute("UPDATE issues SET used = 1 WHERE id = ?", (issue_id,))
    conn.execute(
        """INSERT INTO attempts (user_id, position_id, uci, loss, outcome, rated, user_mu_before,
               user_sigma_before, user_mu_after, user_sigma_after, time_limit, time_used, clock_mode)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (user["id"], position_id, "", 0.0, "skip", 0, user["mu"], user["sigma"], user["mu"],
         user["sigma"], issue["time_limit"], max(now - issue["issued_at"], 0.0), issue["clock_mode"]),
    )
    conn.commit()


def submit_attempt(
    conn: Connection,
    user: dict,
    position_id: int,
    uci: str | None,
    issue_id: str,
    client_time_used: float | None = None,
    now: float | None = None,
    thresholds: Thresholds = DEFAULT_THRESHOLDS,
) -> AttemptResult:
    """Grade a move (``uci=None`` means the clock ran out) and update ratings."""
    now = now or time.time()
    pos = conn.execute("SELECT * FROM positions WHERE id = ?", (position_id,)).fetchone()
    if pos is None:
        raise KeyError("unknown position")
    issue = conn.execute(
        "SELECT * FROM issues WHERE id = ? AND user_id = ? AND position_id = ? AND used = 0",
        (issue_id, user["id"], position_id),
    ).fetchone()
    if issue is None:
        raise InvalidIssue("unknown or already used puzzle ticket")
    move = None
    if uci is not None:
        move = conn.execute(
            "SELECT * FROM position_moves WHERE position_id = ? AND uci = ?", (position_id, uci)
        ).fetchone()
        if move is None:
            raise ValueError("illegal move")

    # Trust the client's (more precise) clock, but never beyond what the server saw.
    limit = issue["time_limit"]
    elapsed = max(now - issue["issued_at"], 0.0)
    time_used = elapsed if client_time_used is None else min(max(client_time_used, 0.0), elapsed)
    timed_out = move is None or time_used > limit or elapsed > limit + timemodel.GRACE_SECONDS

    if move is not None:
        cls = classify(move["loss"], thresholds).value
        outcome = Outcome.FAIL if timed_out else outcome_for(classify(move["loss"], thresholds))
    else:
        cls, outcome = "timeout", Outcome.FAIL

    user_before = Rating(user["mu"], user["sigma"])
    puzzle_before = Rating(pos["mu"], pos["sigma"])
    gamma_before = get_gamma(conn, lock=True)
    # Rated only the first time a player sees a position (in rated play or a storm).
    rated = conn.execute(
        """SELECT 1 FROM attempts WHERE user_id = ? AND position_id = ?
           UNION SELECT 1 FROM storm_moves WHERE user_id = ? AND position_id = ?""",
        (user["id"], position_id, user["id"], position_id),
    ).fetchone() is None

    user_after, puzzle_after, gamma_after = user_before, puzzle_before, gamma_before
    scored_at = x = None
    if rated:
        scored_at = timemodel.scoring_time(outcome, limit, time_used)
        x = timemodel.time_weight(scored_at)
        user_after, puzzle_after, gamma_after = timemodel.rate_attempt(
            user_before, puzzle_before, gamma_before, x, outcome
        )
        passed = int(outcome is Outcome.PASS)
        conn.execute(
            "UPDATE users SET mu=?, sigma=?, attempts=attempts+1, passes=passes+? WHERE id=?",
            (user_after.mu, user_after.sigma, passed, user["id"]),
        )
        conn.execute(
            "UPDATE positions SET mu=?, sigma=?, attempts=attempts+1, passes=passes+? WHERE id=?",
            (puzzle_after.mu, puzzle_after.sigma, passed, position_id),
        )
        conn.execute(
            "UPDATE model_params SET mu=?, sigma=?, n=n+1 WHERE name='gamma'",
            (gamma_after.mu, gamma_after.sigma),
        )

    conn.execute("UPDATE issues SET used = 1 WHERE id = ?", (issue_id,))
    conn.execute(
        """INSERT INTO attempts (user_id, position_id, uci, loss, outcome, rated,
               user_mu_before, user_sigma_before, user_mu_after, user_sigma_after,
               pos_mu_before, pos_sigma_before, pos_mu_after, pos_sigma_after,
               time_limit, time_used, timed_out, time_weight,
               gamma_mu_before, gamma_sigma_before, gamma_mu_after, gamma_sigma_after,
               clock_mode)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            user["id"], position_id, uci or "", move["loss"] if move else 100.0,
            outcome.value, int(rated),
            user_before.mu, user_before.sigma, user_after.mu, user_after.sigma,
            puzzle_before.mu, puzzle_before.sigma, puzzle_after.mu, puzzle_after.sigma,
            limit, time_used, int(timed_out), x,
            gamma_before.mu, gamma_before.sigma, gamma_after.mu, gamma_after.sigma,
            issue["clock_mode"],
        ),
    )
    conn.commit()
    return AttemptResult(
        outcome, cls, move["loss"] if move else None, rated, user_before, user_after,
        puzzle_before, puzzle_after, timed_out, limit, time_used, scored_at,
        gamma_before, gamma_after,
    )
