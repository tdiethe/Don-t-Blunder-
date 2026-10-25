"""SQLite storage for positions, their per-move evaluations, users and attempts."""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from . import trueskill

DEFAULT_DB = Path(os.environ.get("DONTBLUNDER_DB", "data/dontblunder.sqlite3"))

SCHEMA = f"""
CREATE TABLE IF NOT EXISTS positions (
    id            INTEGER PRIMARY KEY,
    epd           TEXT NOT NULL UNIQUE,     -- FEN without move counters (dedup key)
    fen           TEXT NOT NULL,
    blunder_uci   TEXT NOT NULL,            -- the move actually played in the game
    blunder_san   TEXT NOT NULL,
    blunder_loss  REAL NOT NULL,            -- win% it threw away
    best_win      REAL NOT NULL,            -- mover's win% with best play
    n_legal       INTEGER NOT NULL,
    n_ok          INTEGER NOT NULL,         -- moves that would pass
    source        TEXT NOT NULL,            -- lichess / chesscom / pgn / demo
    game_url      TEXT,
    ply           INTEGER,
    white         TEXT,
    black         TEXT,
    mover_elo     INTEGER,
    time_control  TEXT,
    clock_seconds REAL,                     -- mover's clock when blundering, if known
    occurrences   INTEGER NOT NULL DEFAULT 1,
    engine_depth  INTEGER NOT NULL,
    mu            REAL NOT NULL DEFAULT {trueskill.MU},
    sigma         REAL NOT NULL DEFAULT {trueskill.SIGMA},
    attempts      INTEGER NOT NULL DEFAULT 0,
    passes        INTEGER NOT NULL DEFAULT 0,
    created_at    TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS positions_mu ON positions(mu);

CREATE TABLE IF NOT EXISTS position_moves (
    position_id INTEGER NOT NULL REFERENCES positions(id) ON DELETE CASCADE,
    uci         TEXT NOT NULL,
    san         TEXT NOT NULL,
    cp          INTEGER,
    mate        INTEGER,
    win         REAL NOT NULL,
    loss        REAL NOT NULL,
    PRIMARY KEY (position_id, uci)
);

CREATE TABLE IF NOT EXISTS users (
    id         TEXT PRIMARY KEY,
    name       TEXT,
    mu         REAL NOT NULL DEFAULT {trueskill.MU},
    sigma      REAL NOT NULL DEFAULT {trueskill.SIGMA},
    attempts   INTEGER NOT NULL DEFAULT 0,
    passes     INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS attempts (
    id              INTEGER PRIMARY KEY,
    user_id         TEXT NOT NULL REFERENCES users(id),
    position_id     INTEGER NOT NULL REFERENCES positions(id),
    uci             TEXT NOT NULL,
    loss            REAL NOT NULL,
    outcome         TEXT NOT NULL,
    rated           INTEGER NOT NULL,
    user_mu_before  REAL, user_sigma_before REAL,
    user_mu_after   REAL, user_sigma_after  REAL,
    pos_mu_before   REAL, pos_sigma_before  REAL,
    pos_mu_after    REAL, pos_sigma_after   REAL,
    time_limit      REAL,                   -- seconds on the clock (NULL = untimed)
    time_used       REAL,
    timed_out       INTEGER NOT NULL DEFAULT 0,
    time_weight     REAL,                   -- x = log2(t / T_REF) used for scoring
    gamma_mu_before REAL, gamma_sigma_before REAL,
    gamma_mu_after  REAL, gamma_sigma_after  REAL,
    created_at      TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS attempts_user ON attempts(user_id, position_id);

-- A puzzle served to a user, with the clock it was served with.
CREATE TABLE IF NOT EXISTS issues (
    id          TEXT PRIMARY KEY,
    user_id     TEXT NOT NULL REFERENCES users(id),
    position_id INTEGER NOT NULL REFERENCES positions(id),
    time_limit  REAL NOT NULL,
    issued_at   REAL NOT NULL,              -- unix seconds
    used        INTEGER NOT NULL DEFAULT 0
);

-- Global model parameters with Gaussian beliefs (e.g. the time coefficient).
CREATE TABLE IF NOT EXISTS model_params (
    name  TEXT PRIMARY KEY,
    mu    REAL NOT NULL,
    sigma REAL NOT NULL,
    n     INTEGER NOT NULL DEFAULT 0
);
"""

# Columns added after the first release, for databases created before them.
MIGRATIONS = {
    "attempts": [
        "time_limit REAL", "time_used REAL", "timed_out INTEGER NOT NULL DEFAULT 0",
        "time_weight REAL", "gamma_mu_before REAL", "gamma_sigma_before REAL",
        "gamma_mu_after REAL", "gamma_sigma_after REAL",
    ],
}


def connect(path: str | Path = DEFAULT_DB) -> sqlite3.Connection:
    path = Path(path)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.executescript(SCHEMA)
    for table, columns in MIGRATIONS.items():
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for col in columns:
            if col.split()[0] not in have:
                conn.execute(f"ALTER TABLE {table} ADD COLUMN {col}")
    return conn
