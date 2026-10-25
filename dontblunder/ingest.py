"""Mine real games for blunders and store them as puzzles.

Pipeline per game:

1. Walk the mainline and get an evaluation of each position. Lichess games
   often carry ``[%eval ...]`` comments; otherwise a quick, shallow Stockfish
   pass provides them.
2. Flag moves whose win% drop (for the mover) crosses the blunder threshold.
3. Re-analyse each flagged position deeply, evaluating *every* legal move,
   and keep it only if the played move is still a blunder at that depth.
"""

from __future__ import annotations

import bz2
import gzip
import io
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Iterator, TextIO

import chess
import chess.engine
import chess.pgn

from .db import Connection
from .engine import Engine, MoveEval
from .grading import (
    DEFAULT_THRESHOLDS,
    Outcome,
    Thresholds,
    classify,
    is_blunder_candidate,
    outcome_for,
    win_percent,
)


@dataclass
class IngestOptions:
    scan_depth: int = 10  # quick pass for games without %eval
    depth: int = 16  # full every-move analysis of candidates
    min_win_before: float = 25.0
    min_elo: int | None = None
    max_elo: int | None = None
    min_clock: float | None = None  # skip time-scramble blunders (seconds)
    require_evals: bool = False  # skip games without %eval (fast lichess DB mode)
    max_per_game: int = 3
    thresholds: Thresholds = DEFAULT_THRESHOLDS
    source: str = "pgn"


@dataclass
class Candidate:
    board: chess.Board
    move: chess.Move
    ply: int
    mover_elo: int | None
    clock: float | None
    headers: chess.pgn.Headers
    drop: float


def open_text(path: str | Path) -> TextIO:
    path = Path(path)
    if path.suffix == ".zst":
        import zstandard  # optional dependency, for lichess database dumps

        fh = path.open("rb")
        reader = zstandard.ZstdDecompressor().stream_reader(fh)
        return io.TextIOWrapper(reader, encoding="utf-8", errors="replace")
    if path.suffix == ".bz2":
        return bz2.open(path, "rt", encoding="utf-8", errors="replace")
    if path.suffix == ".gz":
        return gzip.open(path, "rt", encoding="utf-8", errors="replace")
    return path.open("r", encoding="utf-8", errors="replace")


_EVENT = re.compile(r"^\[Event ")


def iter_game_texts(fh: TextIO) -> Iterator[str]:
    """Split a PGN stream into per-game text chunks without parsing them.

    Cheap pre-filtering on the raw text (e.g. "has %eval?") matters when
    streaming a lichess monthly dump with ~100M games.
    """
    buf: list[str] = []
    for line in fh:
        if _EVENT.match(line) and buf and any(l.strip() and not l.startswith("[") for l in buf):
            yield "".join(buf)
            buf = []
        buf.append(line)
    if buf and "".join(buf).strip():
        yield "".join(buf)


def iter_games(texts: Iterable[str], require_evals: bool = False) -> Iterator[chess.pgn.Game]:
    for text in texts:
        if require_evals and "%eval" not in text:
            continue
        game = chess.pgn.read_game(io.StringIO(text))
        if game is not None and not game.errors:
            yield game


def _elo(headers: chess.pgn.Headers, color: chess.Color) -> int | None:
    raw = headers.get("WhiteElo" if color == chess.WHITE else "BlackElo", "")
    return int(raw) if raw.isdigit() else None


def _win(score: chess.engine.PovScore, color: chess.Color) -> float:
    s = score.pov(color)
    if s == chess.engine.MateGiven:
        return 100.0
    return win_percent(cp=s.score(), mate=s.mate())


def find_candidates(
    game: chess.pgn.Game, opts: IngestOptions, engine: Engine | None = None
) -> list[Candidate]:
    """Positions in ``game`` where the side to move then blundered."""
    if game.headers.get("Variant", "Standard").lower() not in ("standard", "from position"):
        return []
    nodes = list(game.mainline())
    if not nodes:
        return []
    # Lichess omits %eval after the final (mating) move.
    n_evals = sum(1 for n in nodes if n.eval() is not None)
    has_evals = n_evals > 0 and n_evals >= (len(nodes) - 1) * 0.8
    if not has_evals and (opts.require_evals or engine is None):
        return []

    board = game.board()
    prev_score: chess.engine.PovScore | None = None
    if not has_evals:
        prev_score = engine.evaluate(board, opts.scan_depth)

    out: list[Candidate] = []
    for ply, node in enumerate(nodes):
        mover = board.turn
        before = board.copy(stack=False)
        board.push(node.move)

        if has_evals:
            score = node.eval()
            if score is None and board.is_checkmate():
                score = chess.engine.PovScore(chess.engine.MateGiven, mover)
        elif board.is_game_over():
            score = None
            if board.is_checkmate():
                score = chess.engine.PovScore(chess.engine.MateGiven, mover)
        else:
            score = engine.evaluate(board, opts.scan_depth)

        if prev_score is not None and score is not None:
            elo = _elo(game.headers, mover)
            clock = node.clock()
            win_before, win_after = _win(prev_score, mover), _win(score, mover)
            if (
                is_blunder_candidate(win_before, win_after, opts.thresholds, opts.min_win_before)
                and (opts.min_elo is None or (elo is not None and elo >= opts.min_elo))
                and (opts.max_elo is None or (elo is not None and elo <= opts.max_elo))
                and (opts.min_clock is None or clock is None or clock >= opts.min_clock)
                and before.legal_moves.count() >= 2
            ):
                out.append(
                    Candidate(before, node.move, ply, elo, clock, game.headers, win_before - win_after)
                )
        prev_score = score
    # Prefer the biggest swings if a game is a blunder-fest.
    out.sort(key=lambda c: -c.drop)
    return out[: opts.max_per_game]


def game_url(headers: chess.pgn.Headers) -> str | None:
    for key in ("Site", "Link"):
        value = headers.get(key, "")
        if value.startswith("http"):
            return value
    return None


def store_position(
    conn: Connection,
    cand: Candidate,
    moves: list[MoveEval],
    opts: IngestOptions,
) -> int | None:
    """Insert a verified puzzle. Returns its id, or None if rejected/duplicate."""
    played = next((m for m in moves if m.uci == cand.move.uci()), None)
    if played is None:
        return None
    if classify(played.loss, opts.thresholds).value != "blunder":
        return None  # deeper analysis says it wasn't a blunder after all
    best_win = moves[0].win
    if best_win < opts.min_win_before:
        return None
    n_ok = sum(1 for m in moves if outcome_for(classify(m.loss, opts.thresholds)) is Outcome.PASS)

    epd = cand.board.epd()
    existing = conn.execute("SELECT id FROM positions WHERE epd = ?", (epd,)).fetchone()
    if existing:
        conn.execute("UPDATE positions SET occurrences = occurrences + 1 WHERE id = ?", (existing["id"],))
        return None

    h = cand.headers
    cur = conn.execute(
        """INSERT INTO positions (epd, fen, blunder_uci, blunder_san, blunder_loss, best_win,
               n_legal, n_ok, source, game_url, ply, white, black, mover_elo, time_control,
               clock_seconds, engine_depth)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id""",
        (
            epd, cand.board.fen(), played.uci, played.san, played.loss, best_win,
            len(moves), n_ok, opts.source, game_url(h), cand.ply, h.get("White"),
            h.get("Black"), cand.mover_elo, h.get("TimeControl"), cand.clock, opts.depth,
        ),
    )
    pid = cur.fetchone()["id"]
    conn.executemany(
        "INSERT INTO position_moves (position_id, uci, san, cp, mate, win, loss) VALUES (?,?,?,?,?,?,?)",
        [(pid, m.uci, m.san, m.cp, m.mate, round(m.win, 2), m.loss) for m in moves],
    )
    return pid


def ingest_games(
    conn: Connection,
    games: Iterable[chess.pgn.Game],
    engine: Engine,
    opts: IngestOptions,
    limit: int | None = None,
    log=print,
) -> int:
    added = 0
    for i, game in enumerate(games, 1):
        for cand in find_candidates(game, opts, engine):
            moves = engine.evaluate_all_moves(cand.board, opts.depth)
            if store_position(conn, cand, moves, opts) is not None:
                added += 1
        conn.commit()
        if i % 50 == 0:
            log(f"  {i} games scanned, {added} puzzles added")
        if limit is not None and added >= limit:
            break
    conn.commit()
    return added
