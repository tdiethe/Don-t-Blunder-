import datetime as dt
import functools
import http.server
import threading

import pytest

from dontblunder import db
from dontblunder.ingest import IngestOptions
from dontblunder.lichess_db import mine, month_url, recent_months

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


@pytest.fixture
def flaky_lichess_db(tmp_path, monkeypatch):
    """A fake database.lichess.org whose first two downloads are cut off part-way
    (the server hangs up with bytes still owed), as long real downloads can be."""
    filler = "".join(f'[Event "x{i}"]\n[Result "*"]\n\n1. e4 *\n\n' for i in range(3000))
    pgn = FOOLS_MATE + "\n" + filler + SCHOLARS
    (tmp_path / "lichess_db_standard_rated_2026-09.pgn.zst").write_bytes(
        zstandard.ZstdCompressor().compress(pgn.encode()))
    cuts = {"left": 2}

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=str(tmp_path), **k)

        def log_message(self, *a):
            pass

        def copyfile(self, source, outputfile):
            if cuts["left"] > 0:
                cuts["left"] -= 1
                data = source.read()
                outputfile.write(data[: len(data) // 2])
                outputfile.flush()
                self.close_connection = True
                return
            super().copyfile(source, outputfile)

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("LICHESS_DB_BASE", f"http://127.0.0.1:{server.server_port}")
    yield cuts
    server.shutdown()


@needs_stockfish
def test_cut_off_downloads_resume_instead_of_finishing_the_month(flaky_lichess_db, db_target):
    conn = db.connect(db_target)
    logs = []
    stats = mine(conn, IngestOptions(depth=8, require_evals=True), minutes=5, months=["2026-09"],
                 log=logs.append, workers=1)
    assert flaky_lichess_db["left"] == 0  # both cut-offs happened
    assert sum("download cut off" in line for line in logs) == 2
    assert blunders(conn) == ["https://lichess.org/abcdefgh", "https://lichess.org/scholars1"]
    row = conn.execute("SELECT games_seen, finished FROM ingest_runs").fetchone()
    assert row["finished"] and row["games_seen"] == 3003 and stats.finished  # FOOLS_MATE holds two games
    conn.close()


@needs_stockfish
def test_a_month_finished_too_early_is_resumed(lichess_db, db_target):
    conn = db.connect(db_target)
    url = month_url("2026-09")
    conn.execute("INSERT INTO ingest_runs (source_file, games_seen, puzzles_added, finished) VALUES (?, 1, 1, 1)",
                 (url,))
    conn.commit()
    logs = []
    mine(conn, IngestOptions(depth=8, require_evals=True), minutes=5, months=["2026-09"],
         log=logs.append, workers=1)
    assert any("marked finished after only 1 games: resuming" in line for line in logs)
    assert blunders(conn) == ["https://lichess.org/scholars1"]  # game 0 was already done
    conn.close()
