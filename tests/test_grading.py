import pytest

from dontblunder.grading import (
    Classification,
    Outcome,
    classify,
    is_blunder_candidate,
    outcome_for,
    win_percent,
)


def test_win_percent_curve():
    assert win_percent(cp=0) == pytest.approx(50)
    assert win_percent(cp=300) + win_percent(cp=-300) == pytest.approx(100)
    assert win_percent(cp=100) == pytest.approx(59.1, abs=0.1)
    assert win_percent(cp=5000) == win_percent(cp=1000)  # clamped
    assert win_percent(mate=3) == 100
    assert win_percent(mate=-2) == 0
    assert win_percent(mate=0) == 0  # already mated


def test_same_cp_loss_matters_more_when_balanced():
    assert win_percent(cp=50) - win_percent(cp=-50) > win_percent(cp=900) - win_percent(cp=800)


@pytest.mark.parametrize(
    "loss,cls,outcome",
    [
        (0.0, Classification.BEST, Outcome.PASS),
        (5.0, Classification.GOOD, Outcome.PASS),
        (12.0, Classification.INACCURACY, Outcome.PARTIAL),
        (25.0, Classification.MISTAKE, Outcome.FAIL),
        (45.0, Classification.BLUNDER, Outcome.FAIL),
    ],
)
def test_classify(loss, cls, outcome):
    assert classify(loss) is cls
    assert outcome_for(cls) is outcome


def test_blunder_candidate():
    assert is_blunder_candidate(60, 20)
    assert not is_blunder_candidate(60, 40)  # only a mistake
    assert not is_blunder_candidate(15, 0)  # already lost
