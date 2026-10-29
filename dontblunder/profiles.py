"""Public names, leaderboards and profile pages.

Only signed-in players appear in public, and each can opt out
(``users.leaderboard``). Public pages use ``users.public_id``, a separate
random id: ``users.id`` must stay private, because older versions stored it in
a cookie that still signs you in.

Names shown in public, in order of preference:

1. a display name the player chose in Settings;
2. their Lichess or Chess.com username (already public on those sites);
3. for Google-only players, first name and initial ("Tom D."), because Google
   gives us the real full name.
"""

from __future__ import annotations

import re
import secrets
import time

from . import badges, storm, trueskill
from .db import Connection

MIN_RATED = 10  # rated attempts before appearing on the rating leaderboard
# The rating leaderboard ranks by TrueSkill's conservative estimate mu - K*sigma:
# a rating the player is ~99.9% likely to be above. You climb by being good
# *and* by the model becoming sure of it, so a lucky streak alone doesn't top it.
CONSERVATIVE_K = 3
PROVISIONAL_SIGMA = 4.0  # matches the "?" shown next to ratings
TOP = 50
PERIODS = {"all": None, "week": 7 * 86400, "day": 86400}
DISPLAY_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.\-]{1,22}[A-Za-z0-9_.]$")
CHESS_SITES = ("lichess", "chesscom")


class SettingsError(ValueError):
    pass


def ensure_public_id(conn: Connection, user_id: str) -> str:
    row = conn.execute("SELECT public_id FROM users WHERE id = ?", (user_id,)).fetchone()
    if row and row["public_id"]:
        return row["public_id"]
    pid = secrets.token_urlsafe(9)
    conn.execute("UPDATE users SET public_id = ? WHERE id = ? AND public_id IS NULL", (pid, user_id))
    conn.commit()
    return conn.execute("SELECT public_id FROM users WHERE id = ?", (user_id,)).fetchone()["public_id"]


def _short(name: str) -> str:
    parts = name.split()
    return f"{parts[0]} {parts[-1][0]}." if len(parts) > 1 else parts[0]


def public_name(user: dict, identities: list[dict]) -> str:
    if user.get("display_name"):
        return user["display_name"]
    for site in CHESS_SITES:
        for i in identities:
            if i["provider"] == site and i["username"]:
                return i["username"]
    for i in identities:
        if i["username"]:
            return _short(i["username"])
    return "Player"


def _identities(conn: Connection, user_ids: list[str]) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {u: [] for u in user_ids}
    if not user_ids:
        return out
    marks = ",".join("?" * len(user_ids))
    for r in conn.execute(
            f"""SELECT user_id, provider, username FROM identities WHERE user_id IN ({marks})
                ORDER BY created_at""", user_ids):
        out[r["user_id"]].append(r)
    return out


# Players who may appear in public: signed in, not opted out, not blocked.
PUBLIC_USERS = ("SELECT id FROM users WHERE leaderboard = 1 AND blocked_at IS NULL "
                "AND id IN (SELECT user_id FROM identities)")


def _entries(conn: Connection, rows: list[dict], value_key: str, me: dict | None,
             start_rank: int = 1) -> list[dict]:
    ids = _identities(conn, [r["id"] for r in rows])
    out = []
    for rank, r in enumerate(rows, start_rank):
        out.append({
            "rank": rank, "name": public_name(r, ids[r["id"]]),
            "player": r["public_id"] or ensure_public_id(conn, r["id"]),
            "value": r[value_key], "you": bool(me and me["id"] == r["id"]), "supporter": shows_badge(r),
            **({"elo": r["elo"], "sd": r["sd"], "attempts": r["attempts"],
                "provisional": r["sigma"] > PROVISIONAL_SIGMA} if value_key == "score"
               else {"current": r["current_streak"]} if value_key == "best_streak"
               else {"runs": r["runs"]}),
        })
    return out


# A club's members appear on its boards even if they've opted out of public ones:
# joining is opting in. Blocked players never appear.
CLUB_USERS = ("SELECT m.user_id FROM club_members m JOIN users b ON b.id = m.user_id "
              "WHERE m.club_id = ? AND b.blocked_at IS NULL")


def _population(club_id: str | None) -> tuple[str, tuple]:
    return (CLUB_USERS, (club_id,)) if club_id else (PUBLIC_USERS, ())


def shows_badge(user: dict) -> bool:
    """Donors get a supporter badge next to their name, unless they've hidden it."""
    return bool(user.get("supporter_since") and user.get("supporter_badge", 1))


def rating_board(conn: Connection, me: dict | None = None, top: int = TOP,
                 club_id: str | None = None) -> dict:
    who, args = _population(club_id)
    min_rated = 1 if club_id else MIN_RATED  # a club wants to see everyone who's played
    rows = conn.execute(
        f"""SELECT * FROM users WHERE id IN ({who}) AND attempts >= ?
            ORDER BY mu - ? * sigma DESC, attempts DESC""",
        (*args, min_rated, CONSERVATIVE_K)).fetchall()
    for r in rows:
        r.update(rating_numbers(r["mu"], r["sigma"]))
    entries = _entries(conn, rows[:top], "score", me)
    you = None
    if me:
        mine = next((i for i, r in enumerate(rows) if r["id"] == me["id"]), None)
        if mine is not None and mine >= top:
            you = _entries(conn, [rows[mine]], "score", me, mine + 1)[0]
    return {"entries": entries, "you": you, "total": len(rows), "min_attempts": min_rated,
            "k": CONSERVATIVE_K}


def rating_numbers(mu: float, sigma: float) -> dict:
    """Rating, its uncertainty and the leaderboard score, in rating points."""
    return {"elo": round(trueskill.to_elo(mu)), "sd": round(sigma * trueskill.ELO_PER_MU),
            "score": round(trueskill.to_elo(mu - CONSERVATIVE_K * sigma))}


def storm_board(conn: Connection, period: str = "all", me: dict | None = None,
                top: int = TOP, now: float | None = None, club_id: str | None = None) -> dict:
    who, args = _population(club_id)
    since = PERIODS.get(period, None)
    cutoff = (now or time.time()) - since if since else 0.0
    rows = conn.execute(
        f"""SELECT u.*, b.best, b.runs FROM users u JOIN (
                SELECT user_id, MAX(solved) AS best, COUNT(*) AS runs FROM storm_runs
                WHERE ended_at IS NOT NULL AND started_at >= ? GROUP BY user_id
            ) b ON b.user_id = u.id
            WHERE u.id IN ({who}) AND b.best > 0
            ORDER BY b.best DESC, b.runs ASC""", (cutoff, *args)).fetchall()
    entries = _entries(conn, rows[:top], "best", me)
    you = None
    if me:
        mine = next((i for i, r in enumerate(rows) if r["id"] == me["id"]), None)
        if mine is not None and mine >= top:
            you = _entries(conn, [rows[mine]], "best", me, mine + 1)[0]
    return {"entries": entries, "you": you, "total": len(rows), "period": period}


def streak_board(conn: Connection, me: dict | None = None, top: int = TOP,
                 club_id: str | None = None) -> dict:
    """Longest runs of rated puzzles passed in a row; ties go to whoever got there first."""
    who, args = _population(club_id)
    rows = conn.execute(
        f"""SELECT * FROM users WHERE id IN ({who}) AND best_streak > 0
            ORDER BY best_streak DESC, best_streak_at ASC""", args).fetchall()
    entries = _entries(conn, rows[:top], "best_streak", me)
    you = None
    if me:
        mine = next((i for i, r in enumerate(rows) if r["id"] == me["id"]), None)
        if mine is not None and mine >= top:
            you = _entries(conn, [rows[mine]], "best_streak", me, mine + 1)[0]
    return {"entries": entries, "you": you, "total": len(rows)}


def _rank(board: dict, me: dict) -> int | None:
    if board["you"]:
        return board["you"]["rank"]
    return next((e["rank"] for e in board["entries"] if e["you"]), None)


def profile(conn: Connection, user: dict, private: bool) -> dict:
    """A player's profile. ``private``: their own view, with everything."""
    ids = conn.execute(
        "SELECT provider, username, rating FROM identities WHERE user_id = ? ORDER BY created_at",
        (user["id"],)).fetchall()
    rating = trueskill.Rating(user["mu"], user["sigma"])
    history, extremes = rating_history(conn, user["id"])
    records = storm.records(conn, user)
    out = {
        "name": public_name(user, ids),
        "supporter": shows_badge(user),
        "signed_in": bool(ids),
        "since": str(user["created_at"])[:10],
        "rating": {"elo": rating.elo, "provisional": user["sigma"] > PROVISIONAL_SIGMA,
                   "sigma_elo": round(user["sigma"] * trueskill.ELO_PER_MU),
                   "score": rating_numbers(user["mu"], user["sigma"])["score"],
                   "k": CONSERVATIVE_K},
        "attempts": user["attempts"], "passes": user["passes"],
        "history": history,  # [{n, elo, sd}]: rating and its uncertainty after n puzzles
        **extremes,
        "storm": {k: records[k] for k in ("all_time", "today", "runs")},
        "streak": {"current": user["current_streak"], "best": user["best_streak"],
                   "best_at": user["best_streak_at"]},
        "accounts": [{"provider": i["provider"], "username": i["username"]}
                     for i in ids if i["provider"] in CHESS_SITES],
    }
    out["badges"] = badges.badges(conn, user, public=not private)
    if ids and user["leaderboard"]:
        out["ranks"] = {"rating": _rank(rating_board(conn, user), user),
                        "storm": _rank(storm_board(conn, "all", user), user),
                        "streak": _rank(streak_board(conn, user), user) if user["best_streak"] else None}
    if not private:
        return out

    out["accounts"] = [{"provider": i["provider"], "username": i["username"]} for i in ids]
    out["leaderboard"] = bool(user["leaderboard"])
    out["is_supporter"] = bool(user["supporter_since"])  # even if the badge is hidden
    out["supporter_badge"] = bool(user["supporter_badge"])
    out["display_name"] = user["display_name"]
    out["default_name"] = public_name({**user, "display_name": None}, ids)
    out["player"] = ensure_public_id(conn, user["id"]) if ids else None
    out["clocks"] = conn.execute(
        """SELECT COALESCE(clock_mode, 'varied') AS mode, COUNT(*) AS n,
                  SUM(CASE WHEN outcome = 'pass' THEN 1 ELSE 0 END) AS passes,
                  AVG(CASE WHEN outcome = 'pass' THEN time_used END) AS pass_time
           FROM attempts WHERE user_id = ? AND rated = 1
           GROUP BY COALESCE(clock_mode, 'varied') ORDER BY n DESC""", (user["id"],)).fetchall()
    for c in out["clocks"]:
        c["pass_time"] = round(c["pass_time"], 1) if c["pass_time"] is not None else None
    out["recent"] = conn.execute(
        """SELECT a.outcome, a.time_limit, a.time_used, a.timed_out, a.rated, p.blunder_san,
                  p.game_url, p.id AS position_id,
                  (SELECT san FROM position_moves m WHERE m.position_id = a.position_id
                   AND m.uci = a.uci) AS played
           FROM attempts a JOIN positions p ON p.id = a.position_id
           WHERE a.user_id = ? ORDER BY a.id DESC LIMIT 10""", (user["id"],)).fetchall()
    out["storm"]["recent"] = conn.execute(
        """SELECT solved, mistakes, best_streak, started_at FROM storm_runs
           WHERE user_id = ? AND ended_at IS NOT NULL ORDER BY started_at DESC LIMIT 5""",
        (user["id"],)).fetchall()
    out["your_puzzles"] = conn.execute(
        "SELECT COUNT(*) AS n FROM user_positions WHERE user_id = ?", (user["id"],)).fetchone()["n"]
    return out


def _point(n: int, mu: float, sigma: float) -> dict:
    return {"n": n, "elo": round(trueskill.to_elo(mu)), "sd": round(sigma * trueskill.ELO_PER_MU)}


def rating_history(conn: Connection, user_id: str, limit: int = 300) -> tuple[list[dict], dict]:
    """The last ``limit`` rated attempts as points (with the rating before the first
    of them), and the all-time peak and lowest ratings.

    ``sd`` is TrueSkill's uncertainty (sigma) in rating points: it shrinks as the
    model learns how strong the player is."""
    total = conn.execute("SELECT COUNT(*) AS n FROM attempts WHERE user_id = ? AND rated = 1",
                         (user_id,)).fetchone()["n"]
    if not total:
        return [], {"peak": None, "lowest": None}
    rows = conn.execute(
        """SELECT user_mu_before, user_sigma_before, user_mu_after, user_sigma_after
           FROM attempts WHERE user_id = ? AND rated = 1 ORDER BY id DESC LIMIT ?""",
        (user_id, limit)).fetchall()[::-1]
    first = total - len(rows)
    points = [_point(first, rows[0]["user_mu_before"], rows[0]["user_sigma_before"])] + [
        _point(first + i + 1, r["user_mu_after"], r["user_sigma_after"]) for i, r in enumerate(rows)]
    ext = conn.execute(
        """SELECT MAX(user_mu_after) AS hi, MIN(user_mu_after) AS lo,
                  (SELECT user_mu_before FROM attempts WHERE user_id = ? AND rated = 1
                   ORDER BY id LIMIT 1) AS start
           FROM attempts WHERE user_id = ? AND rated = 1""", (user_id, user_id)).fetchone()
    elo = lambda mu: round(trueskill.to_elo(mu))  # noqa: E731
    return points, {"peak": elo(max(ext["hi"], ext["start"])),
                    "lowest": elo(min(ext["lo"], ext["start"]))}


def public_profile(conn: Connection, public_id: str) -> dict | None:
    user = conn.execute(
        f"SELECT * FROM users WHERE public_id = ? AND id IN ({PUBLIC_USERS})",
        (public_id,)).fetchone()
    return profile(conn, user, private=False) if user else None


def update_settings(conn: Connection, user: dict, leaderboard: bool | None = None,
                    display_name: str | None = None, clear_name: bool = False,
                    supporter_badge: bool | None = None) -> None:
    if leaderboard is not None:
        conn.execute("UPDATE users SET leaderboard = ? WHERE id = ?", (int(leaderboard), user["id"]))
    if supporter_badge is not None:
        conn.execute("UPDATE users SET supporter_badge = ? WHERE id = ?", (int(supporter_badge), user["id"]))
    if clear_name:
        conn.execute("UPDATE users SET display_name = NULL WHERE id = ?", (user["id"],))
    elif display_name is not None:
        name = " ".join(display_name.split())
        if not DISPLAY_NAME.match(name):
            raise SettingsError("Names are 3–24 letters, numbers, spaces, dots, dashes or "
                                "underscores, starting with a letter or number.")
        conn.execute("UPDATE users SET display_name = ? WHERE id = ?", (name, user["id"]))
    conn.commit()
