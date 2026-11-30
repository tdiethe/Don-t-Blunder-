"""Thinking time as part of the TrueSkill model.

The user's performance on a puzzle is

    s_u + x * gamma + noise,    x = log2(t / T_REF)

so ratings are defined at the reference time T_REF, and ``gamma`` is the
skill gained per *doubling* of thinking time. Because ``t`` is known, ``x`` is
just a number and ``gamma`` acts as a noise-free member of the user's team with
weight ``x``. That keeps the exact two-team TrueSkill update, and gamma is learned
online from every timed attempt.

``t`` is the time on the clock, for every outcome. The clock is set before
the puzzle is shown (at random, or by the player's choice of mode), so it says
nothing about the result. Scoring a pass at the time actually *used* would be
tempting (a 4 s solve looks stronger than a 30 s one), but how long someone
takes depends on the outcome itself: quick moves are mostly passes, full-clock
moves mostly fails and timeouts. That pushes gamma below zero ("more time makes
you worse") and skews ratings with it. Speed is rewarded in Puzzle Storm instead.

Learning gamma needs varied clocks, so rated puzzles get a log-uniform random
time limit centred (in log space) on T_REF.
"""

from __future__ import annotations

import math
import random

from . import trueskill
from .grading import Outcome
from .trueskill import Rating, rate_two_teams, with_dynamics

T_REF = 15.0
T_MIN = 5.0
T_MAX = 45.0
# Network/render slack allowed when checking the client's clock server-side.
GRACE_SECONDS = 2.0

# Prior: doubling your time is worth ~half a BETA (~100 Elo), quite uncertain.
GAMMA_PRIOR = Rating(trueskill.BETA / 2.0, trueskill.BETA / 2.0)
# gamma is updated on every attempt, so give it a little drift to stop it freezing.
GAMMA_TAU = 0.002


def time_weight(seconds: float) -> float:
    return math.log2(seconds / T_REF)


def sample_time_limit(rng: random.Random | None = None) -> int:
    rng = rng or random.Random()
    return round(math.exp(rng.uniform(math.log(T_MIN), math.log(T_MAX))))


# Clock modes for rated play. Ratings stay comparable across them because they're
# all defined at T_REF; only "varied" (and, across players, the others) teach gamma.
FIXED_CLOCKS = (10, 15, 30, 60)
ADAPTIVE_TARGET = 0.6  # predicted pass chance the adaptive clock aims for
# "untimed": no clock at all, for players used to long games. It's rated as if
# the player had UNTIMED_SECONDS, so a pass counts for less than with a clock
# (the time model credits the extra thinking time) and a fail costs more. It
# doesn't teach gamma: the time actually used isn't the time it's rated at.
UNTIMED = "untimed"
UNTIMED_SECONDS = 120
CLOCK_MODES = ("varied", "adaptive") + tuple(str(t) for t in FIXED_CLOCKS) + (UNTIMED,)


def learns_gamma(mode: str | None) -> bool:
    """Whether attempts with this clock teach gamma (the value of thinking time)."""
    return mode != UNTIMED


def adaptive_time_limit(user: Rating, puzzle: Rating, gamma: Rating,
                        target: float = ADAPTIVE_TARGET) -> int:
    """The clock (whole seconds in [T_MIN, T_MAX]) giving ``target`` pass chance.

    Pass chance rises with time while gamma > 0, so a bisection on log-time
    finds it; outside the range the nearest end is used."""
    if gamma.mu <= 0:
        return round(T_REF)
    lo, hi = math.log(T_MIN), math.log(T_MAX)
    if pass_probability(user, puzzle, gamma, T_MIN) >= target:
        return round(T_MIN)
    if pass_probability(user, puzzle, gamma, T_MAX) <= target:
        return round(T_MAX)
    for _ in range(40):
        mid = (lo + hi) / 2
        if pass_probability(user, puzzle, gamma, math.exp(mid)) < target:
            lo = mid
        else:
            hi = mid
    return round(math.exp(hi))


def time_limit_for(mode: str, user: Rating, puzzle: Rating, gamma: Rating,
                   rng: random.Random | None = None) -> int:
    if mode == "adaptive":
        return adaptive_time_limit(user, puzzle, gamma)
    if mode == UNTIMED:
        return UNTIMED_SECONDS
    if mode in CLOCK_MODES and mode != "varied":
        return int(mode)
    return sample_time_limit(rng)


def scoring_time(outcome: Outcome, time_limit: float, time_used: float) -> float:
    """The time an attempt is rated at: the clock it was given (see the module notes)."""
    return time_limit


def rate_attempt(
    user: Rating, puzzle: Rating, gamma: Rating, x: float, outcome: Outcome
) -> tuple[Rating, Rating, Rating]:
    """Update (user, puzzle, gamma) after an attempt scored at time weight ``x``."""
    u = with_dynamics(user, trueskill.TAU)
    p = with_dynamics(puzzle, trueskill.TAU)
    g = with_dynamics(gamma, GAMMA_TAU)
    user_team = [(u, 1.0), (g, x)]
    if outcome is Outcome.PASS:
        (u2, g2), (p2,) = rate_two_teams(user_team, [(p, 1.0)])
    elif outcome is Outcome.FAIL:
        (p2,), (u2, g2) = rate_two_teams([(p, 1.0)], user_team)
    else:
        (u2, g2), (p2,) = rate_two_teams(user_team, [(p, 1.0)], drawn=True)
    return u2, p2, g2


def pass_probability(user: Rating, puzzle: Rating, gamma: Rating, seconds: float) -> float:
    """Predicted chance the user passes (excluding partial credit) with ``seconds``."""
    x = time_weight(seconds)
    c2 = (2 * trueskill.BETA**2 + user.sigma**2 + puzzle.sigma**2 + x * x * gamma.sigma**2)
    c = math.sqrt(c2)
    eps = trueskill.draw_margin()
    return trueskill._cdf((user.mu + x * gamma.mu - puzzle.mu - eps) / c)


def _match_terms(user: Rating, puzzle: Rating, gamma: Rating, seconds: float) -> tuple[float, float, float]:
    """(c, t, eps): the user-vs-puzzle comparison at ``seconds``, scaled as in
    trueskill.rate_two_teams (user team = user + x·gamma)."""
    x = time_weight(seconds)
    c = math.sqrt(2 * trueskill.BETA**2 + user.sigma**2 + puzzle.sigma**2 + x * x * gamma.sigma**2)
    return c, (user.mu + x * gamma.mu - puzzle.mu) / c, trueskill.draw_margin() / c


def expected_information(user: Rating, puzzle: Rating, gamma: Rating, seconds: float) -> float:
    """Expected shrinkage of the user's and the puzzle's variance (σ², in μ units)
    from one attempt with ``seconds`` on the clock: how much the attempt teaches
    the rating system. Averages TrueSkill's variance update over the predicted
    chances of a pass, a partial (draw) and a fail."""
    c, t, eps = _match_terms(user, puzzle, gamma, seconds)
    p_pass = trueskill._cdf(t - eps)
    p_fail = trueskill._cdf(-t - eps)
    p_draw = max(1.0 - p_pass - p_fail, 0.0)
    w = (p_pass * trueskill._w_win(t, eps) + p_fail * trueskill._w_win(-t, eps)
         + p_draw * trueskill._w_draw(t, eps))
    return (user.sigma**4 + puzzle.sigma**4) / c**2 * w
