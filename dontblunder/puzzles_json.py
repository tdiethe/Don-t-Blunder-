"""Puzzles as JSON: export, load, and the bundled demo set.

The JSON format is a list of positions (the columns in POSITION_FIELDS) each
with a "moves" list (MOVE_FIELDS): everything needed to serve the puzzle, with
no engine required.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

from .db import Connection

POSITION_FIELDS = (
    "epd fen blunder_uci blunder_san blunder_loss best_win n_legal n_ok source game_url ply "
    "white black mover_elo time_control clock_seconds occurrences engine_depth"
).split()
MOVE_FIELDS = "uci san cp mate win loss".split()

# 50 synthetic puzzles from weak Stockfish self-play, for trying the app.
DEMO_PUZZLES = Path(__file__).parent / "demo_puzzles.json"


def export_puzzles(conn: Connection) -> list[dict]:
    out = []
    for p in conn.execute("SELECT * FROM positions ORDER BY id").fetchall():
        moves = conn.execute("SELECT * FROM position_moves WHERE position_id = ?", (p["id"],))
        out.append({**{k: p[k] for k in POSITION_FIELDS},
                    "moves": [{k: m[k] for k in MOVE_FIELDS} for m in moves]})
    return out


def load_puzzles(conn: Connection, puzzles: list[dict]) -> int:
    """Insert puzzles not already present (by epd). Safe to run concurrently."""
    cols = ",".join(POSITION_FIELDS)
    marks = ",".join("?" * len(POSITION_FIELDS))
    n = 0
    for p in puzzles:
        row = conn.execute(
            f"INSERT INTO positions ({cols}) VALUES ({marks}) ON CONFLICT (epd) DO NOTHING RETURNING id",
            [p[k] for k in POSITION_FIELDS],
        ).fetchone()
        if row is None:
            continue  # already there
        conn.executemany(
            "INSERT INTO position_moves (position_id, uci, san, cp, mate, win, loss) VALUES (?,?,?,?,?,?,?)",
            [(row["id"], *(m[k] for k in MOVE_FIELDS)) for m in p["moves"]],
        )
        n += 1
    conn.commit()
    return n


def delete_source(conn: Connection, source: str) -> int:
    """Delete all puzzles from ``source`` (e.g. "demo"), with their attempts.

    Players keep their ratings: those already absorbed what the attempts taught.
    """
    ids = "SELECT id FROM positions WHERE source = ?"
    conn.execute(f"DELETE FROM attempts WHERE position_id IN ({ids})", (source,))
    conn.execute(f"DELETE FROM issues WHERE position_id IN ({ids})", (source,))
    n = conn.execute("DELETE FROM positions WHERE source = ? RETURNING id", (source,)).fetchall()
    conn.commit()
    return len(n)


def seed_demo_if_empty(conn: Connection) -> int:
    """With SEED_DEMO=1, load the demo puzzles into an empty database.

    Lets a fresh deployment be tried without running anything locally. Does
    nothing once any puzzles exist, so real puzzles are never mixed with demo ones.
    """
    if os.environ.get("SEED_DEMO", "").lower() not in ("1", "true", "yes"):
        return 0
    if conn.execute("SELECT 1 FROM positions LIMIT 1").fetchone():
        return 0
    return load_puzzles(conn, json.loads(DEMO_PUZZLES.read_text()))
