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


def test_passing_on_a_short_clock_counts_for_more():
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


def test_attempts_are_scored_at_the_clock_they_were_given():
    for outcome in Outcome:
        assert scoring_time(outcome, 20, 7.5) == 20
        assert scoring_time(outcome, 20, 0.4) == 20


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


def simulate(true_gamma: float, attempts: int = 30000, seed: int = 1, score_at_time_used: bool = False) -> Rating:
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
        if score_at_time_used:  # the old rule: passes at the time used (quick), the rest at the full clock
            limit = timemodel.T_REF * 2 ** x
            used = rng.uniform(0.2, 0.8) * limit if outcome is Outcome.PASS else limit
            x = time_weight(max(used, 3.0)) if outcome is Outcome.PASS else x
        users[i], puzzles[j], gamma = rate_attempt(users[i], puzzles[j], gamma, x, outcome)
    return gamma


@pytest.mark.parametrize("true_gamma", [0.5, 2.0, 4.0])
def test_simulation_recovers_time_effect(true_gamma):
    learned = simulate(true_gamma)
    assert learned.mu == pytest.approx(true_gamma, rel=0.2, abs=0.25)
    assert learned.sigma < 0.5


def test_scoring_at_the_time_used_biases_gamma_down():
    """Why attempts are scored at the clock: how long a player takes depends on
    the outcome, so scoring passes at the time used drags gamma below zero even
    when extra time really helps (what the live site showed: ≈ -159 per doubling)."""
    true_gamma = 2.0  # ~100 rating points per doubling
    assert simulate(true_gamma, score_at_time_used=True).mu < 0
    assert simulate(true_gamma).mu == pytest.approx(true_gamma, rel=0.2)


def test_adaptive_clock_hits_the_target_pass_chance():
    gamma = timemodel.GAMMA_PRIOR
    user = Rating(25.0, 3.0)
    for puzzle_mu in (22.0, 25.0, 27.0):
        puzzle = Rating(puzzle_mu, 3.0)
        t = timemodel.adaptive_time_limit(user, puzzle, gamma)
        assert timemodel.T_MIN <= t <= timemodel.T_MAX
        if timemodel.T_MIN < t < timemodel.T_MAX:
            p = timemodel.pass_probability(user, puzzle, gamma, t)
            assert abs(p - timemodel.ADAPTIVE_TARGET) < 0.02
    # Harder puzzles get more time; impossible/trivial ones hit the ends.
    times = [timemodel.adaptive_time_limit(user, Rating(m, 3.0), gamma) for m in (15, 24, 25, 26, 40)]
    assert times == sorted(times) and times[0] == timemodel.T_MIN and times[-1] == timemodel.T_MAX
    # If time doesn't (yet) seem to help, fall back to the reference clock.
    assert timemodel.adaptive_time_limit(user, puzzle, Rating(-1.0, 1.0)) == timemodel.T_REF


def test_clock_modes():
    u = p = Rating()
    g = timemodel.GAMMA_PRIOR
    assert timemodel.time_limit_for("10", u, p, g) == 10
    assert timemodel.time_limit_for("30", u, p, g) == 30
    assert timemodel.time_limit_for("60", u, p, g) == 60
    assert timemodel.time_limit_for("untimed", u, p, g) == timemodel.UNTIMED_SECONDS
    assert not timemodel.learns_gamma("untimed") and timemodel.learns_gamma("varied") and timemodel.learns_gamma(None)
    assert timemodel.time_limit_for("adaptive", u, p, g) == timemodel.adaptive_time_limit(u, p, g)
    for mode in ("varied", "999", "nonsense"):
        assert timemodel.T_MIN <= timemodel.time_limit_for(mode, u, p, g) <= timemodel.T_MAX
