"""Turning engine evaluations into "was that move OK?".

Everything is measured in *win probability* (0-100, from the mover's point of
view) rather than raw centipawns. A 300cp drop from +12 to +9 changes nothing,
while a 100cp drop from +0.5 to -0.5 matters a lot; win% captures that. The
curve and the inaccuracy/mistake/blunder bands (10/20/30 win% points) are the
ones lichess uses, so classifications will feel familiar to players.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

MATE_CP = 10_000
WIN_CURVE_K = 0.00368208  # lichess' fitted constant


def win_percent(cp: int | None = None, mate: int | None = None) -> float:
    """Win% for the side the score is relative to.

    ``mate`` is moves-to-mate (positive = we mate, negative = we get mated,
    0 = we are already checkmated).
    """
    if mate is not None:
        if mate > 0:
            return 100.0
        return 0.0
    if cp is None:
        raise ValueError("need cp or mate")
    cp = max(-1000, min(1000, cp))
    return 50.0 + 50.0 * (2.0 / (1.0 + math.exp(-WIN_CURVE_K * cp)) - 1.0)


class Classification(str, Enum):
    BEST = "best"
    GOOD = "good"
    INACCURACY = "inaccuracy"
    MISTAKE = "mistake"
    BLUNDER = "blunder"


class Outcome(str, Enum):
    PASS = "pass"  # user beats the puzzle
    PARTIAL = "partial"  # draw
    FAIL = "fail"  # puzzle beats the user


@dataclass(frozen=True)
class Thresholds:
    """Win% loss (vs the best move) boundaries."""

    inaccuracy: float = 10.0
    mistake: float = 20.0
    blunder: float = 30.0
    # Losses below this count as "best" even if not the engine's top move,
    # to absorb engine noise between near-equal moves.
    best: float = 2.0


DEFAULT_THRESHOLDS = Thresholds()


def classify(loss: float, t: Thresholds = DEFAULT_THRESHOLDS) -> Classification:
    if loss < t.best:
        return Classification.BEST
    if loss < t.inaccuracy:
        return Classification.GOOD
    if loss < t.mistake:
        return Classification.INACCURACY
    if loss < t.blunder:
        return Classification.MISTAKE
    return Classification.BLUNDER


def outcome_for(c: Classification) -> Outcome:
    if c in (Classification.BEST, Classification.GOOD):
        return Outcome.PASS
    if c is Classification.INACCURACY:
        return Outcome.PARTIAL
    return Outcome.FAIL


def is_blunder_candidate(
    win_before: float,
    win_after: float,
    t: Thresholds = DEFAULT_THRESHOLDS,
    min_win_before: float = 25.0,
) -> bool:
    """Is a played move a blunder worth turning into a puzzle?

    Positions that were already lost (win% < ``min_win_before``) are skipped:
    "blundering" a dead-lost position teaches nothing.
    """
    return win_before >= min_win_before and (win_before - win_after) >= t.blunder
