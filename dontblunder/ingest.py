"""Mine real games for blunders and store them as puzzles.

Pipeline per game:

1. Walk the mainline and get an evaluation of each position. Lichess games
   often carry ``[%eval ...]`` comments; otherwise a quick, shallow Stockfish
   pass provides them.
2. Flag moves whose win% drop (for the mover) crosses the blunder threshold.
3. Re-analyse each flagged position deeply, evaluating *every* legal move,
   and keep it only if the played move is still a blunder at that depth.

``ingest_texts`` runs this over a stream of PGN games with a pool of worker
processes (one Stockfish each), storing results in game order so that a
checkpoint in ``ingest_runs`` lets an interrupted run resume where it stopped.
"""

from __future__ import annotations

import bz2
import gzip
import io
import multiprocessing
import re
import time
from collections import deque
from concurrent.futures import ProcessPoolExecutor
import dataclasses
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
    depth: int = 12  # every-move analysis of candidates (matches depth 16 on ~99% of moves)
    min_win_before: float = 25.0
    min_elo: int | None = None
    max_elo: int | None = None
    min_clock: float | None = None  # skip time-scramble blunders (seconds)
    min_base_time: int | None = None  # skip faster time controls, e.g. 180 drops bullet
    require_evals: bool = False  # skip games without %eval (fast lichess DB mode)
    max_per_game: int = 3
    thresholds: Thresholds = DEFAULT_THRESHOLDS
    source: str = "pgn"
    # Count, for each known puzzle, the mined games that reached it (seen_games)
    # and blundered there (seen_blunders): its blunder rate. ingest_texts sets it.
    track_reached: bool = False


@dataclass
class Candidate:
    board: chess.Board
    move: chess.Move
    ply: int
    mover_elo: int | None
    clock: float | None
    headers: chess.pgn.Headers
    drop: float
    prev_uci: str | None = None  # the opponent's move that led to ``board``
    prev_san: str | None = None


def is_url(path: str | Path) -> bool:
    return str(path).startswith(("http://", "https://"))


class TruncatedDownload(IOError):
    """The server closed the connection before sending the whole file."""


class CheckedDownload(io.RawIOBase):
    """An HTTP response that raises TruncatedDownload instead of ending quietly.

    Python's http.client returns a plain end-of-file when a server hangs up
    early, even with bytes still owed under Content-Length. Long, slow
    downloads (a lichess month streamed for hours) do get cut off, and without
    this check a cut-off month would look finished."""

    def __init__(self, response):
        self.response = response
        length = response.headers.get("Content-Length")
        self.expected = int(length) if length and length.isdigit() else None
        self.received = 0

    def readable(self) -> bool:
        return True

    def readinto(self, buffer) -> int:
        n = self.response.readinto(buffer)
        self.received += n
        if n == 0 and len(buffer) and self.expected is not None and self.received < self.expected:
            raise TruncatedDownload(
                f"connection closed after {self.received:,} of {self.expected:,} bytes")
        return n

    def close(self) -> None:
        self.response.close()
        super().close()


def open_text(path: str | Path) -> TextIO:
    """Open a PGN file or http(s) URL as text, decompressing .zst/.bz2/.gz.

    URLs are streamed, so a lichess monthly dump (tens of GB) never touches
    the disk.
    """
    if is_url(path):
        import urllib.parse
        import urllib.request

        from .fetch import USER_AGENT

        url = str(path)
        name = urllib.parse.urlparse(url).path
        raw = CheckedDownload(urllib.request.urlopen(
            urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=120
        ))
    else:
        name = str(path)
        raw = Path(path).open("rb")
    if name.endswith(".zst"):
        import zstandard  # optional dependency, for lichess database dumps

        reader = zstandard.ZstdDecompressor().stream_reader(raw, closefd=True)
        return io.TextIOWrapper(reader, encoding="utf-8", errors="replace")
    if name.endswith(".bz2"):
        return bz2.open(raw, "rt", encoding="utf-8", errors="replace")
    if name.endswith(".gz"):
        return gzip.open(raw, "rt", encoding="utf-8", errors="replace")
    return io.TextIOWrapper(raw, encoding="utf-8", errors="replace")


_EVENT = re.compile(r"^\[Event ")


def iter_game_texts(fh: TextIO, skip: int = 0) -> Iterator[str]:
    """Split a PGN stream into per-game text chunks without parsing them.

    Cheap pre-filtering on the raw text (e.g. "has %eval?") matters when
    streaming a lichess monthly dump with ~100M games. ``skip`` games are
    passed over by counting ``[Event`` headers only, which is much faster than
    building their text (used when resuming deep into a file).
    """
    lines = iter(fh)
    buf: list[str] = []
    if skip:
        seen = 0
        for line in lines:
            if line.startswith("[Event "):
                seen += 1
                if seen > skip:
                    buf.append(line)
                    break
        else:
            return
    for line in lines:
        if _EVENT.match(line) and buf and any(l.strip() and not l.startswith("[") for l in buf):
            yield "".join(buf)
            buf = []
        buf.append(line)
    if buf and "".join(buf).strip():
        yield "".join(buf)


def _header(text: str, key: str) -> str | None:
    m = re.search(rf'^\[{key} "([^"]*)"\]', text, re.MULTILINE)
    return m.group(1) if m else None


def prefilter(text: str, opts: IngestOptions) -> bool:
    """Cheap checks on raw PGN text, before paying to parse the game."""
    if opts.require_evals and "%eval" not in text:
        return False
    if (_header(text, "Variant") or "Standard").lower() not in ("standard", "from position"):
        return False
    if opts.min_base_time is not None:
        base = (_header(text, "TimeControl") or "").split("+")[0]
        if not base.isdigit() or int(base) < opts.min_base_time:
            return False  # also drops correspondence ("-") and unknown
    if opts.min_elo is not None or opts.max_elo is not None:
        elos = [int(e) for e in (_header(text, "WhiteElo"), _header(text, "BlackElo"))
                if e and e.isdigit()]
        if not any((opts.min_elo is None or e >= opts.min_elo) and
                   (opts.max_elo is None or e <= opts.max_elo) for e in elos):
            return False
    return True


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
    prev_uci = prev_san = None  # the move before this one
    for ply, node in enumerate(nodes):
        mover = board.turn
        before = board.copy(stack=False)
        san = before.san(node.move)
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
                    Candidate(before, node.move, ply, elo, clock, game.headers, win_before - win_after,
                              prev_uci, prev_san)
                )
        prev_score = score
        prev_uci, prev_san = node.move.uci(), san
    # Prefer the biggest swings if a game is a blunder-fest.
    out.sort(key=lambda c: -c.drop)
    return out[: opts.max_per_game]


def reached_positions(game: chess.pgn.Game, opts: IngestOptions) -> set[str]:
    """The positions (EPD) in ``game`` where its mover *could* have been counted
    blundering: the same player filters as find_candidates (rating, clock, at
    least two legal moves). Counting these for known puzzles gives each puzzle's
    blunder rate: of the mined games that reached it, how many blundered there."""
    if game.headers.get("Variant", "Standard").lower() not in ("standard", "from position"):
        return set()
    out: set[str] = set()
    board = game.board()
    for node in game.mainline():
        elo = _elo(game.headers, board.turn)
        clock = node.clock()
        if ((opts.min_elo is None or (elo is not None and elo >= opts.min_elo))
                and (opts.max_elo is None or (elo is not None and elo <= opts.max_elo))
                and (opts.min_clock is None or clock is None or clock >= opts.min_clock)
                and board.legal_moves.count() >= 2):
            out.add(board.epd())
        board.push(node.move)
    return out


def game_url(headers: chess.pgn.Headers) -> str | None:
    from .security import safe_url  # PGN headers are untrusted text

    for key in ("Site", "Link"):
        url = safe_url(headers.get(key, ""))
        if url:
            return url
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
        # Another player blundered here: a strong hint the position is hard. The
        # blunder_elo columns hold these later blunderers (the first is mover_elo);
        # seen_games, the games that reached it, is counted in ingest_texts.
        elo = cand.mover_elo
        conn.execute(
            """UPDATE positions SET occurrences = occurrences + 1, seen_blunders = seen_blunders + ?,
                   blunder_elo_sum = blunder_elo_sum + ?, blunder_elo_n = blunder_elo_n + ?
               WHERE id = ?""",
            (1 if opts.track_reached else 0, elo or 0, 1 if elo else 0, existing["id"]))
        return None

    h = cand.headers
    cur = conn.execute(
        """INSERT INTO positions (epd, fen, blunder_uci, blunder_san, blunder_loss, best_win,
               n_legal, n_ok, source, game_url, ply, white, black, mover_elo, time_control,
               clock_seconds, engine_depth, verified, prev_uci, prev_san,
               seen_games, seen_blunders)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,?,?,?,?) RETURNING id""",
        (
            epd, cand.board.fen(), played.uci, played.san, played.loss, best_win,
            len(moves), n_ok, opts.source, game_url(h), cand.ply, h.get("White"),
            h.get("Black"), cand.mover_elo, h.get("TimeControl"), cand.clock, opts.depth,
            cand.prev_uci, cand.prev_san,
            # This game reached it and blundered there (counted when mining tracks
            # reaches: see ingest_texts).
            *((1, 1) if opts.track_reached else (0, 0)),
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


# ---------------------------------------------------------------------------
# Parallel, resumable ingestion

_worker: dict = {}


def _init_worker(opts: IngestOptions, engine_path: str | None, threads: int, hash_mb: int) -> None:
    import signal
    import threading

    signal.signal(signal.SIGINT, signal.SIG_IGN)  # the parent handles Ctrl-C
    engine = Engine(engine_path, threads=threads, hash_mb=hash_mb, own_process_group=True)
    _worker.update(engine=engine, opts=opts)
    # A worker process waits for its non-daemon threads (python-chess runs one
    # per engine) *before* normal exit hooks run, so close the engine from the
    # hook that runs first; concurrent.futures uses the same one.
    threading._register_atexit(engine.close)


def _analyse_text(text: str) -> tuple[list[tuple[dict, list[MoveEval]]], set[str]]:
    """Worker: parse one game, find candidates, evaluate every move of each.
    Also returns the positions the game reached (reached_positions)."""
    engine, opts = _worker["engine"], _worker["opts"]
    game = chess.pgn.read_game(io.StringIO(text))
    if game is None or game.errors:
        return [], set()
    out = []
    for cand in find_candidates(game, opts, engine):
        moves = engine.evaluate_all_moves(cand.board, opts.depth)
        out.append(({
            "fen": cand.board.fen(), "move": cand.move.uci(), "ply": cand.ply,
            "mover_elo": cand.mover_elo, "clock": cand.clock, "drop": cand.drop,
            "headers": dict(cand.headers), "prev_uci": cand.prev_uci, "prev_san": cand.prev_san,
        }, moves))
    return out, reached_positions(game, opts)


def _candidate(d: dict) -> Candidate:
    return Candidate(chess.Board(d["fen"]), chess.Move.from_uci(d["move"]), d["ply"],
                     d["mover_elo"], d["clock"], d["headers"], d["drop"],
                     d.get("prev_uci"), d.get("prev_san"))


@dataclass
class IngestStats:
    games_read: int = 0
    games_analysed: int = 0
    candidates: int = 0
    added: int = 0
    finished: bool = False  # every game in the input was handled
    out_of_time: bool = False  # stopped at the deadline


def ingest_texts(
    conn: Connection,
    texts: Iterable[str],
    opts: IngestOptions,
    *,
    workers: int = 1,
    threads: int = 1,
    hash_mb: int = 64,
    engine_path: str | None = None,
    limit: int | None = None,
    checkpoint: str | None = None,
    start_index: int = 0,
    deadline: float | None = None,
    commit_every: float = 2.0,
    progress_every: float = 30.0,
    on_position=None,
    log=print,
) -> IngestStats:
    """Mine PGN game texts with ``workers`` Stockfish processes.

    With ``checkpoint`` (e.g. the input file's path), progress is recorded in
    ``ingest_runs`` in the same transaction as the puzzles, and a later call with
    the same key skips the games already processed. If the caller has already
    skipped them (``iter_game_texts(fh, skip=n)``), pass ``start_index=n``.

    Work is committed in batches every ``commit_every`` seconds (one round trip
    per batch matters for a remote database). With ``deadline`` (a
    ``time.monotonic()`` value) no new games are started after it.

    ``on_position(candidate, position_id)`` is called for every verified puzzle,
    new or already in the database, inside the same transaction.
    """
    stats = IngestStats()
    skip = 0
    if checkpoint:
        row = conn.execute("SELECT * FROM ingest_runs WHERE source_file = ?", (checkpoint,)).fetchone()
        if row and row["finished"]:
            log(f"{checkpoint}: already fully ingested ({row['puzzles_added']} puzzles); skipping")
            return stats
        if row:
            skip = row["games_seen"]
            log(f"{checkpoint}: resuming after {skip} games ({row['puzzles_added']} puzzles so far)")
        else:
            conn.execute("INSERT INTO ingest_runs (source_file) VALUES (?)", (checkpoint,))
            conn.commit()

    # Every known puzzle position, to count the mined games that reach each one
    # (positions.seen_games): with seen_blunders, its blunder rate.
    opts = dataclasses.replace(opts, track_reached=True)
    known = {r["epd"] for r in conn.execute("SELECT epd FROM positions")}
    reached: dict[str, int] = {}  # counted since the last commit

    pending_added = 0  # puzzles stored since the last commit
    done_upto = skip  # every game before this index is fully handled
    started = last_log = last_commit = time.monotonic()

    def commit(finished: bool = False) -> None:
        """Commit stored puzzles together with the matching checkpoint."""
        nonlocal pending_added, last_commit
        if reached:
            conn.executemany("UPDATE positions SET seen_games = seen_games + ? WHERE epd = ?",
                             [(n, epd) for epd, n in reached.items()])
            reached.clear()
        if checkpoint:
            conn.execute(
                """UPDATE ingest_runs SET games_seen = ?, puzzles_added = puzzles_added + ?,
                       finished = ?, updated_at = CURRENT_TIMESTAMP WHERE source_file = ?""",
                (done_upto, pending_added, int(finished), checkpoint),
            )
        conn.commit()
        pending_added = 0
        last_commit = time.monotonic()

    def maybe_commit() -> None:
        if time.monotonic() - last_commit >= commit_every:
            commit()

    def maybe_log(force: bool = False) -> None:
        nonlocal last_log
        now = time.monotonic()
        if not force and now - last_log < progress_every:
            return
        last_log = now
        elapsed = max(now - started, 1e-9)
        eta = ""
        if limit and stats.added:
            eta = f", ETA {(limit - stats.added) / (stats.added / elapsed) / 60:.0f} min to {limit}"
        log(f"  {skip + stats.games_read} games read ({stats.games_read / elapsed:.0f}/s), "
            f"{stats.games_analysed} analysed, {stats.candidates} candidates, "
            f"{stats.added} puzzles ({stats.added / elapsed * 60:.1f}/min){eta}")

    window: deque = deque()
    reached_limit = False

    def handle_oldest() -> None:
        nonlocal reached_limit, done_upto, pending_added
        idx, fut = window.popleft()
        found, positions = fut.result()
        for epd in positions & known:  # counted before this game's own new puzzles
            reached[epd] = reached.get(epd, 0) + 1
        for cand_dict, moves in found:
            stats.candidates += 1
            cand = _candidate(cand_dict)
            pid = store_position(conn, cand, moves, opts)
            if pid is not None:
                known.add(cand.board.epd())  # its row counts this game already
                stats.added += 1
                pending_added += 1
                reached_limit = limit is not None and stats.added >= limit
            if on_position is not None:
                if pid is None:  # a duplicate (or rejected: then there's no row)
                    row = conn.execute("SELECT id FROM positions WHERE epd = ?",
                                       (cand.board.epd(),)).fetchone()
                    pid = row["id"] if row else None
                if pid is not None:
                    on_position(cand, pid)
        stats.games_analysed += 1
        done_upto = idx + 1  # every game up to idx is now done
        maybe_commit()
        maybe_log()

    max_inflight = max(4, workers * 4)
    # "spawn": forked workers would inherit the open database connection.
    executor = ProcessPoolExecutor(
        max_workers=workers, initializer=_init_worker,
        initargs=(opts, engine_path, threads, hash_mb),
        mp_context=multiprocessing.get_context("spawn"),
    )
    interrupted = False
    try:
        for idx, text in enumerate(texts, start=start_index):
            if idx < skip:
                if idx and idx % 1_000_000 == 0:
                    log(f"  skipping already-ingested games: {idx}/{skip}")
                continue
            if deadline is not None and time.monotonic() >= deadline:
                stats.out_of_time = True
                break
            stats.games_read += 1
            if prefilter(text, opts):
                window.append((idx, executor.submit(_analyse_text, text)))
                while len(window) >= max_inflight:
                    handle_oldest()
            elif not window:
                done_upto = idx + 1
                maybe_commit()
            if reached_limit:
                break
            maybe_log()
        else:
            stats.finished = True
        while window and not reached_limit:
            handle_oldest()
        stats.finished = stats.finished and not window  # every game handled
        if stats.finished:
            done_upto = skip + stats.games_read
        commit(finished=stats.finished)
    except BaseException as e:
        # Drop the uncommitted tail (at most ``commit_every`` seconds of work),
        # so the saved checkpoint always matches the saved puzzles.
        conn.rollback()
        reached.clear()
        interrupted = isinstance(e, KeyboardInterrupt)
        if interrupted:
            log("interrupted: progress is saved; run the same command again to resume")
        raise
    finally:
        executor.shutdown(wait=not interrupted, cancel_futures=True)
        maybe_log(force=True)
    return stats
