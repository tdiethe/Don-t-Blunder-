"""Puzzle selection and attempt scoring (framework-agnostic)."""

from __future__ import annotations

import random
import sqlite3
import uuid
from dataclasses import dataclass

from . import trueskill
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
    loss: float
    rated: bool
    user_before: Rating
    user_after: Rating
    puzzle_before: Rating
    puzzle_after: Rating


def get_or_create_user(conn: sqlite3.Connection, user_id: str | None) -> sqlite3.Row:
    if user_id:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if row:
            return row
    user_id = uuid.uuid4().hex
    conn.execute("INSERT INTO users (id) VALUES (?)", (user_id,))
    conn.commit()
    return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def pick_puzzle(
    conn: sqlite3.Connection, user: sqlite3.Row, rng: random.Random | None = None
) -> sqlite3.Row | None:
    """Choose an unseen position, weighted by TrueSkill match quality."""
    rng = rng or random.Random()
    target = Rating(user["mu"] - TARGET_OFFSET, user["sigma"])
    rows = conn.execute(
        """SELECT * FROM positions
           WHERE id NOT IN (SELECT position_id FROM attempts WHERE user_id = ?)
           ORDER BY ABS(mu - ?), RANDOM() LIMIT ?""",
        (user["id"], target.mu, CANDIDATE_POOL),
    ).fetchall()
    if not rows:
        # Everything seen: replay (unrated) the least recently attempted.
        return conn.execute(
            """SELECT p.* FROM positions p JOIN attempts a ON a.position_id = p.id
               WHERE a.user_id = ? GROUP BY p.id ORDER BY MAX(a.id) LIMIT 1""",
            (user["id"],),
        ).fetchone()
    weights = [trueskill.match_quality(target, Rating(r["mu"], r["sigma"])) ** 2 for r in rows]
    return rng.choices(rows, weights=weights, k=1)[0]


def legal_moves(conn: sqlite3.Connection, position_id: int) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT uci FROM position_moves WHERE position_id = ?", (position_id,)
    )]


def move_table(conn: sqlite3.Connection, position_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM position_moves WHERE position_id = ? ORDER BY loss, win DESC",
        (position_id,),
    ).fetchall()


def submit_attempt(
    conn: sqlite3.Connection,
    user: sqlite3.Row,
    position_id: int,
    uci: str,
    thresholds: Thresholds = DEFAULT_THRESHOLDS,
) -> AttemptResult:
    pos = conn.execute("SELECT * FROM positions WHERE id = ?", (position_id,)).fetchone()
    if pos is None:
        raise KeyError("unknown position")
    move = conn.execute(
        "SELECT * FROM position_moves WHERE position_id = ? AND uci = ?", (position_id, uci)
    ).fetchone()
    if move is None:
        raise ValueError("illegal move")

    cls = classify(move["loss"], thresholds)
    outcome = outcome_for(cls)
    user_before = Rating(user["mu"], user["sigma"])
    puzzle_before = Rating(pos["mu"], pos["sigma"])
    rated = conn.execute(
        "SELECT 1 FROM attempts WHERE user_id = ? AND position_id = ? LIMIT 1",
        (user["id"], position_id),
    ).fetchone() is None

    user_after, puzzle_after = user_before, puzzle_before
    if rated:
        if outcome is Outcome.PASS:
            user_after, puzzle_after = trueskill.rate_1vs1(user_before, puzzle_before)
        elif outcome is Outcome.FAIL:
            puzzle_after, user_after = trueskill.rate_1vs1(puzzle_before, user_before)
        else:
            user_after, puzzle_after = trueskill.rate_1vs1(user_before, puzzle_before, drawn=True)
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
        """INSERT INTO attempts (user_id, position_id, uci, loss, outcome, rated,
               user_mu_before, user_sigma_before, user_mu_after, user_sigma_after,
               pos_mu_before, pos_sigma_before, pos_mu_after, pos_sigma_after)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            user["id"], position_id, uci, move["loss"], outcome.value, int(rated),
            user_before.mu, user_before.sigma, user_after.mu, user_after.sigma,
            puzzle_before.mu, puzzle_before.sigma, puzzle_after.mu, puzzle_after.sigma,
        ),
    )
    conn.commit()
    return AttemptResult(
        outcome, cls.value, move["loss"], rated, user_before, user_after, puzzle_before, puzzle_after
    )
