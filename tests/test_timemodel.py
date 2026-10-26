import math
import random

import pytest

from dontblunder import timemodel, trueskill
from dontblunder.grading import Outcome
from dontblunder.timemodel import rate_attempt, scoring_time, time_weight
from dontblunder.trueskill import Rating, rate_1vs1, rate_two_teams

GAMMA = timemodel.GAMMA_PRIOR


def test_two_team_update_with_single_members_is_1v1():
    tau = trueskill.TAU
    a, b = Rating(27, 5), Rating(22, 3)
    (w,), (l,) = rate_two_teams(
        [(trueskill.with_dynamics(a, tau), 1.0)], [(trueskill.with_dynamics(b, tau), 1.0)]
    )
    w1, l1 = rate_1vs1(a, b)
    assert (w.mu, w.sigma, l.mu, l.sigma) == pytest.approx((w1.mu, w1.sigma, l1.mu, l1.sigma))


@pytest.mark.parametrize("outcome", list(Outcome))
def test_reference_time_reduces_to_plain_trueskill(outcome):
    user, puzzle = Rating(26, 6), Rating(24, 4)
    u, p, g = rate_attempt(user, puzzle, GAMMA, 0.0, outcome)
    if outcome is Outcome.PASS:
        u1, p1 = rate_1vs1(user, puzzle)
    elif outcome is Outcome.FAIL:
        p1, u1 = rate_1vs1(puzzle, user)
    else:
        u1, p1 = rate_1vs1(user, puzzle, drawn=True)
    assert (u.mu, u.sigma, p.mu, p.sigma) == pytest.approx((u1.mu, u1.sigma, p1.mu, p1.sigma))
    assert g.mu == GAMMA.mu  # x = 0 carries no information about time


def test_fast_solve_counts_for_more():
    user, puzzle = Rating(), Rating()
    fast, _, _ = rate_attempt(user, puzzle, GAMMA, time_weight(4), Outcome.PASS)
    slow, _, _ = rate_attempt(user, puzzle, GAMMA, time_weight(40), Outcome.PASS)
    assert fast.mu > slow.mu


def test_failing_with_lots_of_time_hurts_more():
    user, puzzle = Rating(), Rating()
    long_fail, _, _ = rate_attempt(user, puzzle, GAMMA, time_weight(40), Outcome.FAIL)
    short_fail, _, _ = rate_attempt(user, puzzle, GAMMA, time_weight(5), Outcome.FAIL)
    assert long_fail.mu < short_fail.mu


def test_gamma_direction():
    user, puzzle = Rating(), Rating()
    # Passing with little time, or failing with lots: time matters less than thought.
    assert rate_attempt(user, puzzle, GAMMA, time_weight(5), Outcome.PASS)[2].mu < GAMMA.mu
    assert rate_attempt(user, puzzle, GAMMA, time_weight(40), Outcome.FAIL)[2].mu < GAMMA.mu
    # Failing in a hurry, or only passing with lots of time: time matters more.
    assert rate_attempt(user, puzzle, GAMMA, time_weight(5), Outcome.FAIL)[2].mu > GAMMA.mu
    assert rate_attempt(user, puzzle, GAMMA, time_weight(40), Outcome.PASS)[2].mu > GAMMA.mu


def test_scoring_time_rules():
    assert scoring_time(Outcome.PASS, 20, 7.5) == 7.5
    assert scoring_time(Outcome.PASS, 20, 0.4) == timemodel.PASS_TIME_FLOOR
    assert scoring_time(Outcome.FAIL, 20, 2.0) == 20
    assert scoring_time(Outcome.PARTIAL, 20, 2.0) == 20


def test_time_limits_are_log_uniform_around_reference():
    rng = random.Random(0)
    limits = [timemodel.sample_time_limit(rng) for _ in range(5000)]
    assert min(limits) >= timemodel.T_MIN and max(limits) <= timemodel.T_MAX
    mean_x = sum(time_weight(t) for t in limits) / len(limits)
    assert abs(mean_x) < 0.1


def test_pass_probability_increases_with_time():
    user, puzzle = Rating(25, 2), Rating(25, 2)
    assert timemodel.pass_probability(user, puzzle, GAMMA, 5) < \
        timemodel.pass_probability(user, puzzle, GAMMA, 45)


def simulate(true_gamma: float, attempts: int = 30000, seed: int = 1) -> Rating:
    """Synthetic users/puzzles with known skills; return the learned gamma."""
    rng = random.Random(seed)
    beta, eps = trueskill.BETA, trueskill.draw_margin()
    true_users = [rng.gauss(25, 4) for _ in range(300)]
    true_puzzles = [rng.gauss(25, 4) for _ in range(500)]
    users = [Rating() for _ in true_users]
    puzzles = [Rating() for _ in true_puzzles]
    gamma = timemodel.GAMMA_PRIOR
    for _ in range(attempts):
        i, j = rng.randrange(len(users)), rng.randrange(len(puzzles))
        x = time_weight(timemodel.sample_time_limit(rng))
        diff = (true_users[i] + x * true_gamma + rng.gauss(0, beta)) - (true_puzzles[j] + rng.gauss(0, beta))
        outcome = Outcome.PASS if diff > eps else Outcome.FAIL if diff < -eps else Outcome.PARTIAL
        users[i], puzzles[j], gamma = rate_attempt(users[i], puzzles[j], gamma, x, outcome)
    return gamma


@pytest.mark.parametrize("true_gamma", [0.5, 2.0, 4.0])
def test_simulation_recovers_time_effect(true_gamma):
    learned = simulate(true_gamma)
    assert learned.mu == pytest.approx(true_gamma, rel=0.2, abs=0.25)
    assert learned.sigma < 0.5
