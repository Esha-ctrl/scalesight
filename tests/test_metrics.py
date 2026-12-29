"""Detection metrics on hand-made examples."""

import pytest

from scalesight import metrics

APPS = {
    "a": (
        {("n_plus_one", "GET /x"), ("missing_index", "GET /x")},
        {("n_plus_one", "GET /x"), ("no_backup", "(whole app)")},
    ),
    "b": ({("unbounded_query", "GET /y")}, {("unbounded_query", "GET /y")}),
}


def test_counts_pool_matches_over_apps_and_can_be_split_by_problem():
    assert metrics.counts(APPS) == {"tp": 2, "fp": 1, "fn": 1}
    assert metrics.counts(APPS, "missing_index") == {"tp": 0, "fp": 1, "fn": 0}


def test_precision_and_recall_are_none_when_there_is_nothing_to_divide_by():
    assert metrics.precision({"tp": 2, "fp": 1, "fn": 1}) == pytest.approx(2 / 3)
    assert metrics.recall({"tp": 0, "fp": 0, "fn": 0}) is None


def test_the_interval_is_reproducible_and_contains_the_point_estimate():
    summary = metrics.summary(APPS)
    low, high = summary["recall_95ci"]
    assert low <= summary["recall"] <= high
    assert metrics.summary(APPS) == summary


def test_a_perfect_reviewer_has_no_spread():
    perfect = {name: (labelled, labelled) for name, (_, labelled) in APPS.items()}
    assert metrics.summary(perfect)["precision_95ci"] == (1.0, 1.0)


def row(predicted, measured, held=False):
    within = None if held else 0.5 <= measured / max(predicted, 1) <= 2
    return {"predicted_rps": predicted, "measured_rps": measured, "held_above": held, "within_2x": within}


PREDICTED = {
    "a": [row(10, 12), row(100, 300), row(0.2, 1), row(900, None, held=True)],
    "b": [row(50, 20), row(5, 30)],
}


def test_within_2x_counts_floor_rows_unless_only_resolved_ones_are_asked_for():
    assert metrics.share_within_2x(PREDICTED) == pytest.approx(2 / 5)
    assert metrics.share_within_2x(PREDICTED, only_resolved=True) == pytest.approx(1 / 4)


def test_median_ratio_uses_resolved_rows_only():
    assert metrics.median_ratio(PREDICTED) == pytest.approx((1.2 + 3) / 2)


def test_breaks_first_and_rank_correlation():
    assert metrics.breaks_first(PREDICTED["a"]) is True
    assert metrics.breaks_first(PREDICTED["b"]) is False
    assert metrics.spearman(PREDICTED["a"]) == pytest.approx(1.0)
    assert metrics.spearman(PREDICTED["b"]) is None
