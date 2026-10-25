"""Two-player TrueSkill (Herbrich, Minka & Graepel, 2006) with draws.

Each puzzle attempt is a 1v1 "game" between a user and a position:

* user finds an acceptable move   -> user wins
* user plays an inaccuracy        -> draw (partial credit)
* user plays a mistake / blunder  -> position wins

Only the 1v1 case is needed, so this is the closed-form update rather than
full factor-graph message passing. Implemented here (no dependency) so the
same maths can be ported to mobile clients later.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import NormalDist

_N = NormalDist()

MU = 25.0
SIGMA = MU / 3.0
BETA = SIGMA / 2.0
TAU = SIGMA / 100.0
DRAW_PROBABILITY = 0.10

# 1 BETA of skill difference ~ 76% expected score ~ 200 Elo points.
ELO_PER_MU = 200.0 / BETA
ELO_ANCHOR = 1500.0


@dataclass(frozen=True)
class Rating:
    mu: float = MU
    sigma: float = SIGMA

    @property
    def conservative(self) -> float:
        """Skill we are ~99% confident the player exceeds (for leaderboards)."""
        return self.mu - 3.0 * self.sigma

    @property
    def elo(self) -> int:
        """Elo-like display number for the mean skill."""
        return round(to_elo(self.mu))


def to_elo(mu: float) -> float:
    return ELO_ANCHOR + (mu - MU) * ELO_PER_MU


def from_elo(elo: float) -> float:
    return MU + (elo - ELO_ANCHOR) / ELO_PER_MU


def draw_margin(draw_probability: float = DRAW_PROBABILITY, beta: float = BETA) -> float:
    return _N.inv_cdf((draw_probability + 1.0) / 2.0) * math.sqrt(2.0) * beta


def _pdf(x: float) -> float:
    return math.exp(-0.5 * x * x) / math.sqrt(2.0 * math.pi)


def _cdf(x: float) -> float:
    return 0.5 * math.erfc(-x / math.sqrt(2.0))


def _v_win(t: float, eps: float) -> float:
    x = t - eps
    denom = _cdf(x)
    if denom < 1e-300:
        return -x  # asymptote of pdf(x)/cdf(x) as x -> -inf
    return _pdf(x) / denom


def _w_win(t: float, eps: float) -> float:
    v = _v_win(t, eps)
    w = v * (v + t - eps)
    return min(max(w, 0.0), 1.0)


def _v_draw(t: float, eps: float) -> float:
    a, b = -eps - t, eps - t
    denom = _cdf(b) - _cdf(a)
    if denom < 1e-300:
        return -t - eps if t > 0 else -t + eps
    return (_pdf(a) - _pdf(b)) / denom


def _w_draw(t: float, eps: float) -> float:
    a, b = -eps - t, eps - t
    denom = _cdf(b) - _cdf(a)
    if denom < 1e-300:
        return 1.0
    v = _v_draw(t, eps)
    w = v * v + (b * _pdf(b) - a * _pdf(a)) / denom
    return min(max(w, 0.0), 1.0)


def rate_1vs1(
    winner: Rating,
    loser: Rating,
    drawn: bool = False,
    *,
    beta: float = BETA,
    tau: float = TAU,
    draw_probability: float = DRAW_PROBABILITY,
) -> tuple[Rating, Rating]:
    """Return updated (winner, loser). If ``drawn`` the order is irrelevant."""
    var_w = winner.sigma**2 + tau**2
    var_l = loser.sigma**2 + tau**2
    c2 = 2.0 * beta**2 + var_w + var_l
    c = math.sqrt(c2)
    t = (winner.mu - loser.mu) / c
    eps = draw_margin(draw_probability, beta) / c

    if drawn:
        v, w = _v_draw(t, eps), _w_draw(t, eps)
    else:
        v, w = _v_win(t, eps), _w_win(t, eps)

    new_w = Rating(
        winner.mu + var_w / c * v,
        math.sqrt(var_w * max(1.0 - var_w / c2 * w, 1e-6)),
    )
    new_l = Rating(
        loser.mu - var_l / c * v,
        math.sqrt(var_l * max(1.0 - var_l / c2 * w, 1e-6)),
    )
    return new_w, new_l


def win_probability(a: Rating, b: Rating, beta: float = BETA) -> float:
    """P(a beats b), ignoring draws."""
    c = math.sqrt(2.0 * beta**2 + a.sigma**2 + b.sigma**2)
    return _cdf((a.mu - b.mu) / c)


def match_quality(a: Rating, b: Rating, beta: float = BETA) -> float:
    """TrueSkill match quality in (0, 1]; 1 means a perfectly even match."""
    c2 = 2.0 * beta**2 + a.sigma**2 + b.sigma**2
    return math.sqrt(2.0 * beta**2 / c2) * math.exp(-((a.mu - b.mu) ** 2) / (2.0 * c2))
