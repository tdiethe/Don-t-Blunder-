"""Storage for positions, their per-move evaluations, users and attempts.

Two backends behind one small interface:

* SQLite (default, a local file): development, tests, single-machine hosting.
* Postgres (when DATABASE_URL / POSTGRES_URL is a postgres:// URL): serverless
  hosting such as Vercel, where the filesystem doesn't persist.

Queries are written once with ``?`` placeholders and dict-style rows; the
Postgres wrapper translates placeholders. Use ``INSERT ... RETURNING id``
rather than ``lastrowid`` (both backends support it).
"""

from __future__ import annotations

import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Sequence

from . import trueskill

DEFAULT_SQLITE = Path(os.environ.get("DONTBLUNDER_DB", "data/dontblunder.sqlite3"))


def postgres_url_from_env() -> str | None:
    """A Postgres URL from the environment, if any.

    DATABASE_URL or POSTGRES_URL, or the same names with a prefix (Vercel's
    storage integrations can add one, e.g. STORAGE_DATABASE_URL). Pooled URLs
    are preferred over UNPOOLED / NON_POOLING ones.
    """
    for key in ("DATABASE_URL", "POSTGRES_URL"):
        if is_postgres(os.environ.get(key, "")):
            return os.environ[key]
    candidates = sorted(
        (k for k, v in os.environ.items()
         if k.endswith(("DATABASE_URL", "POSTGRES_URL")) and is_postgres(v)),
        key=lambda k: ("UNPOOLED" in k or "NON_POOLING" in k, k),
    )
    return os.environ[candidates[0]] if candidates else None


def default_target() -> str:
    return postgres_url_from_env() or os.environ.get("DATABASE_URL") or str(DEFAULT_SQLITE)


def is_postgres(target: str) -> bool:
    return target.startswith(("postgres://", "postgresql://"))


# {pk} differs per backend (SQLite needs exactly "INTEGER PRIMARY KEY" for an
# auto-increment rowid alias). Everything else is portable.
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS positions (
    id            {{pk}},
    epd           TEXT NOT NULL UNIQUE,     -- FEN without move counters (dedup key)
    fen           TEXT NOT NULL,
    blunder_uci   TEXT NOT NULL,            -- the move actually played in the game
    blunder_san   TEXT NOT NULL,
    blunder_loss  DOUBLE PRECISION NOT NULL, -- win% it threw away
    best_win      DOUBLE PRECISION NOT NULL, -- mover's win% with best play
    n_legal       INTEGER NOT NULL,
    n_ok          INTEGER NOT NULL,         -- moves that would pass
    source        TEXT NOT NULL,            -- lichess / chesscom / pgn / demo
    game_url      TEXT,
    ply           INTEGER,
    white         TEXT,
    black         TEXT,
    mover_elo     INTEGER,
    time_control  TEXT,
    clock_seconds DOUBLE PRECISION,         -- mover's clock when blundering, if known
    occurrences   INTEGER NOT NULL DEFAULT 1,
    engine_depth  INTEGER NOT NULL,
    mu            DOUBLE PRECISION NOT NULL DEFAULT {trueskill.MU},
    sigma         DOUBLE PRECISION NOT NULL DEFAULT {trueskill.SIGMA},
    attempts      INTEGER NOT NULL DEFAULT 0,
    passes        INTEGER NOT NULL DEFAULT 0,
    created_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS positions_mu ON positions(mu);

CREATE TABLE IF NOT EXISTS position_moves (
    position_id BIGINT NOT NULL REFERENCES positions(id) ON DELETE CASCADE,
    uci         TEXT NOT NULL,
    san         TEXT NOT NULL,
    cp          INTEGER,
    mate        INTEGER,
    win         DOUBLE PRECISION NOT NULL,
    loss        DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (position_id, uci)
);

CREATE TABLE IF NOT EXISTS users (
    id         TEXT PRIMARY KEY,
    name       TEXT,
    mu         DOUBLE PRECISION NOT NULL DEFAULT {trueskill.MU},
    sigma      DOUBLE PRECISION NOT NULL DEFAULT {trueskill.SIGMA},
    attempts   INTEGER NOT NULL DEFAULT 0,
    passes     INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS attempts (
    id              {{pk}},
    user_id         TEXT NOT NULL REFERENCES users(id),
    position_id     BIGINT NOT NULL REFERENCES positions(id),
    uci             TEXT NOT NULL,
    loss            DOUBLE PRECISION NOT NULL,
    outcome         TEXT NOT NULL,
    rated           INTEGER NOT NULL,
    user_mu_before  DOUBLE PRECISION, user_sigma_before DOUBLE PRECISION,
    user_mu_after   DOUBLE PRECISION, user_sigma_after  DOUBLE PRECISION,
    pos_mu_before   DOUBLE PRECISION, pos_sigma_before  DOUBLE PRECISION,
    pos_mu_after    DOUBLE PRECISION, pos_sigma_after   DOUBLE PRECISION,
    time_limit      DOUBLE PRECISION,       -- seconds on the clock (NULL = untimed)
    time_used       DOUBLE PRECISION,
    timed_out       INTEGER NOT NULL DEFAULT 0,
    time_weight     DOUBLE PRECISION,       -- x = log2(t / T_REF) used for scoring
    gamma_mu_before DOUBLE PRECISION, gamma_sigma_before DOUBLE PRECISION,
    gamma_mu_after  DOUBLE PRECISION, gamma_sigma_after  DOUBLE PRECISION,
    created_at      TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS attempts_user ON attempts(user_id, position_id);

-- A puzzle served to a user, with the clock it was served with.
CREATE TABLE IF NOT EXISTS issues (
    id          TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users(id),
    position_id BIGINT NOT NULL REFERENCES positions(id),
    time_limit  DOUBLE PRECISION NOT NULL,
    issued_at   DOUBLE PRECISION NOT NULL,  -- unix seconds
    used        INTEGER NOT NULL DEFAULT 0
);

-- Global model parameters with Gaussian beliefs (e.g. the time coefficient).
CREATE TABLE IF NOT EXISTS model_params (
    name  TEXT PRIMARY KEY,
    mu    DOUBLE PRECISION NOT NULL,
    sigma DOUBLE PRECISION NOT NULL,
    n     INTEGER NOT NULL DEFAULT 0
);

-- Sign-in identities (lichess / google / apple account → our user).
CREATE TABLE IF NOT EXISTS identities (
    provider   TEXT NOT NULL,
    subject    TEXT NOT NULL,               -- the provider's stable user id
    user_id    TEXT NOT NULL REFERENCES users(id),
    username   TEXT,
    rating     INTEGER,                     -- e.g. lichess rapid rating at sign-in
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (provider, subject)
);
CREATE INDEX IF NOT EXISTS identities_user ON identities(user_id);

-- Browser sessions (the cookie holds the random token; deleting the row signs out).
CREATE TABLE IF NOT EXISTS sessions (
    token      TEXT PRIMARY KEY,
    user_id    TEXT NOT NULL REFERENCES users(id),
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- A player's request to import their games, worked by a background job
-- (``python -m dontblunder process-imports``). Times are unix seconds.
CREATE TABLE IF NOT EXISTS imports (
    id           {{pk}},
    user_id      TEXT NOT NULL REFERENCES users(id),
    provider     TEXT NOT NULL,             -- lichess / chesscom
    username     TEXT NOT NULL,
    max_games    INTEGER NOT NULL,
    status       TEXT NOT NULL DEFAULT 'queued',  -- queued / running / done / failed
    games        INTEGER NOT NULL DEFAULT 0,      -- games analysed
    puzzles      INTEGER NOT NULL DEFAULT 0,      -- puzzles from these games
    error        TEXT,
    requested_at DOUBLE PRECISION NOT NULL,
    started_at   DOUBLE PRECISION,
    finished_at  DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS imports_user ON imports(user_id, id);
CREATE INDEX IF NOT EXISTS imports_status ON imports(status, id);

-- Puzzles from a player's own (imported) games, for "your games" practice.
CREATE TABLE IF NOT EXISTS user_positions (
    user_id     TEXT NOT NULL REFERENCES users(id),
    position_id BIGINT NOT NULL REFERENCES positions(id) ON DELETE CASCADE,
    own_move    INTEGER NOT NULL,           -- 1: the blunder was the player's own
    PRIMARY KEY (user_id, position_id)
);

-- Puzzle Storm: timed runs of quick puzzles, unrated. The server owns the
-- clock: the run ends at started_at + duration, and bonuses and penalties
-- change duration. Times are unix seconds.
CREATE TABLE IF NOT EXISTS storm_runs (
    id            TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL REFERENCES users(id),
    started_at    DOUBLE PRECISION NOT NULL,
    duration      DOUBLE PRECISION NOT NULL,
    ended_at      DOUBLE PRECISION,
    solved        INTEGER NOT NULL DEFAULT 0,
    mistakes      INTEGER NOT NULL DEFAULT 0,
    streak        INTEGER NOT NULL DEFAULT 0,
    best_streak   INTEGER NOT NULL DEFAULT 0,
    top_mu        DOUBLE PRECISION,         -- hardest puzzle solved
    current       BIGINT,                   -- the position being shown
    current_since DOUBLE PRECISION
);
CREATE INDEX IF NOT EXISTS storm_runs_user ON storm_runs(user_id, solved);

CREATE TABLE IF NOT EXISTS storm_moves (
    run_id      TEXT NOT NULL REFERENCES storm_runs(id),
    seq         INTEGER NOT NULL,
    user_id     TEXT NOT NULL REFERENCES users(id),
    position_id BIGINT NOT NULL REFERENCES positions(id) ON DELETE CASCADE,
    uci         TEXT NOT NULL,
    outcome     TEXT NOT NULL,              -- pass / fail
    loss        DOUBLE PRECISION NOT NULL,
    time_used   DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (run_id, seq)
);
CREATE INDEX IF NOT EXISTS storm_moves_user ON storm_moves(user_id, position_id);

-- Suggestions sent from the site's "Suggestions" link.
CREATE TABLE IF NOT EXISTS feedback (
    id         {{pk}},
    user_id    TEXT,                        -- NULL if sent without a player (deleted with them)
    message    TEXT NOT NULL,
    contact    TEXT,                        -- optional, if they'd like a reply
    page       TEXT,                        -- the page they came from
    status     TEXT NOT NULL DEFAULT 'new', -- new / done
    created_at DOUBLE PRECISION NOT NULL    -- unix seconds
);
CREATE INDEX IF NOT EXISTS feedback_status ON feedback(status, id);

-- Fixed-window rate limits, keyed by bucket and a hash of the client (never the raw IP).
CREATE TABLE IF NOT EXISTS rate_limits (
    key          TEXT PRIMARY KEY,
    window_start DOUBLE PRECISION NOT NULL,
    count        INTEGER NOT NULL
);

-- What admins did (blocking players, taking puzzles out of play, ...).
CREATE TABLE IF NOT EXISTS admin_log (
    id       {{pk}},
    admin_id TEXT NOT NULL,                 -- users.id of the admin (no FK: keep the record)
    action   TEXT NOT NULL,
    target   TEXT NOT NULL,                 -- a player's public id, a puzzle id, an import id
    detail   TEXT,
    at       DOUBLE PRECISION NOT NULL      -- unix seconds
);

-- Clubs: private leaderboards. Players join with the club's invite code.
CREATE TABLE IF NOT EXISTS clubs (
    id          TEXT PRIMARY KEY,           -- random, used in URLs
    name        TEXT NOT NULL,
    invite_code TEXT NOT NULL UNIQUE,
    created_by  TEXT NOT NULL,              -- users.id (no FK: ownership can move)
    created_at  DOUBLE PRECISION NOT NULL   -- unix seconds
);

CREATE TABLE IF NOT EXISTS club_members (
    club_id   TEXT NOT NULL REFERENCES clubs(id) ON DELETE CASCADE,
    user_id   TEXT NOT NULL REFERENCES users(id),
    role      TEXT NOT NULL DEFAULT 'member',  -- owner / member
    joined_at DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (club_id, user_id)
);
CREATE INDEX IF NOT EXISTS club_members_user ON club_members(user_id);

-- A sign-in that found an identity belonging to another account while the
-- player was signed in: offered as "merge that account into this one?".
CREATE TABLE IF NOT EXISTS merge_requests (
    token      TEXT PRIMARY KEY,
    keep_id    TEXT NOT NULL,               -- the signed-in account (no FK: either may be deleted)
    drop_id    TEXT NOT NULL,               -- the account the identity belongs to
    provider   TEXT NOT NULL,
    created_at DOUBLE PRECISION NOT NULL    -- unix seconds
);

-- Short-lived, single-use codes for the mobile app's sign-in, so that tokens
-- never travel in URLs: "link" ties a browser sign-in to the app's player,
-- "token" hands the resulting session token back to the app.
CREATE TABLE IF NOT EXISTS app_codes (
    code       TEXT PRIMARY KEY,
    kind       TEXT NOT NULL,               -- link / token
    user_id    TEXT,
    token      TEXT,
    created_at DOUBLE PRECISION NOT NULL    -- unix seconds
);

-- Fits of the puzzle-prior model (priors.py): weights, fit quality and the
-- comparison with the flat prior, as JSON. The admin page shows the latest.
CREATE TABLE IF NOT EXISTS prior_fits (
    id         {{pk}},
    created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    report     TEXT NOT NULL
);

-- Progress of long ingestion runs, so they can resume.
CREATE TABLE IF NOT EXISTS ingest_runs (
    source_file   TEXT PRIMARY KEY,
    games_seen    BIGINT NOT NULL DEFAULT 0,
    puzzles_added INTEGER NOT NULL DEFAULT 0,
    finished      INTEGER NOT NULL DEFAULT 0,
    updated_at    TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""

# Postgres advisory-lock key for one-off setup (schema, demo seeding), so app
# instances cold-starting together don't run DDL concurrently and deadlock.
SETUP_LOCK_KEY = 0x0D0B_1DE5

PK = {
    "sqlite": "INTEGER PRIMARY KEY",
    "postgres": "BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY",
}

DDL_LOCK_TIMEOUT = "5s"

# Columns added after the first release, for databases created before them.
MIGRATIONS = {
    "attempts": [
        "time_limit DOUBLE PRECISION", "time_used DOUBLE PRECISION",
        "timed_out INTEGER NOT NULL DEFAULT 0", "time_weight DOUBLE PRECISION",
        "gamma_mu_before DOUBLE PRECISION", "gamma_sigma_before DOUBLE PRECISION",
        "gamma_mu_after DOUBLE PRECISION", "gamma_sigma_after DOUBLE PRECISION",
        "clock_mode TEXT",  # varied / adaptive / fixed seconds (NULL: before modes)
        "selection TEXT",  # how the puzzle was picked: match / explore / replay
    ],
    "issues": ["clock_mode TEXT", "selection TEXT"],
    # Apple only: the refresh token we revoke when the player deletes their
    # account or unlinks Apple (see apple.py). Never sent to any client.
    "identities": ["refresh_token TEXT"],
    "users": [
        "public_id TEXT",  # random id for public pages (never the private users.id)
        "leaderboard INTEGER NOT NULL DEFAULT 1",  # signed-in players can opt out
        "display_name TEXT",  # chosen in Settings; see profiles.public_name
        "blocked_at DOUBLE PRECISION",  # unix time an admin blocked the account (NULL: not)
        "blocked_reason TEXT",
        "supporter_since DOUBLE PRECISION",  # unix time an admin marked them as a donor (NULL: not)
        "supporter_badge INTEGER NOT NULL DEFAULT 1",  # supporters can hide the badge
        # Rated puzzles passed in a row (see service.update_streak).
        "current_streak INTEGER NOT NULL DEFAULT 0",
        "best_streak INTEGER NOT NULL DEFAULT 0",
        "best_streak_at DOUBLE PRECISION",  # unix time the best streak was reached
    ],
    "positions": [
        "disabled INTEGER NOT NULL DEFAULT 0",  # taken out of play by an admin (or a recheck)
        "verified INTEGER NOT NULL DEFAULT 0",  # moves analysed with top-move verification (see recheck)
        # The move that led to the position (the opponent's), shown on the board like
        # in a real game. NULL for puzzles mined before it was recorded.
        "prev_uci TEXT",
        "prev_san TEXT",
        # Since mining began tracking them (see ingest.reached_positions): mined games
        # that reached the position, and those of them that blundered there. With
        # occurrences, a strong difficulty signal for the puzzle prior (priors.py).
        "seen_games INTEGER NOT NULL DEFAULT 0",
        "seen_blunders INTEGER NOT NULL DEFAULT 0",
        # Ratings of the players who blundered here after the first (mover_elo).
        "blunder_elo_sum INTEGER NOT NULL DEFAULT 0",
        "blunder_elo_n INTEGER NOT NULL DEFAULT 0",
        # The puzzle's prior rating from its features (priors.py), when switched on.
        "prior_mu DOUBLE PRECISION",
        "prior_sigma DOUBLE PRECISION",
    ],
}

# Indexes on migrated columns: created after MIGRATIONS has added them.
POST_MIGRATION = {
    "users_public_id": "CREATE UNIQUE INDEX IF NOT EXISTS users_public_id ON users(public_id)",
    "users_mu": "CREATE INDEX IF NOT EXISTS users_mu ON users(mu)",
    "attempts_position": "CREATE INDEX IF NOT EXISTS attempts_position ON attempts(position_id, id)",
}


def _dict_row(cursor: sqlite3.Cursor, row: tuple) -> dict:
    return {d[0]: v for d, v in zip(cursor.description, row)}


class Connection:
    """A DB-API connection with ``?`` placeholders and dict rows on both backends."""

    def __init__(self, raw: Any, dialect: str):
        self.raw = raw
        self.dialect = dialect
        self._setup_depth = 0  # >0 inside setup_lock(): commits are deferred

    def _sql(self, sql: str) -> str:
        return sql.replace("?", "%s") if self.dialect == "postgres" else sql

    def execute(self, sql: str, params: Sequence[Any] = ()):
        return self.raw.execute(self._sql(sql), tuple(params))

    def executemany(self, sql: str, seq: Iterable[Sequence[Any]]) -> None:
        if self.dialect == "postgres":
            with self.raw.cursor() as cur:
                cur.executemany(self._sql(sql), [tuple(p) for p in seq])
        else:
            self.raw.executemany(sql, seq)

    def commit(self) -> None:
        if self._setup_depth:
            return  # setup_lock() commits once, at the end
        self.raw.commit()

    def rollback(self) -> None:
        self.raw.rollback()

    def close(self) -> None:
        self.raw.close()

    @contextmanager
    def setup_lock(self):
        """Run one-off setup (schema, seeding) as one transaction that no other
        process can run at the same time.

        On Postgres this takes a transaction-scoped advisory lock and defers all
        commits to the end. Because the lock and the work stay in a single
        transaction, this also works through transaction-mode poolers such as
        Neon's pooled endpoint (PgBouncer), where a session-level lock could land
        on a different server connection from the work it guards. Nests.
        """
        outer = self._setup_depth == 0
        if outer:
            self.raw.commit()  # start from a clean transaction
            if self.dialect == "postgres":
                self.raw.execute("SELECT pg_advisory_xact_lock(%s)", (SETUP_LOCK_KEY,))
        self._setup_depth += 1
        try:
            yield
        except BaseException:
            self._setup_depth -= 1
            if outer:
                self.raw.rollback()
            raise
        self._setup_depth -= 1
        if outer:
            self.raw.commit()  # releases the lock

    def _pg_pending(self) -> list[str]:
        """The DDL statements still needed: only what's missing, so a migration
        never touches (and locks) tables that are busy and already up to date."""
        tables = {r["table_name"] for r in self.raw.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")}
        indexes = {r["indexname"] for r in self.raw.execute(
            "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema()")}
        columns: dict[str, set[str]] = {}
        for r in self.raw.execute(
                """SELECT table_name, column_name FROM information_schema.columns
                   WHERE table_schema = current_schema()"""):
            columns.setdefault(r["table_name"], set()).add(r["column_name"])
        pending = []
        script = "\n".join(line for line in SCHEMA.replace("{pk}", PK["postgres"]).splitlines()
                           if not line.lstrip().startswith("--"))
        for stmt in (s.strip() for s in script.split(";")):
            if not stmt:
                continue
            m = re.match(r"CREATE TABLE IF NOT EXISTS (\w+)", stmt) or \
                re.match(r"CREATE (?:UNIQUE )?INDEX IF NOT EXISTS (\w+)", stmt)
            name = m.group(1) if m else None
            if name is None or name not in (tables if stmt.startswith("CREATE TABLE") else indexes):
                pending.append(stmt)
        for table, cols in MIGRATIONS.items():
            for col in cols:
                if col.split()[0] not in columns.get(table, set()):
                    pending.append(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS {col}")
        pending += [sql for name, sql in POST_MIGRATION.items() if name not in indexes]
        return pending

    def _pg_schema_current(self) -> bool:
        return not self._pg_pending()

    def init_schema(self) -> None:
        script = SCHEMA.replace("{pk}", PK[self.dialect])
        if self.dialect == "postgres":
            # DDL takes strong locks even when it ends up doing nothing, which
            # can deadlock with other instances' queries: skip it when the
            # schema is already current, and serialise it when it isn't.
            with self.setup_lock():
                pending = self._pg_pending()
                if pending:
                    # Fail fast rather than queue behind busy tables (a waiting
                    # DDL lock blocks every query after it); the next request retries.
                    self.raw.execute(f"SET LOCAL lock_timeout = '{DDL_LOCK_TIMEOUT}'")
                for stmt in pending:
                    self.raw.execute(stmt)
            return
        else:
            self.raw.executescript(script)
            for table, columns in MIGRATIONS.items():
                have = {r["name"] for r in self.raw.execute(f"PRAGMA table_info({table})")}
                for col in columns:
                    if col.split()[0] not in have:
                        self.raw.execute(f"ALTER TABLE {table} ADD COLUMN {col}")
            for sql in POST_MIGRATION.values():
                self.raw.execute(sql)
        self.commit()


def connect(target: str | os.PathLike | None = None, init: bool = True) -> Connection:
    """Open a connection; ``target`` is a postgres:// URL or an SQLite path."""
    target = str(target) if target is not None else default_target()
    if is_postgres(target):
        import psycopg  # only needed when using Postgres
        from psycopg.rows import dict_row

        # prepare_threshold=None: no server-side prepared statements, which
        # transaction-mode poolers (e.g. Neon's pooled endpoint) may not support.
        conn = Connection(
            psycopg.connect(target, row_factory=dict_row, prepare_threshold=None), "postgres"
        )
    else:
        if target != ":memory:":
            Path(target).parent.mkdir(parents=True, exist_ok=True)
        raw = sqlite3.connect(target, check_same_thread=False)
        raw.row_factory = _dict_row
        raw.execute("PRAGMA foreign_keys = ON")
        raw.execute("PRAGMA journal_mode = WAL")
        conn = Connection(raw, "sqlite")
    if init:
        conn.init_schema()
    return conn
