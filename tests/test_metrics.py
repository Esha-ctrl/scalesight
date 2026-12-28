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
