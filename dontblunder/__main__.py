"""Command line: ``python -m dontblunder <command> ...``."""

from __future__ import annotations

import argparse
import io
import json
import os
import random
import sys
from pathlib import Path

from . import db
from .ingest import IngestOptions, ingest_texts, is_url, iter_game_texts, open_text
from .puzzles_json import DEMO_PUZZLES, delete_source, export_puzzles, load_puzzles

def _opts(args, source: str) -> IngestOptions:
    return IngestOptions(
        scan_depth=args.scan_depth, depth=args.depth, min_elo=args.min_elo,
        max_elo=args.max_elo, min_clock=args.min_clock, min_base_time=args.min_base_time,
        require_evals=getattr(args, "require_evals", False), source=source,
    )


def _run(conn, texts, args, source: str, checkpoint: str | None = None) -> None:
    stats = ingest_texts(
        conn, texts, _opts(args, source), workers=args.workers, threads=args.threads,
        hash_mb=args.hash, limit=args.limit, checkpoint=checkpoint,
        progress_every=args.progress_every,
    )
    total = conn.execute("SELECT COUNT(*) AS n FROM positions").fetchone()["n"]
    print(f"added {stats.added} puzzles from {stats.games_analysed} analysed games "
          f"({total} in database)")


def cmd_ingest(args) -> None:
    conn = db.connect(args.db)
    for path in args.files:
        print(f"ingesting {path}")
        key = None if args.no_resume else (path if is_url(path) else str(Path(path).resolve()))
        with open_text(path) as fh:
            _run(conn, iter_game_texts(fh), args, args.source, checkpoint=key)


def cmd_mine_lichess(args) -> None:
    from .lichess_db import mine

    conn = db.connect(args.db)
    opts = _opts(args, "lichess")
    opts.require_evals = True
    stats = mine(conn, opts, minutes=args.minutes, months=args.months, limit=args.limit,
                 workers=args.workers, threads=args.threads, hash_mb=args.hash,
                 progress_every=args.progress_every)
    total = conn.execute("SELECT COUNT(*) AS n FROM positions").fetchone()["n"]
    why = "time budget used" if stats.out_of_time else "done"
    print(f"{why}: added {stats.added} puzzles from {stats.games_analysed} analysed games "
          f"({total} in database)")


def cmd_process_imports(args) -> None:
    from .imports import process_imports

    process_imports(db.connect(args.db), minutes=args.minutes, workers=args.workers,
                    threads=args.threads, hash_mb=args.hash, progress_every=args.progress_every)


def cmd_lichess(args) -> None:
    from .fetch import lichess_user_pgn

    conn = db.connect(args.db)
    pgn = lichess_user_pgn(args.username, args.max, analysed_only=not args.all)
    _run(conn, iter_game_texts(io.StringIO(pgn)), args, "lichess")


def cmd_chesscom(args) -> None:
    from .fetch import chesscom_user_pgns

    conn = db.connect(args.db)
    for pgn in chesscom_user_pgns(args.username, args.months):
        _run(conn, iter_game_texts(io.StringIO(pgn)), args, "chesscom")


def cmd_demo(args) -> None:
    """Weak-Stockfish self-play games -> puzzles. Synthetic, for trying the app."""
    import chess
    import chess.engine
    import chess.pgn

    from .engine import find_stockfish

    rng = random.Random(args.seed)
    texts = []
    with chess.engine.SimpleEngine.popen_uci(find_stockfish()) as sf:
        for g in range(args.games):
            skill = rng.choice([0, 1, 2, 3, 4, 5])
            sf.configure({"Skill Level": skill})
            board = chess.Board()
            game = chess.pgn.Game()
            game.headers.update(Event="Demo self-play", Site="?", White=f"Stockfish skill {skill}",
                                Black=f"Stockfish skill {skill}", Round=str(g + 1))
            node = game
            while not board.is_game_over() and board.ply() < 160:
                move = sf.play(board, chess.engine.Limit(depth=rng.choice([1, 2, 3, 5]))).move
                node = node.add_variation(move)
                board.push(move)
            game.headers["Result"] = board.result(claim_draw=True)
            texts.append(str(game))
            print(f"  game {g + 1}/{args.games} ({board.ply()} plies)")
    _run(db.connect(args.db), texts, args, "demo")


def cmd_export(args) -> None:
    out = export_puzzles(db.connect(args.db))
    Path(args.out).write_text(json.dumps(out, indent=1))
    print(f"exported {len(out)} positions to {args.out}")


def cmd_load(args) -> None:
    n = load_puzzles(db.connect(args.db), json.loads(Path(args.file).read_text()))
    print(f"loaded {n} positions")


def cmd_stats(args) -> None:
    conn = db.connect(args.db)
    rows = conn.execute(
        "SELECT source, COUNT(*) AS n FROM positions GROUP BY source ORDER BY source").fetchall()
    out = {"puzzles": {r["source"]: r["n"] for r in rows},
           "attempts": conn.execute("SELECT COUNT(*) AS n FROM attempts").fetchone()["n"]}
    if args.source:
        print(out["puzzles"].get(args.source, 0))
    else:
        print(json.dumps(out))


def cmd_recheck(args) -> None:
    from .recheck import recheck

    stats = recheck(db.connect(args.db), args.minutes, depth=args.depth, workers=args.workers,
                    threads=args.threads, hash_mb=args.hash, limit=args.limit)
    print(json.dumps(stats.__dict__))


def cmd_rerate(args) -> None:
    from .service import rerate

    print(json.dumps(rerate(db.connect(args.db))))


def cmd_priors(args) -> None:
    from . import priors

    conn = db.connect(args.db)
    if args.report_only:
        print(json.dumps(priors.run(conn), indent=1))
    else:
        priors.daily(conn)


def cmd_delete_source(args) -> None:
    conn = db.connect(args.db)
    n = conn.execute("SELECT COUNT(*) AS n FROM positions WHERE source = ?",
                     (args.source,)).fetchone()["n"]
    if not args.yes:
        print(f"{n} puzzles have source {args.source!r}; re-run with --yes to delete them")
        return
    print(f"deleted {delete_source(conn, args.source)} puzzles with source {args.source!r}")


def cmd_serve(args) -> None:
    import uvicorn

    from .app import create_app

    uvicorn.run(create_app(args.db), host=args.host, port=args.port)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="dontblunder", description="Don't Blunder?? tools")
    p.add_argument("--db", default=None,
                   help="SQLite path or postgres:// URL (default: $DATABASE_URL, else data/dontblunder.sqlite3)")
    sub = p.add_subparsers(dest="cmd", required=True)

    def engine_args(sp):
        sp.add_argument("--depth", type=int, default=12,
                        help="depth for every-move analysis (12 matches 16 on 98.7%% of moves, 16x faster)")
        sp.add_argument("--scan-depth", type=int, default=10, help="depth for games without %%eval")
        sp.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 1),
                        help="parallel Stockfish processes (default: CPUs - 1)")
        sp.add_argument("--threads", type=int, default=1, help="threads per Stockfish process")
        sp.add_argument("--hash", type=int, default=64, help="hash per Stockfish process (MB)")
        sp.add_argument("--min-base-time", type=int,
                        help="skip games with a base time under N seconds (180 drops bullet)")
        sp.add_argument("--progress-every", type=float, default=30.0, help="seconds between progress lines")
        sp.add_argument("--min-elo", type=int)
        sp.add_argument("--max-elo", type=int)
        sp.add_argument("--min-clock", type=float, help="skip blunders made with < N seconds left")
        sp.add_argument("--limit", type=int, help="stop after adding N puzzles")

    sp = sub.add_parser("ingest", help="mine PGN files or URLs (.pgn/.zst/.bz2/.gz) for blunders")
    sp.add_argument("files", nargs="+", metavar="FILE_OR_URL",
                    help="e.g. https://database.lichess.org/standard/lichess_db_standard_rated_2026-09.pgn.zst")
    sp.add_argument("--source", default="pgn", help="label, e.g. lichess or chesscom")
    sp.add_argument("--require-evals", action="store_true",
                    help="only games with [%%eval] comments (fast; for lichess dumps)")
    sp.add_argument("--no-resume", action="store_true",
                    help="ignore saved progress and don't record any (resuming is on by default)")
    engine_args(sp)
    sp.set_defaults(func=cmd_ingest)

    sp = sub.add_parser(
        "mine-lichess",
        help="mine the lichess open database for a while (newest unfinished month first)")
    sp.add_argument("--minutes", type=float, default=25, help="time budget")
    sp.add_argument("--months", nargs="*", metavar="YYYY-MM",
                    help="specific months instead of the newest published ones")
    engine_args(sp)
    sp.set_defaults(func=cmd_mine_lichess, min_base_time=180, min_clock=10.0)

    sp = sub.add_parser("process-imports",
                        help="work the queue of players' game imports from the site")
    sp.add_argument("--minutes", type=float, default=20, help="time budget")
    engine_args(sp)
    sp.set_defaults(func=cmd_process_imports)

    sp = sub.add_parser("lichess", help="fetch a lichess user's games and mine them")
    sp.add_argument("username")
    sp.add_argument("--max", type=int, default=200)
    sp.add_argument("--all", action="store_true", help="include games without server analysis")
    engine_args(sp)
    sp.set_defaults(func=cmd_lichess)

    sp = sub.add_parser("chesscom", help="fetch a chess.com user's games and mine them")
    sp.add_argument("username")
    sp.add_argument("--months", type=int, default=1)
    engine_args(sp)
    sp.set_defaults(func=cmd_chesscom)

    sp = sub.add_parser("demo", help="generate synthetic puzzles from weak engine self-play")
    sp.add_argument("--games", type=int, default=20)
    sp.add_argument("--seed", type=int, default=1)
    engine_args(sp)
    sp.set_defaults(func=cmd_demo)

    sp = sub.add_parser("export-json", help="dump puzzles + move evals to JSON")
    sp.add_argument("out")
    sp.set_defaults(func=cmd_export)

    sp = sub.add_parser("load-json", help="load puzzles from export-json output")
    sp.add_argument("file", nargs="?", default=str(DEMO_PUZZLES),
                    help="JSON file (default: the bundled demo puzzles)")
    sp.set_defaults(func=cmd_load)

    sp = sub.add_parser("stats", help="puzzle counts by source (JSON), or one source's count")
    sp.add_argument("--source", help="print just this source's puzzle count")
    sp.set_defaults(func=cmd_stats)

    sp = sub.add_parser("recheck", help="re-verify puzzles analysed before move verification "
                                        "(most-played first); then run rerate")
    sp.add_argument("--minutes", type=float, default=10, help="time budget")
    engine_args(sp)
    sp.set_defaults(func=cmd_recheck)

    sp = sub.add_parser("rerate", help="recompute all ratings by replaying every rated attempt")
    sp.set_defaults(func=cmd_rerate)

    sp = sub.add_parser("priors", help="fit puzzle priors from puzzle features; apply them if switched on")
    sp.add_argument("--report-only", action="store_true", help="fit and report, change no puzzle")
    sp.set_defaults(func=cmd_priors)

    sp = sub.add_parser("delete-source",
                        help="delete puzzles from one source (e.g. demo), with their attempts")
    sp.add_argument("source")
    sp.add_argument("--yes", action="store_true", help="actually delete")
    sp.set_defaults(func=cmd_delete_source)

    sp = sub.add_parser("serve", help="run the web app")
    sp.add_argument("--host", default="127.0.0.1")
    sp.add_argument("--port", type=int, default=8000)
    sp.set_defaults(func=cmd_serve)

    args = p.parse_args(argv)
    try:
        args.func(args)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    sys.exit(main())
