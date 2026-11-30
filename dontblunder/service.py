"""Puzzle selection and attempt scoring (framework-agnostic)."""

from __future__ import annotations

import math
import random
import statistics
import time
import uuid
from dataclasses import dataclass

from . import timemodel, trueskill
from .db import Connection
from .grading import DEFAULT_THRESHOLDS, Outcome, Thresholds, classify, outcome_for
from .trueskill import Rating

# Puzzle choice (see pick_puzzle). Players stay motivated at about a 60% success
# rate, so most picks aim for that predicted pass chance, at the clock the puzzle
# will actually get. Some picks instead go where an attempt teaches the rating
# system most (uncertain puzzles and players), but only among fair matches.
TARGET_PASS = 0.6
FIT_WIDTH = 0.12  # how sharply "match" picks prefer a predicted pass chance near the target
EXPLORE = 0.2  # share of picks made for information
EXPLORE_RANGE = (0.35, 0.85)  # ...among puzzles with a predicted pass chance in this range
CANDIDATE_POOL = 120
# The shortlist comes from a random stretch of the table within this many μ of
# the target puzzle rating (widening if that finds too few), so it can use the
# indexes instead of sorting every puzzle (see _shortlist).
SHORTLIST_BANDS = (2.0, 5.0, 12.0)
_ID_RANGE: dict = {}  # cached (min id, max id) of positions, refreshed every few minutes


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
    streak: dict | None = None  # {"current", "best", "new_best"} after a rated attempt


# --- Streaks -------------------------------------------------------------------
# A streak is rated puzzles passed in a row. Inaccurate, a blunder or a timeout
# ends it, and so does pausing mid-puzzle (otherwise pausing every hard-looking
# puzzle would protect a streak for free). Unrated replays don't count either way.

STREAKS_MARKER = "streaks_v1"  # model_params row: history backfilled once


def update_streak(conn: Connection, user_id: str, passed: bool, now: float) -> dict:
    """Extend or end a player's streak (no commit)."""
    row = conn.execute("SELECT current_streak, best_streak FROM users WHERE id = ?", (user_id,)).fetchone()
    current = row["current_streak"] + 1 if passed else 0
    new_best = current > row["best_streak"]
    if new_best:
        conn.execute("UPDATE users SET current_streak = ?, best_streak = ?, best_streak_at = ? WHERE id = ?",
                     (current, current, now, user_id))
    else:
        conn.execute("UPDATE users SET current_streak = ? WHERE id = ?", (current, user_id))
    return {"current": current, "best": max(current, row["best_streak"]), "new_best": new_best,
            "ended": row["current_streak"] if not passed else 0}


def _unix(ts) -> float | None:
    """A TIMESTAMP column (datetime on Postgres, 'YYYY-MM-DD HH:MM:SS' UTC text on SQLite) as unix time."""
    import datetime as dt

    if ts is None:
        return None
    if isinstance(ts, str):
        ts = dt.datetime.fromisoformat(ts)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=dt.timezone.utc)
    return ts.timestamp()


def recompute_streaks(conn: Connection) -> int:
    """Rebuild every player's streaks from their attempts (no commit). Returns players updated."""
    state: dict[str, list] = {}  # user_id -> [current, best, best_at]
    for a in conn.execute("SELECT user_id, outcome, rated, created_at FROM attempts ORDER BY id"):
        s = state.setdefault(a["user_id"], [0, 0, None])
        if a["outcome"] == "skip" or a["rated"]:
            s[0] = s[0] + 1 if a["rated"] and a["outcome"] == "pass" else 0
            if s[0] > s[1]:
                s[1], s[2] = s[0], _unix(a["created_at"])
    conn.execute("UPDATE users SET current_streak = 0, best_streak = 0, best_streak_at = NULL")
    conn.executemany("UPDATE users SET current_streak = ?, best_streak = ?, best_streak_at = ? WHERE id = ?",
                     [(c, b, at, uid) for uid, (c, b, at) in state.items()])
    return len(state)


def backfill_streaks_once(conn: Connection) -> None:
    """Fill in streaks from the attempts made before they were tracked (once)."""
    if conn.execute("SELECT 1 FROM model_params WHERE name = ?", (STREAKS_MARKER,)).fetchone():
        return
    recompute_streaks(conn)
    conn.execute("INSERT INTO model_params (name, mu, sigma) VALUES (?, 0, 0)", (STREAKS_MARKER,))
    conn.commit()


def last_move(pos: dict) -> dict | None:
    """The opponent's move that led to a puzzle, to show on the board as in a game.

    Recorded for puzzles mined since it was; for older ones it can still be
    worked out when en passant is possible, because the position (FEN) then
    names the square a pawn just skipped: without seeing that move, en passant
    is invisible.
    """
    if pos.get("prev_uci"):
        return {"uci": pos["prev_uci"], "san": pos.get("prev_san")}
    fields = pos["fen"].split()
    ep = fields[3] if len(fields) > 3 else "-"
    if ep == "-":
        return None
    file, rank = ep[0], ep[1]
    if rank == "6":  # White to move: Black's pawn went from rank 7 to 5
        return {"uci": f"{file}7{file}5", "san": f"{file}5"}
    if rank == "3":  # Black to move: White's pawn went from rank 2 to 4
        return {"uci": f"{file}2{file}4", "san": f"{file}4"}
    return None


def pick_puzzle(
    conn: Connection, user: dict, rng: random.Random | None = None, mine: bool = False,
    clock_for=None, explore: float = EXPLORE, gamma: Rating | None = None,
) -> dict | None:
    """Choose an unseen position for ``user``.

    ``clock_for(position) -> seconds`` is the clock the position would get (so
    predictions include the time model); default: the reference clock.
    The result carries ``_pick``: how it was chosen ("match", "explore" or
    "replay") and its predicted pass chance.

    * match (1 - ``explore`` of picks): weighted towards a predicted pass chance
      of TARGET_PASS.
    * explore: weighted by expected information (timemodel.expected_information),
      among puzzles with a predicted pass chance within EXPLORE_RANGE.

    ``mine``: only positions from the user's own imported games."""
    rng = rng or random.Random()
    clock_for = clock_for or (lambda pos: timemodel.T_REF)
    me, gamma = Rating(user["mu"], user["sigma"]), gamma or get_gamma(conn)
    # Shortlist around the puzzle rating that gives TARGET_PASS at the reference
    # clock for a typical puzzle uncertainty; the exact scoring happens below.
    typical = Rating(trueskill.MU, trueskill.SIGMA / 2)
    c, _, eps = timemodel._match_terms(me, typical, gamma, timemodel.T_REF)
    centre = me.mu - (eps + _inv_cdf(TARGET_PASS)) * c  # solves pass_probability = TARGET_PASS
    only_mine = ("AND p.id IN (SELECT position_id FROM user_positions WHERE user_id = ?)"
                 if mine else "")
    extra = (user["id"],) if mine else ()
    rows = None if mine else _shortlist(conn, user, centre, rng)
    if rows is None:
        # Unseen: neither attempted nor shown in a storm run (where the answer flashed by).
        # The nearest by rating: exact, but it sorts every puzzle, so it's the
        # fallback for small or sparse cases (and "your games", a short list anyway).
        rows = conn.execute(
            f"""SELECT * FROM positions p
                WHERE disabled = 0 AND id NOT IN (SELECT position_id FROM attempts WHERE user_id = ?)
                  AND id NOT IN (SELECT position_id FROM storm_moves WHERE user_id = ?) {only_mine}
                ORDER BY ABS(mu - ?), RANDOM() LIMIT ?""",
            (user["id"], user["id"], *extra, centre, CANDIDATE_POOL),
        ).fetchall()
    if not rows:
        # Everything seen: replay (unrated) the least recently attempted, else one
        # only seen in a storm.
        pos = conn.execute(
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
        if pos:
            pos["_pick"] = {"how": "replay", "p": None}
        return pos

    scored = []
    for r in rows:
        puzzle, seconds = Rating(r["mu"], r["sigma"]), clock_for(r)
        p = timemodel.pass_probability(me, puzzle, gamma, seconds)
        scored.append((r, p, timemodel.expected_information(me, puzzle, gamma, seconds)))
    fair = [x for x in scored if EXPLORE_RANGE[0] <= x[1] <= EXPLORE_RANGE[1]]
    if fair and rng.random() < explore:
        how, choices, weights = "explore", fair, [info for _, _, info in fair]
    else:
        how, choices = "match", scored
        weights = [math.exp(-0.5 * ((p - TARGET_PASS) / FIT_WIDTH) ** 2) + 1e-12 for _, p, _ in scored]
    pos, p, _ = rng.choices(choices, weights=weights, k=1)[0]
    pos["_pick"] = {"how": how, "p": round(p, 3)}
    return pos


def _id_range(conn: Connection, now: float | None = None) -> tuple[int, int] | None:
    now = now or time.time()
    if not _ID_RANGE or now - _ID_RANGE["at"] > 300:
        row = conn.execute("SELECT MIN(id) AS lo, MAX(id) AS hi FROM positions").fetchone()
        _ID_RANGE.update(at=now, lo=row["lo"], hi=row["hi"])
    return None if _ID_RANGE["lo"] is None else (_ID_RANGE["lo"], _ID_RANGE["hi"])


def _shortlist(conn: Connection, user: dict, centre: float, rng: random.Random) -> list[dict] | None:
    """Up to CANDIDATE_POOL unseen puzzles rated near ``centre``, cheaply: from a
    random point in the table (by id, which has no bearing on difficulty), the
    next puzzles within a band around ``centre``, using the primary key (or the
    rating index when the band is narrow) rather than sorting every puzzle. The
    band widens until there are enough; past the widest, the nearest puzzles
    by the rating index. None if every puzzle has been seen."""
    ids = _id_range(conn)
    if ids is None:
        return None
    seen = ("id NOT IN (SELECT position_id FROM attempts WHERE user_id = ?) "
            "AND id NOT IN (SELECT position_id FROM storm_moves WHERE user_id = ?)")
    for width in SHORTLIST_BANDS:
        start = rng.randint(*ids)
        base = (f"SELECT * FROM positions WHERE disabled = 0 AND mu BETWEEN ? AND ? AND {seen} "
                "AND id {op} ? ORDER BY id LIMIT ?")
        args = (centre - width, centre + width, user["id"], user["id"])
        rows = conn.execute(base.format(op=">="), (*args, start, CANDIDATE_POOL)).fetchall()
        if len(rows) < CANDIDATE_POOL:  # wrap around to the start of the table
            rows += conn.execute(base.format(op="<"), (*args, start, CANDIDATE_POOL - len(rows))).fetchall()
        if len(rows) >= CANDIDATE_POOL // 2:
            return rows
    # Few puzzles anywhere near (a player far above or below them): the nearest
    # ones on either side, walking the rating index outwards.
    near = f"SELECT * FROM positions WHERE disabled = 0 AND {seen} AND mu {{op}} ? ORDER BY mu {{order}} LIMIT ?"
    rows = (conn.execute(near.format(op=">=", order="ASC"), (user["id"], user["id"], centre, CANDIDATE_POOL)).fetchall()
            + conn.execute(near.format(op="<", order="DESC"), (user["id"], user["id"], centre, CANDIDATE_POOL)).fetchall())
    rows.sort(key=lambda r: abs(r["mu"] - centre))
    return rows[:CANDIDATE_POOL] or None


def _inv_cdf(p: float) -> float:
    return statistics.NormalDist().inv_cdf(p)


def in_check(fen: str) -> bool:
    """Whether the side to move starts in check (the board marks its king)."""
    import chess

    try:
        return chess.Board(fen).is_check()
    except ValueError:
        return False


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
    sql = "SELECT mu, sigma FROM model_params WHERE name = 'gamma'"
    if lock and conn.dialect == "postgres":
        sql += " FOR UPDATE"
    row = conn.execute(sql).fetchone()
    if row is None:  # only ever once: no write on every read
        g = timemodel.GAMMA_PRIOR
        conn.execute(
            "INSERT INTO model_params (name, mu, sigma) VALUES ('gamma', ?, ?) ON CONFLICT (name) DO NOTHING",
            (g.mu, g.sigma),
        )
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
    if clock not in timemodel.CLOCK_MODES:
        clock = "varied"
    # Decide the clock first (per puzzle for adaptive), so the choice of puzzle
    # can account for the time the player will have.
    me, gamma = Rating(user["mu"], user["sigma"]), get_gamma(conn)
    if clock == "adaptive":
        def clock_for(pos):
            return timemodel.adaptive_time_limit(me, Rating(pos["mu"], pos["sigma"]), gamma)
    else:
        seconds = timemodel.time_limit_for(clock, me, me, gamma, rng)  # varied: drawn once

        def clock_for(pos):
            return seconds
    pos = pick_puzzle(conn, user, rng, mine=mine, clock_for=clock_for, gamma=gamma)
    if pos is None:
        return None
    limit = clock_for(pos)
    issue = {"id": uuid.uuid4().hex, "time_limit": limit, "clock_mode": clock,
             "selection": pos["_pick"]["how"], "predicted_pass": pos["_pick"]["p"]}
    conn.execute(
        """INSERT INTO issues (id, user_id, position_id, time_limit, issued_at, clock_mode, selection)
           VALUES (?,?,?,?,?,?,?)""",
        (issue["id"], user["id"], pos["id"], limit, now or time.time(), clock, issue["selection"]),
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
    update_streak(conn, user["id"], passed=False, now=now)  # pausing mid-puzzle ends a streak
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
    untimed = issue["clock_mode"] == timemodel.UNTIMED  # no clock: no timeout
    timed_out = move is None or (not untimed and (time_used > limit or elapsed > limit + timemodel.GRACE_SECONDS))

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
    scored_at = x = streak = None
    if rated:
        scored_at = timemodel.scoring_time(outcome, limit, time_used)
        x = timemodel.time_weight(scored_at)
        user_after, puzzle_after, gamma_after = timemodel.rate_attempt(
            user_before, puzzle_before, gamma_before, x, outcome
        )
        if not timemodel.learns_gamma(issue["clock_mode"]):
            gamma_after = gamma_before
        passed = int(outcome is Outcome.PASS)
        conn.execute(
            "UPDATE users SET mu=?, sigma=?, attempts=attempts+1, passes=passes+? WHERE id=?",
            (user_after.mu, user_after.sigma, passed, user["id"]),
        )
        conn.execute(
            "UPDATE positions SET mu=?, sigma=?, attempts=attempts+1, passes=passes+? WHERE id=?",
            (puzzle_after.mu, puzzle_after.sigma, passed, position_id),
        )
        if timemodel.learns_gamma(issue["clock_mode"]):
            conn.execute(
                "UPDATE model_params SET mu=?, sigma=?, n=n+1 WHERE name='gamma'",
                (gamma_after.mu, gamma_after.sigma),
            )
        streak = update_streak(conn, user["id"], passed=bool(passed), now=now)

    conn.execute("UPDATE issues SET used = 1 WHERE id = ?", (issue_id,))
    conn.execute(
        """INSERT INTO attempts (user_id, position_id, uci, loss, outcome, rated,
               user_mu_before, user_sigma_before, user_mu_after, user_sigma_after,
               pos_mu_before, pos_sigma_before, pos_mu_after, pos_sigma_after,
               time_limit, time_used, timed_out, time_weight,
               gamma_mu_before, gamma_sigma_before, gamma_mu_after, gamma_sigma_after,
               clock_mode, selection)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            user["id"], position_id, uci or "", move["loss"] if move else 100.0,
            outcome.value, int(rated),
            user_before.mu, user_before.sigma, user_after.mu, user_after.sigma,
            puzzle_before.mu, puzzle_before.sigma, puzzle_after.mu, puzzle_after.sigma,
            limit, time_used, int(timed_out), x,
            gamma_before.mu, gamma_before.sigma, gamma_after.mu, gamma_after.sigma,
            issue["clock_mode"], issue["selection"],
        ),
    )
    conn.commit()
    return AttemptResult(
        outcome, cls, move["loss"] if move else None, rated, user_before, user_after,
        puzzle_before, puzzle_after, timed_out, limit, time_used, scored_at,
        gamma_before, gamma_after, streak,
    )


def rerate(conn: Connection) -> dict:
    """Recompute every rating by replaying all rated attempts in order with the
    current model (used after a change to how attempts are scored).

    Each player restarts from the rating it had before its first rated attempt,
    each puzzle from its prior (positions.prior_mu/prior_sigma, when feature
    priors are on: see priors.py) or else the rating before its first attempt,
    and gamma from its prior. The attempts' before/after columns
    are rewritten too, so rating graphs and the calibration check match the new
    numbers. Pass counts are recounted from the attempts (outcomes can change when
    puzzles are re-verified: see recheck); outcomes and times are untouched.
    """
    gamma_old = get_gamma(conn, lock=True)  # holds the gamma row: attempts wait for us
    rows = conn.execute(
        """SELECT id, user_id, position_id, outcome, rated, time_limit, clock_mode, user_mu_before,
                  user_sigma_before, pos_mu_before, pos_sigma_before
           FROM attempts ORDER BY id""").fetchall()
    users: dict[str, Rating] = {}
    puzzles: dict[int, Rating] = {}
    priors = {r["id"]: Rating(r["prior_mu"], r["prior_sigma"]) for r in conn.execute(
        "SELECT id, prior_mu, prior_sigma FROM positions WHERE prior_mu IS NOT NULL")}
    gamma, timed, replayed = timemodel.GAMMA_PRIOR, 0, 0
    updates = []
    for r in rows:
        if r["outcome"] == "skip":  # set aside unrated, with no puzzle or gamma snapshot
            continue
        u = users.get(r["user_id"]) or Rating(r["user_mu_before"], r["user_sigma_before"])
        p = (puzzles.get(r["position_id"]) or priors.get(r["position_id"])
             or Rating(r["pos_mu_before"], r["pos_sigma_before"]))
        g, x = gamma, None
        if not r["rated"] or r["outcome"] not in ("pass", "partial", "fail"):
            # Replays and skips change nothing; their rows keep a snapshot of the ratings then.
            u2, p2, g2 = u, p, g
        elif r["time_limit"]:
            x = timemodel.time_weight(timemodel.scoring_time(Outcome(r["outcome"]), r["time_limit"], 0.0))
            u2, p2, g2 = timemodel.rate_attempt(u, p, g, x, Outcome(r["outcome"]))
            if timemodel.learns_gamma(r["clock_mode"]):
                timed += 1
            else:
                g2 = g
        else:  # from before the time model: plain TrueSkill, gamma untouched
            u2, p2, _ = timemodel.rate_attempt(u, p, g, 0.0, Outcome(r["outcome"]))
            g2 = g
        if r["rated"] and r["outcome"] in ("pass", "partial", "fail"):
            replayed += 1
            users[r["user_id"]], puzzles[r["position_id"]], gamma = u2, p2, g2
        old_model = r["rated"] and not r["time_limit"]
        updates.append((u.mu, u.sigma, u2.mu, u2.sigma, p.mu, p.sigma, p2.mu, p2.sigma, x,
                        None if old_model else g.mu, None if old_model else g.sigma,
                        None if old_model else g2.mu, None if old_model else g2.sigma, r["id"]))
    conn.executemany(
        """UPDATE attempts SET user_mu_before=?, user_sigma_before=?, user_mu_after=?, user_sigma_after=?,
               pos_mu_before=?, pos_sigma_before=?, pos_mu_after=?, pos_sigma_after=?, time_weight=?,
               gamma_mu_before=?, gamma_sigma_before=?, gamma_mu_after=?, gamma_sigma_after=?
           WHERE id = ?""", updates)
    conn.executemany("UPDATE users SET mu = ?, sigma = ? WHERE id = ?",
                     [(r.mu, r.sigma, k) for k, r in users.items()])
    conn.executemany("UPDATE positions SET mu = ?, sigma = ? WHERE id = ?",
                     [(r.mu, r.sigma, k) for k, r in puzzles.items()])
    conn.execute("UPDATE model_params SET mu = ?, sigma = ?, n = ? WHERE name = 'gamma'",
                 (gamma.mu, gamma.sigma, timed))
    recompute_streaks(conn)
    # Outcomes can change when puzzles are re-verified (see recheck): recount passes.
    for table, key in (("users", "user_id"), ("positions", "position_id")):
        conn.execute(
            f"""UPDATE {table} SET passes = (SELECT COUNT(*) FROM attempts a WHERE a.{key} = {table}.id
                   AND a.rated = 1 AND a.outcome = 'pass')
                WHERE id IN (SELECT {key} FROM attempts WHERE rated = 1)""")
    conn.commit()
    per = trueskill.ELO_PER_MU
    return {"attempts": replayed, "timed": timed, "players": len(users), "puzzles": len(puzzles),
            "gamma_before": {"elo": round(gamma_old.mu * per), "sd": round(gamma_old.sigma * per)},
            "gamma_after": {"elo": round(gamma.mu * per), "sd": round(gamma.sigma * per)}}
