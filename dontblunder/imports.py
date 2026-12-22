"""Players importing their own games.

The site only queues a request (``request_import``): analysing games needs
Stockfish, which the serverless app doesn't have. A background job
(``python -m dontblunder process-imports``, run by GitHub Actions) claims queued
requests, fetches the games, mines them like any other games, and links every
puzzle from them to the player in ``user_positions`` for "your games" practice.
Puzzles join the shared pool too: players agree to that when they import.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from typing import Callable, Iterable

import chess

from .db import Connection
from .ingest import IngestOptions, ingest_texts, iter_game_texts

log = logging.getLogger("dontblunder")

PROVIDERS = {"lichess": "Lichess", "chesscom": "Chess.com"}
USERNAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,29}$")
GAME_CHOICES = (25, 50, 100, 200)
DAILY_LIMIT = 3  # imports per player per 24 hours
STALE_AFTER = 2 * 3600  # a "running" import this old was abandoned by a crashed job

Fetcher = Callable[[str, str, int], Iterable[str]]


class ImportRejected(ValueError):
    """A request the player should be told about (bad username, too many, ...)."""


def options(provider: str) -> IngestOptions:
    # Players' games rarely carry evaluations, so every position gets a quick
    # scan. Ultrabullet and moves made with under 5 s left aren't worth training on.
    return IngestOptions(source=f"import:{provider}", min_base_time=30, min_clock=5.0)


def request_import(conn: Connection, user_id: str, provider: str, username: str,
                   max_games: int, now: float | None = None) -> dict:
    now = now or time.time()
    username = (username or "").strip()
    if provider not in PROVIDERS:
        raise ImportRejected("Choose Lichess or Chess.com.")
    if not USERNAME.match(username):
        raise ImportRejected("That doesn't look like a username.")
    if max_games not in GAME_CHOICES:
        raise ImportRejected(f"Choose one of {', '.join(map(str, GAME_CHOICES))} games.")
    if conn.execute("SELECT 1 FROM imports WHERE user_id = ? AND status IN ('queued', 'running')",
                    (user_id,)).fetchone():
        raise ImportRejected("You already have an import in progress.")
    recent = conn.execute("SELECT COUNT(*) AS n FROM imports WHERE user_id = ? AND requested_at > ?",
                          (user_id, now - 86400)).fetchone()["n"]
    if recent >= DAILY_LIMIT:
        raise ImportRejected(f"That's {DAILY_LIMIT} imports today. Please try again tomorrow.")
    row = conn.execute(
        """INSERT INTO imports (user_id, provider, username, max_games, requested_at)
           VALUES (?,?,?,?,?) RETURNING *""",
        (user_id, provider, username, max_games, now),
    ).fetchone()
    conn.commit()
    return row


def list_imports(conn: Connection, user_id: str, limit: int = 5) -> list[dict]:
    return conn.execute("SELECT * FROM imports WHERE user_id = ? ORDER BY id DESC LIMIT ?",
                        (user_id, limit)).fetchall()


def import_json(row: dict) -> dict:
    return {k: row[k] for k in ("id", "provider", "username", "max_games", "status", "games",
                                "puzzles", "error", "requested_at", "finished_at")}


def pool_size(conn: Connection, user_id: str) -> int:
    return conn.execute("SELECT COUNT(*) AS n FROM user_positions WHERE user_id = ?",
                        (user_id,)).fetchone()["n"]


def claim_next(conn: Connection, now: float | None = None) -> dict | None:
    """Take the oldest queued import (requeuing ones a crashed job left running)."""
    now = now or time.time()
    conn.execute("UPDATE imports SET status = 'queued' WHERE status = 'running' AND started_at < ?",
                 (now - STALE_AFTER,))
    conn.commit()
    while True:
        row = conn.execute("SELECT id FROM imports WHERE status = 'queued' ORDER BY id LIMIT 1"
                           ).fetchone()
        if row is None:
            return None
        claimed = conn.execute(
            """UPDATE imports SET status = 'running', started_at = ?
               WHERE id = ? AND status = 'queued' RETURNING *""", (now, row["id"])).fetchone()
        conn.commit()
        if claimed:  # else another job took it first
            return claimed


def fetch_games(provider: str, username: str, max_games: int) -> list[str]:
    """The player's most recent games as PGN texts."""
    from . import fetch

    if provider == "lichess":
        pgn = fetch.lichess_user_pgn(username, max_games, analysed_only=False)
        return list(iter_game_texts(io.StringIO(pgn)))
    return fetch.chesscom_recent_games(username, max_games)


def _mover_name(cand) -> str:
    key = "White" if cand.board.turn == chess.WHITE else "Black"
    return (cand.headers.get(key) or "").lower()


def run_import(conn: Connection, imp: dict, fetcher: Fetcher = fetch_games,
               deadline: float | None = None, log=print, **ingest_kwargs) -> str:
    """Work one claimed import. Returns its new status (``queued`` if the time
    ran out: the next job resumes it from its checkpoint)."""
    label = f"import {imp['id']} ({imp['provider']}:{imp['username']})"
    try:
        texts = list(fetcher(imp["provider"], imp["username"], imp["max_games"]))
    except urllib.error.HTTPError as e:
        msg = (f"No {PROVIDERS[imp['provider']]} player called {imp['username']}."
               if e.code == 404 else f"{PROVIDERS[imp['provider']]} said: HTTP {e.code}.")
        return _finish(conn, imp, "failed", error=msg, log=log)
    except (urllib.error.URLError, TimeoutError, ValueError) as e:
        return _finish(conn, imp, "failed", log=log,
                       error=f"Couldn't fetch games from {PROVIDERS[imp['provider']]} ({e}).")
    if not texts:
        return _finish(conn, imp, "done", log=log)

    me = imp["username"].lower()

    def link(cand, position_id: int) -> None:
        # Committed with the ingest checkpoint, so the count survives a resume.
        if conn.execute(
            """INSERT INTO user_positions (user_id, position_id, own_move) VALUES (?,?,?)
               ON CONFLICT (user_id, position_id) DO NOTHING RETURNING position_id""",
            (imp["user_id"], position_id, int(_mover_name(cand) == me)),
        ).fetchone():
            conn.execute("UPDATE imports SET puzzles = puzzles + 1 WHERE id = ?", (imp["id"],))

    log(f"{label}: analysing {len(texts)} games")
    stats = ingest_texts(conn, texts, options(imp["provider"]), checkpoint=f"import:{imp['id']}",
                         deadline=deadline, on_position=link, log=log, **ingest_kwargs)
    run = conn.execute("SELECT games_seen FROM ingest_runs WHERE source_file = ?",
                       (f"import:{imp['id']}",)).fetchone()
    games = run["games_seen"] if run else stats.games_read
    if stats.out_of_time and not stats.finished:
        conn.execute("UPDATE imports SET status = 'queued', games = ? WHERE id = ?",
                     (games, imp["id"]))
        conn.commit()
        log(f"{label}: out of time after {games} games; will resume")
        return "queued"
    return _finish(conn, imp, "done", games=games, log=log)


def _finish(conn: Connection, imp: dict, status: str, games: int = 0,
            error: str | None = None, log=print) -> str:
    row = conn.execute(
        """UPDATE imports SET status = ?, games = ?, error = ?, finished_at = ?
           WHERE id = ? RETURNING puzzles""",
        (status, games, error, time.time(), imp["id"]),
    ).fetchone()
    conn.commit()
    log(f"import {imp['id']}: {status}" + (f" ({error})" if error else
                                            f", {games} games, {row['puzzles']} new puzzles"))
    return status


def process_imports(conn: Connection, minutes: float = 20.0, fetcher: Fetcher = fetch_games,
                    log=print, **ingest_kwargs) -> int:
    """Work queued imports until there are none left or the time is up."""
    deadline = time.monotonic() + minutes * 60
    done = 0
    while time.monotonic() < deadline:
        imp = claim_next(conn)
        if imp is None:
            break
        try:
            status = run_import(conn, imp, fetcher, deadline=deadline, log=log, **ingest_kwargs)
        except Exception as e:  # e.g. the engine died: tell the player, keep going
            conn.rollback()
            log(f"import {imp['id']} crashed: {e!r}")
            status = _finish(conn, imp, "failed", log=log,
                             error="Something went wrong analysing these games. Please try again.")
        if status == "queued":
            break
        done += 1
    log(f"processed {done} import(s)")
    return done


# ---------------------------------------------------------------------------
# Starting the background job straight away (optional)

def dispatch_configured(env=os.environ) -> bool:
    return bool(env.get("GITHUB_DISPATCH_TOKEN"))


def dispatch_worker(env=os.environ, opener=urllib.request.urlopen) -> bool:
    """Start the import workflow on GitHub Actions now, if a token is configured.

    Best effort: if this fails, the daily import run (import-games.yml) works the queue.
    """
    if not dispatch_configured(env):
        return False
    repo = env.get("GITHUB_REPOSITORY", "tdiethe/don-t-blunder-")
    workflow = env.get("GITHUB_IMPORT_WORKFLOW", "import-games.yml")
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/dispatches",
        data=json.dumps({"ref": env.get("GITHUB_DISPATCH_REF", "main")}).encode(),
        method="POST",
        headers={"Authorization": f"Bearer {env['GITHUB_DISPATCH_TOKEN']}",
                 "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "dont-blunder"},
    )
    try:
        with opener(req, timeout=5) as resp:
            return 200 <= resp.status < 300
    except Exception as e:  # never let this break the request that queued the import
        log.warning("couldn't start the import workflow: %s", e)
        return False
