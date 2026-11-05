import os
import shutil

import pytest

HAS_STOCKFISH = bool(
    os.environ.get("STOCKFISH_PATH") or shutil.which("stockfish") or os.path.exists("/usr/games/stockfish")
)
needs_stockfish = pytest.mark.skipif(not HAS_STOCKFISH, reason="stockfish not installed")

# Set TEST_DATABASE_URL=postgresql://... to also run database tests on Postgres
# (pointing it at a PgBouncer in transaction mode mimics Neon's pooled endpoint).
# The tables in that database are dropped before each test.
PG_URL = os.environ.get("TEST_DATABASE_URL")
TABLES = ("attempts, issues, storm_moves, storm_runs, user_positions, imports, "
          "position_moves, positions, sessions, "
          "identities, users, model_params, ingest_runs, admin_log, feedback, rate_limits, "
          "club_members, clubs, merge_requests, app_codes, prior_fits")


@pytest.fixture(params=["sqlite", "postgres"])
def db_target(request, tmp_path):
    if request.param == "sqlite":
        return str(tmp_path / "t.sqlite3")
    if not PG_URL:
        pytest.skip("set TEST_DATABASE_URL to run the Postgres variant")
    import psycopg

    with psycopg.connect(PG_URL, autocommit=True) as conn:
        # Earlier tests may leave connections idle in a transaction, holding locks
        # that would block the DROP: end them, and fail fast rather than hang.
        conn.execute("""SELECT pg_terminate_backend(pid) FROM pg_stat_activity
                        WHERE datname = current_database() AND pid <> pg_backend_pid()
                          AND usename = current_user""")
        conn.execute("SET lock_timeout = '10s'")
        conn.execute(f"DROP TABLE IF EXISTS {TABLES} CASCADE")
    return PG_URL
