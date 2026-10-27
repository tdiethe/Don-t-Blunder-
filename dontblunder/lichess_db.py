"""Background mining of the lichess open database (https://database.lichess.org).

Meant to run repeatedly with a time budget (e.g. a daily scheduled job): each
run continues the newest published month where the previous run stopped, and
moves on to older months once a month is finished. Puzzles are committed as they
are found, so the app can serve them while mining continues.
"""

from __future__ import annotations

import datetime as dt
import os
import time
import urllib.error
import urllib.request
from typing import Iterator

from .db import Connection
from .fetch import USER_AGENT
from .ingest import (IngestOptions, IngestStats, TruncatedDownload, ingest_texts, iter_game_texts,
                     open_text)

# Every monthly dump has tens of millions of games. A month "finished" with fewer
# was cut short by a dropped download (before TruncatedDownload existed): resume it.
MIN_MONTH_GAMES = 1_000_000
MAX_RECONNECTS = 50  # per month per run


def base_url() -> str:
    return os.environ.get("LICHESS_DB_BASE", "https://database.lichess.org/standard").rstrip("/")


def month_url(month: str) -> str:
    return f"{base_url()}/lichess_db_standard_rated_{month}.pgn.zst"


def recent_months(today: dt.date, count: int = 24) -> Iterator[str]:
    """Previous months, newest first (a month's file appears early the next month)."""
    year, month = today.year, today.month
    for _ in range(count):
        month -= 1
        if month == 0:
            year, month = year - 1, 12
        yield f"{year:04d}-{month:02d}"


def is_published(url: str) -> bool:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30):
            return True
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return False
        raise


def mine(
    conn: Connection,
    opts: IngestOptions,
    *,
    minutes: float,
    months: list[str] | None = None,
    limit: int | None = None,
    today: dt.date | None = None,
    log=print,
    **ingest_kwargs,
) -> IngestStats:
    """Mine for about ``minutes``, newest unfinished published month first."""
    deadline = time.monotonic() + minutes * 60
    total = IngestStats()
    for month in months or recent_months(today or dt.date.today()):
        if time.monotonic() >= deadline or (limit is not None and total.added >= limit):
            break
        url = month_url(month)
        row = conn.execute("SELECT games_seen, finished FROM ingest_runs WHERE source_file = ?",
                           (url,)).fetchone()
        if row and row["finished"]:
            if row["games_seen"] >= MIN_MONTH_GAMES:
                continue
            log(f"{month}: marked finished after only {row['games_seen']:,} games: resuming")
            conn.execute("UPDATE ingest_runs SET finished = 0 WHERE source_file = ?", (url,))
            conn.commit()
        if not is_published(url):
            log(f"{month}: not published yet")
            continue
        for attempt in range(MAX_RECONNECTS + 1):
            row = conn.execute("SELECT games_seen FROM ingest_runs WHERE source_file = ?",
                               (url,)).fetchone()
            skip = row["games_seen"] if row else 0
            log(f"{month}: mining{f' from game {skip:,}' if skip else ''}")
            try:
                with open_text(url) as fh:
                    stats = ingest_texts(
                        conn, iter_game_texts(fh, skip=skip), opts, checkpoint=url,
                        start_index=skip, deadline=deadline,
                        limit=None if limit is None else limit - total.added,
                        log=log, **ingest_kwargs,
                    )
            except TruncatedDownload as e:
                # The checkpoint was committed with its puzzles: carry on from it.
                log(f"{month}: download cut off ({e}); reconnecting")
                if time.monotonic() >= deadline or attempt == MAX_RECONNECTS:
                    total.out_of_time = time.monotonic() >= deadline
                    return total
                continue
            break
        for field in ("games_read", "games_analysed", "candidates", "added"):
            setattr(total, field, getattr(total, field) + getattr(stats, field))
        total.out_of_time, total.finished = stats.out_of_time, stats.finished
        if not stats.finished:
            break  # out of time or at the limit: the next run continues this month
    return total
