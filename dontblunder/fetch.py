"""Download games from lichess and chess.com public APIs as PGN text."""

from __future__ import annotations

import json
import time
import urllib.request
from typing import Iterator

USER_AGENT = "dont-blunder/0.1 (+https://github.com/tdiethe/don-t-blunder-)"


def _get(url: str, accept: str) -> str:
    req = urllib.request.Request(url, headers={"Accept": accept, "User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as resp:
        return resp.read().decode("utf-8", errors="replace")


def lichess_user_pgn(username: str, max_games: int = 200, analysed_only: bool = True) -> str:
    """Games for a lichess user, with %eval/%clk comments where available."""
    url = (
        f"https://lichess.org/api/games/user/{username}?max={max_games}"
        f"&evals=true&clocks=true&opening=false&literate=false"
        + ("&analysed=true" if analysed_only else "")
    )
    return _get(url, "application/x-chess-pgn")


def chesscom_user_pgns(username: str, months: int = 3, pause: float = 1.0) -> Iterator[str]:
    """Monthly PGN archives for a chess.com user, newest first (no evals)."""
    archives = json.loads(
        _get(f"https://api.chess.com/pub/player/{username.lower()}/games/archives",
             "application/json")
    )["archives"]
    for url in reversed(archives[-months:]):
        yield _get(url + "/pgn", "application/x-chess-pgn")
        time.sleep(pause)  # chess.com asks for serial, unhurried requests


def chesscom_recent_games(username: str, max_games: int, max_months: int = 12,
                          pause: float = 1.0) -> list[str]:
    """Up to ``max_games`` of a chess.com user's most recent games, newest first."""
    import io

    from .ingest import iter_game_texts

    archives = json.loads(
        _get(f"https://api.chess.com/pub/player/{username.lower()}/games/archives",
             "application/json")
    )["archives"]
    games: list[str] = []
    for url in list(reversed(archives))[:max_months]:
        month = list(iter_game_texts(io.StringIO(_get(url + "/pgn", "application/x-chess-pgn"))))
        games.extend(reversed(month))  # each archive is oldest first
        if len(games) >= max_games:
            break
        time.sleep(pause)
    return games[:max_games]
