"""Badges: milestones worked out from what players have already done.

Nothing is stored: each badge is computed from attempts, Storm runs, clubs and
the player's record, so existing players have theirs straight away and a
recomputed rating (rerate) or merged account is reflected automatically.

Families with tiers (TrueSkill score, puzzles solved, streak, Storm, club mates)
show the highest tier earned and progress to the next. Monthly badges are one
per calendar month. See BADGES for the catalogue.
"""

from __future__ import annotations

import datetime as dt

from . import trueskill
from .db import Connection

# Leaderboard score (rating − 3σ, in rating points) reached at any time.
SCORE_TIERS = (1000, 1200, 1400, 1600, 1800, 2000, 2200)
SOLVED_TIERS = (10, 100, 500, 1000, 5000)
STREAK_TIERS = (5, 10, 25, 50)
STORM_TIERS = (10, 20, 30, 40)
MATE_TIERS = (1, 5, 10, 25)  # different players you share a club with
FOUNDER_MEMBERS = 5
MONTHLY_PUZZLES = 30  # rated puzzles in a calendar month
TOP_OF_MONTH = 3  # most puzzles solved in a (finished) month, among public players
BETA_ENDS: str | None = None  # "YYYY-MM-DD" once 1.0 ships; until then, everyone signed in

FAMILIES = {
    # key: (icon, name, unit, tiers, description of a tier)
    "score": ("📈", "TrueSkill", "", SCORE_TIERS,
              "Reached a leaderboard score of {n} (rating − 3σ, from the 10th rated puzzle)"),
    "solved": ("✅", "Safe hands", "puzzles", SOLVED_TIERS, "Solved {n} rated puzzles"),
    "streak": ("🔥", "On a roll", "in a row", STREAK_TIERS, "{n} rated puzzles right in a row"),
    "storm": ("⚡", "Storm chaser", "in a Storm", STORM_TIERS, "Solved {n} puzzles in one Puzzle Storm"),
    "mates": ("🤝", "Club mates", "club mates", MATE_TIERS, "Shares a club with {n} other player{s}"),
}


def _month_expr(conn: Connection) -> str:
    return ("to_char(created_at, 'YYYY-MM')" if conn.dialect == "postgres"
            else "strftime('%Y-%m', created_at)")


def _month_name(key: str) -> str:
    return dt.date(int(key[:4]), int(key[5:]), 1).strftime("%B %Y")


def _once(cache: dict | None, key: str, fn):
    """``fn()``, remembered in ``cache`` when there is one: for inputs a puzzle
    attempt can't change (Storm, clubs, sign-in), so working out the badges
    before and after an attempt asks the database once."""
    if cache is None:
        return fn()
    if key not in cache:
        cache[key] = fn()
    return cache[key]


def _values(conn: Connection, user: dict, cache: dict | None = None) -> dict:
    from .profiles import MIN_RATED

    uid = user["id"]
    # Like the leaderboard, the score only counts from the 10th rated puzzle: early
    # on, a couple of wins move a rating a long way.
    best = conn.execute(
        """SELECT MAX(s) AS s FROM (SELECT user_mu_after - 3 * user_sigma_after AS s,
                                           ROW_NUMBER() OVER (ORDER BY id) AS k
                                    FROM attempts WHERE user_id = ? AND rated = 1) x
           WHERE k >= ?""", (uid, MIN_RATED)).fetchone()["s"]
    storm = _once(cache, "storm", lambda: conn.execute(
        "SELECT MAX(solved) AS n FROM storm_runs WHERE user_id = ? AND ended_at IS NOT NULL",
        (uid,)).fetchone()["n"])
    mates = _once(cache, "mates", lambda: conn.execute(
        """SELECT COUNT(DISTINCT b.user_id) AS n FROM club_members a
           JOIN club_members b ON b.club_id = a.club_id AND b.user_id <> a.user_id
           WHERE a.user_id = ?""", (uid,)).fetchone()["n"])
    return {"score": round(trueskill.to_elo(best)) if best is not None else 0, "solved": user["passes"], "streak": user["best_streak"],
            "storm": storm or 0, "mates": mates}


def _monthly(conn: Connection, user: dict, now: dt.datetime, cache: dict | None = None) -> list[dict]:
    """Active months (30+ rated puzzles), and finished months where they were a top solver."""
    from .profiles import PUBLIC_USERS

    month = _month_expr(conn)
    this_month = now.strftime("%Y-%m")
    # Only players on the public leaderboards are ranked against each other.
    public = _once(cache, "public", lambda: conn.execute(
        f"SELECT 1 FROM users WHERE id = ? AND id IN ({PUBLIC_USERS})", (user["id"],)).fetchone() is not None)
    out = []
    for r in conn.execute(
            f"""SELECT {month} AS m, COUNT(*) AS n,
                       SUM(CASE WHEN outcome = 'pass' THEN 1 ELSE 0 END) AS solved
                FROM attempts WHERE user_id = ? AND rated = 1 GROUP BY {month} ORDER BY m DESC""",
            (user["id"],)).fetchall():
        if r["n"] >= MONTHLY_PUZZLES:
            out.append({"id": f"month-{r['m']}", "family": "monthly", "icon": "📅", "name": _month_name(r["m"]),
                        "desc": f"Played {r['n']} rated puzzles in {_month_name(r['m'])}"})
        if public and r["m"] < this_month and r["solved"]:
            counts = [c["n"] for c in conn.execute(
                f"""SELECT COUNT(*) AS n FROM attempts WHERE rated = 1 AND outcome = 'pass' AND {month} = ?
                    AND user_id IN ({PUBLIC_USERS}) GROUP BY user_id ORDER BY n DESC LIMIT ?""",
                (r["m"], TOP_OF_MONTH)).fetchall()]
            if r["solved"] >= counts[-1]:  # ties with third place count
                place = 1 + sum(1 for c in counts if c > r["solved"])
                out.append({"id": f"top-{r['m']}", "family": "top", "icon": "🏆",
                            "name": f"#{place} in {_month_name(r['m'])}",
                            "desc": f"Top {TOP_OF_MONTH} for puzzles solved in {_month_name(r['m'])} ({r['solved']})"})
    return out


def badges(conn: Connection, user: dict, public: bool = False, now: dt.datetime | None = None,
           cache: dict | None = None) -> dict:
    """A player's badges: ``earned`` (newest-first within kind) and ``next`` goals.

    ``public``: what others may see (a hidden supporter badge stays hidden)."""
    now = now or dt.datetime.now(dt.timezone.utc)
    values = _values(conn, user, cache)
    earned, upcoming = [], []
    for key, (icon, name, unit, tiers, desc) in FAMILIES.items():
        have = values[key]
        got = [n for n in tiers if have >= n]
        if got:
            n = got[-1]
            earned.append({"id": f"{key}-{n}", "family": key, "icon": icon, "name": f"{name} {n:,}",
                           "desc": desc.format(n=f"{n:,}", s="" if n == 1 else "s"), "tier": len(got),
                           "tiers": len(tiers)})
        nxt = next((n for n in tiers if have < n), None)
        if nxt is not None:
            upcoming.append({"family": key, "icon": icon, "name": f"{name} {nxt:,}", "have": have, "need": nxt,
                             "unit": unit})
    signed_in = _once(cache, "signed_in", lambda: conn.execute(
        "SELECT 1 FROM identities WHERE user_id = ?", (user["id"],)).fetchone() is not None)
    owned = _once(cache, "owned", lambda: conn.execute(
        """SELECT MAX(n) AS n FROM (SELECT COUNT(*) AS n FROM club_members m JOIN club_members o
               ON o.club_id = m.club_id WHERE m.user_id = ? AND m.role = 'owner' GROUP BY m.club_id) x""",
        (user["id"],)).fetchone()["n"] or 0)
    if owned >= FOUNDER_MEMBERS:
        earned.append({"id": "founder", "family": "founder", "icon": "🏛️", "name": "Club founder",
                       "desc": f"Runs a club with {owned} members"})
    earned += _monthly(conn, user, now, cache)
    joined = str(user["created_at"])[:10]
    if signed_in and (BETA_ENDS is None or joined < BETA_ENDS):
        earned.append({"id": "beta", "family": "beta", "icon": "🧪", "name": "Beta tester",
                       "desc": "Played Don't Blunder?? during its beta"})
    if user.get("supporter_since") and (user.get("supporter_badge", 1) or not public):
        earned.append({"id": "supporter", "family": "supporter", "icon": "♥", "name": "Supporter",
                       "desc": "Helps keep Don't Blunder?? running"})
    return {"earned": earned, "next": [] if public else upcoming}


def earned_ids(conn: Connection, user: dict, cache: dict | None = None) -> set[str]:
    return {b["id"] for b in badges(conn, user, cache=cache)["earned"]}
