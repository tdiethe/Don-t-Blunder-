"""The admin area: puzzles, players, imports and mining, and an audit log.

Admins are listed in the ADMINS environment variable as ``provider:username``
pairs, e.g. ``ADMINS=lichess:tdiethe``. Only Lichess accounts qualify, because
their usernames are unique. Nothing a request does can make someone an admin. A player is an admin while signed in with a listed account.
"""

from __future__ import annotations

import datetime as dt
import logging
import math
import os
import statistics
import time

from . import imports, profiles, service, timemodel, trueskill
from .db import Connection
from .grading import classify

logger = logging.getLogger("dontblunder")  # (``log`` is the audit log, below)

ADMIN_SITES = ("lichess",)
PAGE = 50
SETTLED_SIGMA = 4.0  # a puzzle's rating is "settled" below this (matches players' "?")
# Puzzle list columns an admin can sort by, with each one's natural first direction.
PUZZLE_SORTS = {
    "id": ("id", "desc"),
    "loss": ("blunder_loss", "desc"),
    "game": ("LOWER(COALESCE(white, '')) || ' ' || LOWER(COALESCE(black, ''))", "asc"),
    "source": ("source", "asc"),
    "rating": ("mu", "desc"),
    "sd": ("sigma", "desc"),
    "low": ("mu - 2 * sigma", "desc"),  # rating − 2σ: a level the puzzle is ~97.5% sure to be above
    "played": ("attempts", "desc"),
    # Unplayed puzzles have no success rate: they go last whichever way round.
    "safe": ("CASE WHEN attempts > 0 THEN 1.0 * passes / attempts END", "asc"),
    "status": ("disabled", "desc"),
}


def _puzzle_order(sort: str, direction: str) -> str:
    expr, natural = PUZZLE_SORTS.get(sort, PUZZLE_SORTS["id"])
    d = "ASC" if (direction or natural).lower() == "asc" else "DESC"
    nulls_last = f"CASE WHEN {expr} IS NULL THEN 1 ELSE 0 END, " if sort == "safe" else ""
    return f"{nulls_last}{expr} {d}, id DESC"


USER_SORTS = {
    "newest": "u.created_at DESC",
    "rating": "u.mu DESC",
    "score": "u.mu - 3 * u.sigma DESC",
    "attempts": "u.attempts DESC",
}


class AdminError(ValueError):
    pass


def parse_admins(value: str) -> tuple[set[tuple[str, str]], list[str]]:
    """``ADMINS`` → ({(provider, username)}, [ignored entries])."""
    valid, ignored = set(), []
    for item in (value or "").split(","):
        item = item.strip()
        if not item:
            continue
        provider, _, name = item.partition(":")
        if provider.lower() in ADMIN_SITES and name.strip():
            valid.add((provider.lower(), name.strip().lower()))
        else:
            ignored.append(item)
    return valid, ignored


_warned: set[str] = set()


def admins_from_env(env=os.environ) -> set[tuple[str, str]]:
    valid, ignored = parse_admins(env.get("ADMINS", ""))
    for item in ignored:
        if item not in _warned:  # once per instance, in the Vercel logs
            _warned.add(item)
            logger.warning("ADMINS: ignoring %r: write it as lichess:<username>", item)
    return valid


def is_admin(conn: Connection, user: dict | None, env=os.environ) -> bool:
    admins = admins_from_env(env)
    if not user or not admins:
        return False
    return any((i["provider"], (i["username"] or "").lower()) in admins
               for i in conn.execute("SELECT provider, username FROM identities WHERE user_id = ?",
                                     (user["id"],)))


def _log(conn: Connection, admin: dict, action: str, target, detail: str | None = None) -> None:
    conn.execute("INSERT INTO admin_log (admin_id, action, target, detail, at) VALUES (?,?,?,?,?)",
                 (admin["id"], action, str(target), detail, time.time()))


def _since(conn: Connection, seconds: float):
    """A parameter for comparing with CURRENT_TIMESTAMP columns (UTC) on either backend."""
    t = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None) - dt.timedelta(seconds=seconds)
    return t if conn.dialect == "postgres" else t.strftime("%Y-%m-%d %H:%M:%S")


def _names(conn: Connection, user_ids: list[str]) -> dict[str, str]:
    """Names to show admins: the public name, or "Guest"."""
    ids = profiles._identities(conn, list(set(user_ids)))
    users = {u: conn.execute("SELECT * FROM users WHERE id = ?", (u,)).fetchone() for u in ids}
    return {u: profiles.public_name(users[u], ids[u]) if ids[u] else "Guest" for u in ids}


def _elo(mu: float) -> int:
    return round(trueskill.to_elo(mu))


def _sd(sigma: float) -> int:
    return round(sigma * trueskill.ELO_PER_MU)


def _one(conn: Connection, sql: str, params=()) -> int:
    return conn.execute(sql, params).fetchone()["n"] or 0


# ---------------------------------------------------------------------------
# Overview

def overview(conn: Connection) -> dict:
    now = time.time()
    day, week = _since(conn, 86400), _since(conn, 7 * 86400)
    by_source = conn.execute(
        """SELECT source, COUNT(*) AS n, SUM(CASE WHEN disabled = 0 THEN 1 ELSE 0 END) AS active
           FROM positions GROUP BY source ORDER BY n DESC""").fetchall()
    p = conn.execute(
        """SELECT COUNT(*) AS total, SUM(CASE WHEN disabled = 0 THEN 1 ELSE 0 END) AS active,
                  SUM(CASE WHEN attempts = 0 THEN 1 ELSE 0 END) AS unplayed,
                  SUM(CASE WHEN sigma <= ? THEN 1 ELSE 0 END) AS settled,
                  SUM(attempts) AS attempts, SUM(passes) AS passes
           FROM positions""", (SETTLED_SIGMA,)).fetchone()
    return {
        "puzzles": {
            "total": p["total"] or 0, "active": p["active"] or 0,
            "disabled": (p["total"] or 0) - (p["active"] or 0),
            "unplayed": p["unplayed"] or 0, "settled": p["settled"] or 0,
            "pass_rate": round((p["passes"] or 0) / p["attempts"], 3) if p["attempts"] else None,
            "by_source": by_source,
            "added_day": _one(conn, "SELECT COUNT(*) AS n FROM positions WHERE created_at >= ?", (day,)),
        },
        "players": {
            "total": _one(conn, "SELECT COUNT(*) AS n FROM users"),
            "signed_in": _one(conn, "SELECT COUNT(DISTINCT user_id) AS n FROM identities"),
            "blocked": _one(conn, "SELECT COUNT(*) AS n FROM users WHERE blocked_at IS NOT NULL"),
            "supporters": _one(conn, "SELECT COUNT(*) AS n FROM users WHERE supporter_since IS NOT NULL"),
            "clubs": _one(conn, "SELECT COUNT(*) AS n FROM clubs"),
            "in_clubs": _one(conn, "SELECT COUNT(DISTINCT user_id) AS n FROM club_members"),
            "active_week": _one(conn, "SELECT COUNT(DISTINCT user_id) AS n FROM attempts WHERE created_at >= ?",
                                (week,)),
            "active_day": _one(conn, "SELECT COUNT(DISTINCT user_id) AS n FROM attempts WHERE created_at >= ?",
                               (day,)),
            # New in the last 24 hours / 7 days: every new player (guests included),
            # and how many signed in for the first time.
            "new_day": _one(conn, "SELECT COUNT(*) AS n FROM users WHERE created_at >= ?", (day,)),
            "new_week": _one(conn, "SELECT COUNT(*) AS n FROM users WHERE created_at >= ?", (week,)),
            "signed_up_day": _one(conn, """SELECT COUNT(*) AS n FROM (SELECT user_id FROM identities
                                           GROUP BY user_id HAVING MIN(created_at) >= ?) x""", (day,)),
        },
        "activity": {
            "attempts_day": _one(conn, "SELECT COUNT(*) AS n FROM attempts WHERE created_at >= ? AND outcome <> 'skip'", (day,)),
            "attempts_week": _one(conn, "SELECT COUNT(*) AS n FROM attempts WHERE created_at >= ? AND outcome <> 'skip'", (week,)),
            "attempts_total": _one(conn, "SELECT COUNT(*) AS n FROM attempts WHERE outcome <> 'skip'"),
            "storm_day": _one(conn, "SELECT COUNT(*) AS n FROM storm_runs WHERE started_at >= ?",
                              (now - 86400,)),
            "storm_week": _one(conn, "SELECT COUNT(*) AS n FROM storm_runs WHERE started_at >= ?",
                               (now - 7 * 86400,)),
        },
        "imports": import_counts(conn),
        "feedback_new": _one(conn, "SELECT COUNT(*) AS n FROM feedback WHERE status = 'new'"),
        "storage": storage(conn, p["total"] or 0),
    }


def storage(conn: Connection, puzzles: int) -> dict:
    """Database size, for watching hosting limits (Neon's free plan stores 0.5 GB)."""
    if conn.dialect == "postgres":
        size = _one(conn, "SELECT pg_database_size(current_database()) AS n")
    else:
        size = _one(conn, "SELECT page_count * page_size AS n FROM pragma_page_count(), pragma_page_size()")
    return {"bytes": size, "per_puzzle": round(size / puzzles) if puzzles else None}


# ---------------------------------------------------------------------------
# Puzzles

def puzzles(conn: Connection, q: str = "", source: str = "", status: str = "",
            sort: str = "id", direction: str = "", offset: int = 0, limit: int = PAGE) -> dict:
    where, params = ["1 = 1"], []
    q = (q or "").strip()
    if q.isdigit():
        where.append("id = ?")
        params.append(int(q))
    elif q:
        where.append("(LOWER(white) LIKE ? OR LOWER(black) LIKE ? OR LOWER(game_url) LIKE ?)")
        params += [f"%{q.lower()}%"] * 3
    if source:
        where.append("source = ?")
        params.append(source)
    if status == "disabled":
        where.append("disabled = 1")
    elif status == "active":
        where.append("disabled = 0")
    elif status == "unplayed":
        where.append("attempts = 0")
    w = " AND ".join(where)
    total = _one(conn, f"SELECT COUNT(*) AS n FROM positions WHERE {w}", params)
    rows = conn.execute(
        f"""SELECT id, fen, blunder_san, blunder_loss, source, white, black, mover_elo, n_legal,
                   n_ok, mu, sigma, attempts, passes, disabled, created_at
            FROM positions WHERE {w} ORDER BY {_puzzle_order(sort, direction)}
            LIMIT ? OFFSET ?""", params + [min(limit, 200), max(offset, 0)]).fetchall()
    for r in rows:
        r.update(elo=_elo(r["mu"]), sd=_sd(r["sigma"]), created_at=str(r["created_at"])[:16],
                 pass_rate=round(r["passes"] / r["attempts"], 3) if r["attempts"] else None)
        del r["mu"], r["sigma"]
    return {"total": total, "offset": offset, "rows": rows,
            "sources": [r["source"] for r in conn.execute(
                "SELECT DISTINCT source FROM positions ORDER BY source")]}


def puzzle(conn: Connection, position_id: int) -> dict | None:
    pos = conn.execute("SELECT * FROM positions WHERE id = ?", (position_id,)).fetchone()
    if pos is None:
        return None
    moves = conn.execute(
        "SELECT uci, san, cp, mate, win, loss FROM position_moves WHERE position_id = ? ORDER BY loss, win DESC",
        (position_id,)).fetchall()
    for m in moves:
        m["classification"] = classify(m["loss"]).value
    rated = conn.execute(
        """SELECT pos_mu_before, pos_sigma_before, pos_mu_after, pos_sigma_after
           FROM attempts WHERE position_id = ? AND rated = 1 ORDER BY id""", (position_id,)).fetchall()
    history = ([{"n": 0, "elo": _elo(rated[0]["pos_mu_before"]), "sd": _sd(rated[0]["pos_sigma_before"])}] +
               [{"n": i + 1, "elo": _elo(r["pos_mu_after"]), "sd": _sd(r["pos_sigma_after"])}
                for i, r in enumerate(rated)]) if rated else []
    played = {r["uci"]: r for r in conn.execute(
        """SELECT uci, COUNT(*) AS n, AVG(time_used) AS avg_time,
                  SUM(CASE WHEN timed_out = 1 THEN 1 ELSE 0 END) AS late
           FROM attempts WHERE position_id = ? AND uci <> '' GROUP BY uci""", (position_id,))}
    for m in moves:
        p = played.get(m["uci"])
        m["played"] = p["n"] if p else 0
        m["avg_time"] = round(p["avg_time"], 1) if p and p["avg_time"] is not None else None
    recent = conn.execute(
        """SELECT a.id, a.uci, a.outcome, a.rated, a.time_limit, a.time_used, a.timed_out,
                  a.clock_mode, a.created_at, a.user_mu_before, u.public_id, u.id AS user_id
           FROM attempts a JOIN users u ON u.id = a.user_id
           WHERE a.position_id = ? ORDER BY a.id DESC LIMIT 25""", (position_id,)).fetchall()
    sans = {m["uci"]: m["san"] for m in moves}
    names = _names(conn, [a["user_id"] for a in recent])
    for a in recent:
        a.update(player=a["public_id"] or profiles.ensure_public_id(conn, a["user_id"]),
                 name=names[a["user_id"]],
                 played=sans.get(a["uci"]), user_elo=_elo(a["user_mu_before"]) if a["user_mu_before"] else None,
                 created_at=str(a["created_at"])[:16])
        for k in ("public_id", "user_id", "user_mu_before"):
            del a[k]
    out = {k: pos[k] for k in ("id", "fen", "blunder_uci", "blunder_san", "blunder_loss", "best_win",
                               "n_legal", "n_ok", "source", "game_url", "ply", "white", "black",
                               "mover_elo", "time_control", "clock_seconds", "occurrences",
                               "engine_depth", "attempts", "passes", "disabled")}
    out.update(
        created_at=str(pos["created_at"])[:16], elo=_elo(pos["mu"]), sd=_sd(pos["sigma"]),
        last_move=service.last_move(pos),
        timeouts=_one(conn, """SELECT COUNT(*) AS n FROM attempts
                               WHERE position_id = ? AND uci = '' AND outcome <> 'skip'""",
                      (position_id,)),
        skips=_one(conn, "SELECT COUNT(*) AS n FROM attempts WHERE position_id = ? AND outcome = 'skip'",
                   (position_id,)),
        storm_seen=_one(conn, "SELECT COUNT(*) AS n FROM storm_moves WHERE position_id = ?", (position_id,)),
        imported_by=_one(conn, "SELECT COUNT(*) AS n FROM user_positions WHERE position_id = ?", (position_id,)),
        moves=moves, history=history, recent=recent,
        log=_log_for(conn, f"puzzle:{position_id}"),
    )
    return out


def set_puzzle_disabled(conn: Connection, admin: dict, position_id: int, disabled: bool,
                        reason: str = "") -> None:
    if conn.execute("SELECT 1 FROM positions WHERE id = ?", (position_id,)).fetchone() is None:
        raise AdminError("no such puzzle")
    conn.execute("UPDATE positions SET disabled = ? WHERE id = ?", (int(disabled), position_id))
    _log(conn, admin, "disable_puzzle" if disabled else "enable_puzzle", f"puzzle:{position_id}",
         reason.strip() or None)
    conn.commit()


# ---------------------------------------------------------------------------
# Players

def _user_by_public(conn: Connection, public_id: str) -> dict:
    user = conn.execute("SELECT * FROM users WHERE public_id = ?", (public_id,)).fetchone()
    if user is None:
        raise AdminError("no such player")
    return user


def users(conn: Connection, q: str = "", status: str = "", sort: str = "newest",
          offset: int = 0, limit: int = PAGE) -> dict:
    where, params = ["1 = 1"], []
    q = (q or "").strip().lower()
    if q:
        where.append("""(LOWER(COALESCE(u.display_name, '')) LIKE ? OR u.public_id = ? OR u.id IN (
                         SELECT user_id FROM identities WHERE LOWER(COALESCE(username, '')) LIKE ?))""")
        params += [f"%{q}%", q, f"%{q}%"]
    if status == "blocked":
        where.append("u.blocked_at IS NOT NULL")
    elif status == "signed_in":
        where.append("u.id IN (SELECT user_id FROM identities)")
    elif status == "guests":
        where.append("u.id NOT IN (SELECT user_id FROM identities)")
    w = " AND ".join(where)
    total = _one(conn, f"SELECT COUNT(*) AS n FROM users u WHERE {w}", params)
    rows = conn.execute(
        f"""SELECT u.* FROM users u WHERE {w} ORDER BY {USER_SORTS.get(sort, USER_SORTS['newest'])}
            LIMIT ? OFFSET ?""", params + [min(limit, 200), max(offset, 0)]).fetchall()
    ids = profiles._identities(conn, [r["id"] for r in rows])
    out = []
    for r in rows:
        nums = profiles.rating_numbers(r["mu"], r["sigma"])
        out.append({
            "player": r["public_id"] or profiles.ensure_public_id(conn, r["id"]),
            "name": profiles.public_name(r, ids[r["id"]]) if ids[r["id"]] else "Guest",
            "accounts": [{"provider": i["provider"], "username": i["username"]} for i in ids[r["id"]]],
            **nums, "attempts": r["attempts"], "passes": r["passes"],
            "blocked": r["blocked_at"] is not None, "created_at": str(r["created_at"])[:16],
        })
    return {"total": total, "offset": offset, "rows": out}


def user(conn: Connection, public_id: str) -> dict:
    u = _user_by_public(conn, public_id)
    out = profiles.profile(conn, u, private=True)
    passes = [r["time_used"] for r in conn.execute(
        "SELECT time_used FROM attempts WHERE user_id = ? AND rated = 1 AND outcome = 'pass'",
        (u["id"],)) if r["time_used"] is not None]
    rated = _one(conn, "SELECT COUNT(*) AS n FROM attempts WHERE user_id = ? AND rated = 1", (u["id"],))
    out.update(
        player=public_id, blocked=u["blocked_at"] is not None, blocked_at=u["blocked_at"],
        blocked_reason=u["blocked_reason"], is_admin=is_admin(conn, u),
        leaderboard=bool(u["leaderboard"]), supporter_since=u["supporter_since"],
        # Signals worth a look when someone is reported for cheating.
        signals={
            "rated": rated,
            "pass_rate": round(len(passes) / rated, 3) if rated else None,
            "median_pass_time": round(statistics.median(passes), 1) if passes else None,
            "fast_passes": sum(1 for t in passes if t < 3.0),
            "storm_best": out["storm"]["all_time"],
            "imports": _one(conn, "SELECT COUNT(*) AS n FROM imports WHERE user_id = ?", (u["id"],)),
            # Pausing sets a puzzle aside unrated: lots of skips can mean dodging hard ones.
            "skips": _one(conn, "SELECT COUNT(*) AS n FROM attempts WHERE user_id = ? AND outcome = 'skip'",
                          (u["id"],)),
        },
        log=_log_for(conn, f"player:{public_id}"),
    )
    return out


ATTEMPTS_PAGE = 25


def user_attempts(conn: Connection, public_id: str, offset: int = 0, limit: int = ATTEMPTS_PAGE) -> dict:
    """Every puzzle a player has tried, newest first, a page at a time."""
    u = _user_by_public(conn, public_id)
    total = _one(conn, "SELECT COUNT(*) AS n FROM attempts WHERE user_id = ?", (u["id"],))
    rows = conn.execute(
        """SELECT a.id, a.position_id, a.outcome, a.loss, a.rated, a.timed_out, a.time_used, a.time_limit,
                  a.selection, a.clock_mode, a.created_at,
                  (SELECT san FROM position_moves m WHERE m.position_id = a.position_id AND m.uci = a.uci) AS played,
                  (SELECT san FROM position_moves m WHERE m.position_id = a.position_id
                   ORDER BY m.loss, m.win DESC LIMIT 1) AS best
           FROM attempts a WHERE a.user_id = ? ORDER BY a.id DESC LIMIT ? OFFSET ?""",
        (u["id"], limit, max(offset, 0))).fetchall()
    for r in rows:
        r["created_at"] = str(r["created_at"])
        r["loss"] = round(r["loss"], 1) if r["loss"] is not None else None
    return {"rows": rows, "total": total, "offset": max(offset, 0), "limit": limit}


def rerate(conn: Connection, admin: dict) -> dict:
    """Replay every rated attempt under the current time model (see service.rerate)."""
    summary = service.rerate(conn)
    _log(conn, admin, "rerate", "ratings",
         f"{summary['attempts']} attempts replayed; γ {summary['gamma_before']['elo']} → "
         f"{summary['gamma_after']['elo']} per doubling")
    conn.commit()
    return summary


def priors_status(conn: Connection) -> dict:
    """The puzzle-prior model (priors.py): its latest fit, and whether it's on."""
    from . import priors
    applied = conn.execute("SELECT COUNT(*) AS n FROM positions WHERE prior_mu IS NOT NULL").fetchone()["n"]
    return {"enabled": priors.enabled(conn), "applied": applied, "report": priors.latest(conn)}


def set_priors(conn: Connection, admin: dict, on: bool) -> dict:
    """Switch feature priors on or off. The daily fit applies (or clears) them."""
    from . import priors
    priors.set_enabled(conn, on)
    _log(conn, admin, "priors", "ratings", "feature priors on" if on else "feature priors off")
    conn.commit()
    return priors_status(conn)


def set_supporter(conn: Connection, admin: dict, public_id: str, on: bool, note: str = "") -> None:
    """Mark a player as a donor (they get a supporter badge), or unmark them."""
    u = _user_by_public(conn, public_id)
    if on and not u["supporter_since"]:
        conn.execute("UPDATE users SET supporter_since = ? WHERE id = ?", (time.time(), u["id"]))
    elif not on:
        conn.execute("UPDATE users SET supporter_since = NULL WHERE id = ?", (u["id"],))
    _log(conn, admin, "supporter" if on else "unsupporter", f"player:{public_id}", note.strip() or None)
    conn.commit()


def block(conn: Connection, admin: dict, public_id: str, reason: str) -> None:
    u = _user_by_public(conn, public_id)
    if not (reason or "").strip():
        raise AdminError("Say why (it's kept in the admin log).")
    if is_admin(conn, u):
        raise AdminError("Admins can't be blocked here: remove them from ADMINS first.")
    conn.execute("UPDATE users SET blocked_at = ?, blocked_reason = ? WHERE id = ?",
                 (time.time(), reason.strip(), u["id"]))
    # Sessions stay: signed out, they'd just carry on as a new guest, while signed
    # in they see that the account is blocked (see app.current_user).
    _log(conn, admin, "block", f"player:{public_id}", reason.strip())
    conn.commit()


def unblock(conn: Connection, admin: dict, public_id: str, reason: str = "") -> None:
    u = _user_by_public(conn, public_id)
    conn.execute("UPDATE users SET blocked_at = NULL, blocked_reason = NULL WHERE id = ?", (u["id"],))
    _log(conn, admin, "unblock", f"player:{public_id}", reason.strip() or None)
    conn.commit()


# ---------------------------------------------------------------------------
# Imports and mining

def import_counts(conn: Connection) -> dict:
    counts = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) AS n FROM imports GROUP BY status")}
    oldest = conn.execute("SELECT MIN(requested_at) AS t FROM imports WHERE status = 'queued'").fetchone()["t"]
    done = [r["finished_at"] - r["started_at"] for r in conn.execute(
        """SELECT started_at, finished_at FROM imports WHERE status = 'done'
           AND started_at IS NOT NULL AND finished_at IS NOT NULL ORDER BY id DESC LIMIT 50""")]
    return {
        **{s: counts.get(s, 0) for s in ("queued", "running", "done", "failed")},
        "games_queued": _one(conn, "SELECT SUM(max_games) AS n FROM imports WHERE status IN ('queued', 'running')"),
        "oldest_wait": round(time.time() - oldest) if oldest else None,
        "typical_seconds": round(statistics.median(done)) if done else None,
        "worker_on_demand": imports.dispatch_configured(),
    }


def imports_view(conn: Connection, status: str = "", offset: int = 0, limit: int = PAGE) -> dict:
    where = "WHERE i.status = ?" if status else ""
    params = [status] if status else []
    rows = conn.execute(
        f"""SELECT i.*, u.public_id, u.id AS uid FROM imports i JOIN users u ON u.id = i.user_id {where}
            ORDER BY CASE i.status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 ELSE 2 END, i.id DESC
            LIMIT ? OFFSET ?""", params + [min(limit, 200), max(offset, 0)]).fetchall()
    names = _names(conn, [r["uid"] for r in rows])
    for r in rows:
        r["player"] = r["public_id"] or profiles.ensure_public_id(conn, r["uid"])
        r["name"] = names[r["uid"]]
        for k in ("public_id", "uid", "user_id"):
            del r[k]
    mining = conn.execute(
        """SELECT source_file, games_seen, puzzles_added, finished, updated_at FROM ingest_runs
           WHERE source_file NOT LIKE ? ORDER BY updated_at DESC LIMIT 24""",
        ("import:%",)).fetchall()  # a literal % would clash with psycopg's placeholders
    for m in mining:
        m["updated_at"] = str(m["updated_at"])[:16]
        m["finished"] = bool(m["finished"])
    return {"counts": import_counts(conn), "rows": rows, "mining": mining}


def retry_import(conn: Connection, admin: dict, import_id: int) -> None:
    row = conn.execute(
        """UPDATE imports SET status = 'queued', error = NULL, started_at = NULL, finished_at = NULL
           WHERE id = ? AND status = 'failed' RETURNING id""", (import_id,)).fetchone()
    if row is None:
        raise AdminError("Only failed imports can be retried.")
    _log(conn, admin, "retry_import", f"import:{import_id}")
    conn.commit()


def cancel_import(conn: Connection, admin: dict, import_id: int) -> None:
    row = conn.execute(
        """UPDATE imports SET status = 'failed', error = 'Cancelled by an admin.', finished_at = ?
           WHERE id = ? AND status = 'queued' RETURNING id""", (time.time(), import_id)).fetchone()
    if row is None:
        raise AdminError("Only queued imports can be cancelled.")
    _log(conn, admin, "cancel_import", f"import:{import_id}")
    conn.commit()


def start_worker(conn: Connection, admin: dict) -> bool:
    started = imports.dispatch_worker()
    _log(conn, admin, "start_worker", "imports", "started" if started else "not configured or failed")
    conn.commit()
    return started


# ---------------------------------------------------------------------------
# Model calibration

CALIBRATION_BINS = 10
CALIBRATION_LIMIT = 20000  # most recent rated attempts considered


def _wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    """95% interval for a success rate of k out of n."""
    if n == 0:
        return 0.0, 1.0
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return max(centre - half, 0.0), min(centre + half, 1.0)


def calibration(conn: Connection, days: float | None = None) -> dict:
    """Are predicted pass chances right? Each rated attempt's prediction is
    recomputed from the ratings, γ and clock stored *before* its outcome, exactly
    as the model saw them, so this is an honest out-of-sample check."""
    where, params = ["rated = 1", "outcome <> 'skip'", "gamma_mu_before IS NOT NULL",
                     "time_limit IS NOT NULL", "pos_mu_before IS NOT NULL"], []
    if days:
        where.append("created_at >= ?")
        params.append(_since(conn, days * 86400))
    rows = conn.execute(
        f"""SELECT outcome, time_limit, clock_mode, selection,
                   user_mu_before, user_sigma_before, pos_mu_before, pos_sigma_before,
                   gamma_mu_before, gamma_sigma_before
            FROM attempts WHERE {" AND ".join(where)} ORDER BY id DESC LIMIT ?""",
        params + [CALIBRATION_LIMIT]).fetchall()
    points = []
    for r in rows:
        p = timemodel.pass_probability(
            trueskill.Rating(r["user_mu_before"], r["user_sigma_before"]),
            trueskill.Rating(r["pos_mu_before"], r["pos_sigma_before"]),
            trueskill.Rating(r["gamma_mu_before"], r["gamma_sigma_before"]), r["time_limit"])
        points.append((p, r["outcome"] == "pass", r["clock_mode"] or "varied", r["selection"] or "before"))
    n = len(points)

    def summary(pts) -> dict:
        k = len(pts)
        if not k:
            return {"n": 0}
        passes = sum(y for _, y, *_ in pts)
        return {"n": k, "predicted": round(sum(p for p, *_ in pts) / k, 3),
                "observed": round(passes / k, 3),
                "interval": [round(v, 3) for v in _wilson(passes, k)]}

    bins = []
    for b in range(CALIBRATION_BINS):
        lo, hi = b / CALIBRATION_BINS, (b + 1) / CALIBRATION_BINS
        pts = [x for x in points if lo <= x[0] < hi or (b == CALIBRATION_BINS - 1 and x[0] == 1.0)]
        bins.append({"from": lo, "to": hi, **summary(pts)})
    out = {"n": n, "target": service.TARGET_PASS, "bins": bins, "overall": summary(points),
           "by_clock": {}, "by_selection": {}}
    if n:
        eps = 1e-6
        rate = sum(y for _, y, *_ in points) / n
        brier = sum((p - y) ** 2 for p, y, *_ in points) / n
        brier_base = sum((rate - y) ** 2 for _, y, *_ in points) / n
        out["metrics"] = {
            "brier": round(brier, 4),
            # 1 = perfect, 0 = no better than always predicting the overall pass rate.
            "brier_skill": round(1 - brier / brier_base, 3) if brier_base > 0 else None,
            "log_loss": round(-sum(math.log(p + eps) if y else math.log(1 - p + eps)
                                   for p, y, *_ in points) / n, 4),
            # Expected calibration error: average |predicted - observed| over the bins.
            "ece": round(sum(b["n"] * abs(b["predicted"] - b["observed"]) for b in bins if b["n"]) / n, 4),
        }
        for key, idx in (("by_clock", 2), ("by_selection", 3)):
            for name in sorted({x[idx] for x in points}):
                out[key][name] = summary([x for x in points if x[idx] == name])
    return out


# ---------------------------------------------------------------------------
# Suggestions

def feedback(conn: Connection, status: str = "new", offset: int = 0, limit: int = PAGE) -> dict:
    where = "WHERE f.status = ?" if status in ("new", "done") else ""
    params = [status] if where else []
    rows = conn.execute(
        f"""SELECT f.*, u.public_id FROM feedback f LEFT JOIN users u ON u.id = f.user_id {where}
            ORDER BY f.id DESC LIMIT ? OFFSET ?""", params + [min(limit, 200), max(offset, 0)]).fetchall()
    names = _names(conn, [r["user_id"] for r in rows if r["user_id"]])
    for r in rows:
        if r["user_id"]:
            r["player"] = r["public_id"] or profiles.ensure_public_id(conn, r["user_id"])
            r["name"] = names[r["user_id"]]
        del r["user_id"], r["public_id"]
    counts = {r["status"]: r["n"] for r in conn.execute(
        "SELECT status, COUNT(*) AS n FROM feedback GROUP BY status")}
    return {"rows": rows, "new": counts.get("new", 0), "done": counts.get("done", 0)}


def set_feedback_status(conn: Connection, admin: dict, feedback_id: int, status: str) -> None:
    if status not in ("new", "done"):
        raise AdminError("status must be new or done")
    if conn.execute("UPDATE feedback SET status = ? WHERE id = ? RETURNING id",
                    (status, feedback_id)).fetchone() is None:
        raise AdminError("no such suggestion")
    _log(conn, admin, "feedback_" + status, f"feedback:{feedback_id}")
    conn.commit()


# ---------------------------------------------------------------------------
# Audit log

def _log_rows(conn: Connection, sql: str, params) -> list[dict]:
    rows = conn.execute(sql, params).fetchall()
    names: dict[str, str] = {}
    for r in rows:
        if r["admin_id"] not in names:
            u = conn.execute("SELECT * FROM users WHERE id = ?", (r["admin_id"],)).fetchone()
            ids = profiles._identities(conn, [r["admin_id"]])[r["admin_id"]] if u else []
            names[r["admin_id"]] = (profiles.public_name(u, ids) if u else
                                    "automatic re-check" if r["admin_id"].startswith("system:") else "(deleted)")
        r["admin"] = names[r["admin_id"]]
        del r["admin_id"]
    return rows


def _log_for(conn: Connection, target: str) -> list[dict]:
    return _log_rows(conn, "SELECT * FROM admin_log WHERE target = ? ORDER BY id DESC LIMIT 20", (target,))


def log(conn: Connection, offset: int = 0, limit: int = PAGE) -> list[dict]:
    return _log_rows(conn, "SELECT * FROM admin_log ORDER BY id DESC LIMIT ? OFFSET ?",
                     (min(limit, 200), max(offset, 0)))
