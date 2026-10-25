import pytest

from dontblunder import trueskill
from dontblunder.trueskill import Rating, rate_1vs1


def test_default_win_matches_reference_implementation():
    # Reference values from the `trueskill` package docs (draw_probability=0.1).
    w, l = rate_1vs1(Rating(), Rating())
    assert w.mu == pytest.approx(29.396, abs=1e-3)
    assert l.mu == pytest.approx(20.604, abs=1e-3)
    assert w.sigma == pytest.approx(7.171, abs=1e-3)
    assert l.sigma == pytest.approx(7.171, abs=1e-3)


def test_default_draw_matches_reference_implementation():
    a, b = rate_1vs1(Rating(), Rating(), drawn=True)
    assert a.mu == pytest.approx(25.0, abs=1e-3)
    assert b.mu == pytest.approx(25.0, abs=1e-3)
    assert a.sigma == pytest.approx(6.458, abs=1e-3)


def test_draw_pulls_ratings_together():
    strong, weak = Rating(30, 3), Rating(20, 3)
    s2, w2 = rate_1vs1(strong, weak, drawn=True)
    assert s2.mu < strong.mu and w2.mu > weak.mu


def test_upset_moves_more_than_expected_result():
    expected_w, _ = rate_1vs1(Rating(35, 4), Rating(15, 4))
    upset_w, _ = rate_1vs1(Rating(15, 4), Rating(35, 4))
    assert upset_w.mu - 15 > expected_w.mu - 35 > 0


def test_extreme_mismatch_is_numerically_stable():
    w, l = rate_1vs1(Rating(0, 0.5), Rating(60, 0.5))
    assert w.mu > 0 and l.mu < 60
    assert w.sigma > 0 and l.sigma > 0


def test_uncertain_player_moves_more():
    newbie, veteran = Rating(25, 8), Rating(25, 1)
    n2, v2 = rate_1vs1(newbie, veteran)
    assert n2.mu - 25 > 25 - v2.mu


def test_match_quality_and_elo_scale():
    assert trueskill.match_quality(Rating(25, 1), Rating(25, 1)) > \
        trueskill.match_quality(Rating(25, 1), Rating(35, 1))
    assert Rating().elo == 1500
    assert trueskill.to_elo(trueskill.from_elo(1800)) == pytest.approx(1800)
    # one BETA of difference is worth ~76% expected score, like 200 Elo
    p = trueskill.win_probability(Rating(25 + trueskill.BETA, 0), Rating(25, 0))
    assert p == pytest.approx(0.76, abs=0.01)
