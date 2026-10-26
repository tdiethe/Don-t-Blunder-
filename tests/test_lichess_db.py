import datetime as dt
import functools
import http.server
import threading

import pytest

from dontblunder import db
from dontblunder.ingest import IngestOptions
from dontblunder.lichess_db import mine, recent_months

from .conftest import needs_stockfish
from .test_ingest import FOOLS_MATE, SCHOLARS

zstandard = pytest.importorskip("zstandard")

# Another Fool's-mate blunder (2...e6 instead of e5), so it's a new position.
FOOLS_E6 = """[Event "Rated Rapid game"]
[Site "https://lichess.org/foolse6"]
[White "erin"]
[Black "frank"]
[WhiteElo "1450"]
[BlackElo "1500"]
[TimeControl "600+0"]
[Result "0-1"]

1. f3 { [%eval -0.5] } 1... e6 { [%eval -0.6] } 2. g4?? { [%eval #-1] } 2... Qh4# 0-1
"""
TODAY = dt.date(2026, 10, 26)


@pytest.fixture
def lichess_db(tmp_path, monkeypatch):
    """A fake database.lichess.org serving two months (2026-09 newest)."""
    files = {"2026-09": FOOLS_MATE + "\n" + SCHOLARS, "2026-08": FOOLS_E6}
    for month, pgn in files.items():
        (tmp_path / f"lichess_db_standard_rated_{month}.pgn.zst").write_bytes(
            zstandard.ZstdCompressor().compress(pgn.encode()))
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    handler.log_message = lambda *a: None
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("LICHESS_DB_BASE", f"http://127.0.0.1:{server.server_port}")
    yield tmp_path
    server.shutdown()


def test_recent_months_newest_first():
    assert list(recent_months(dt.date(2026, 2, 3), count=3)) == ["2026-01", "2025-12", "2025-11"]


def blunders(conn):
    return sorted(r["game_url"] for r in conn.execute("SELECT game_url FROM positions"))


@needs_stockfish
def test_mines_newest_month_then_older(lichess_db, db_target):
    conn = db.connect(db_target)
    logs = []
    stats = mine(conn, IngestOptions(depth=8, require_evals=True), minutes=5, today=TODAY,
                 log=logs.append, workers=1)
    assert stats.added == 3
    assert blunders(conn) == ["https://lichess.org/abcdefgh", "https://lichess.org/foolse6",
                              "https://lichess.org/scholars1"]
    assert logs[0] == "2026-09: mining"  # newest published month first (10 isn't out yet)
    assert "2026-07: not published yet" in logs  # older months the fake server lacks
    # Everything served is finished: a second run adds nothing.
    assert mine(conn, IngestOptions(depth=8, require_evals=True), minutes=5, today=TODAY,
                log=lambda *_: None, workers=1).added == 0


@needs_stockfish
def test_resumes_mid_month_with_fast_skip(lichess_db, db_target):
    conn = db.connect(db_target)
    opts = IngestOptions(depth=8, require_evals=True)
    first = mine(conn, opts, minutes=5, months=["2026-09"], limit=1, log=lambda *_: None)
    assert first.added == 1
    second = mine(conn, opts, minutes=5, months=["2026-09"], log=lambda *_: None)
    # Game 0 is skipped (headers counted only); games 1 (no evals) and 2 are read.
    assert second.added == 1 and second.games_read == 2 and second.finished
    assert conn.execute("SELECT SUM(occurrences) AS n FROM positions").fetchone()["n"] == 2


def test_no_time_no_work(lichess_db, db_target):
    conn = db.connect(db_target)
    stats = mine(conn, IngestOptions(), minutes=0, today=TODAY, log=lambda *_: None)
    assert stats.added == 0 and stats.games_read == 0


@needs_stockfish
def test_skips_unpublished_months(lichess_db, db_target):
    (lichess_db / "lichess_db_standard_rated_2026-09.pgn.zst").unlink()
    conn = db.connect(db_target)
    logs = []
    stats = mine(conn, IngestOptions(depth=8, require_evals=True), minutes=5, today=TODAY,
                 log=logs.append, workers=1)
    assert "2026-09: not published yet" in logs
    assert blunders(conn) == ["https://lichess.org/foolse6"]
    assert stats.added == 1
