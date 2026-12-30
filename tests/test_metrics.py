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


def test_sign_test_drops_ties_and_gives_the_exact_two_sided_p_value():
    result = metrics.sign_test([(1, 0)] * 4 + [(0, 1), (0.5, 0.5)])
    assert result == {"first_better": 4, "second_better": 1, "ties": 1, "p_value": 0.375}
    assert metrics.sign_test([(1, 1)])["p_value"] is None
    assert metrics.sign_test([(1, 0)] * 7)["p_value"] == pytest.approx(2 / 128)


def fix(before, after, passed=True, applied=True):
    return {
        "applied": applied,
        "started": applied,
        "functional_passed": passed if applied else None,
        "before": before,
        "after": after,
    }


FIXES = {
    "a": [fix([5, 5, 8], [12, 18, 12]), fix([5, 5, 8], [8, 8, 12]), fix([1, 1, 1], None, passed=False)],
    "b": [fix([2, 2, 2], [None, None, None]), fix([2, 2, 2], None, applied=False)],
}


def test_a_fix_counts_only_if_it_works_and_every_retest_beats_every_original_run():
    assert [metrics.raised(f) for f in FIXES["a"] + FIXES["b"]] == [True, False, False, True, False]


def test_fix_summary_counts_failures_against_the_fixes_and_gains_over_the_load_tested_ones():
    summary = metrics.fix_summary(FIXES)
    assert summary["fixes"] == 5 and summary["applied"] == 4 and summary["load_tested"] == 3
    assert summary["share_raised"] == 2 / 5
    assert summary["share_broke_functional_check"] == 1 / 4
    assert summary["median_gain"] == 12 / 5 and summary["no_longer_broke"] == 1


def test_grounding_counts_sentences_of_answered_explanations_only():
    two = {"explanation": [{}, {}], "impact": [{}]}
    explanations = [
        {"output": two, "ungrounded": ["one"]},
        {"output": two, "ungrounded": []},
        {"output": None, "ungrounded": []},
    ]
    assert metrics.grounding(explanations) == {
        "explained": 2,
        "sentences": 6,
        "ungrounded": 1,
        "share_grounded": 5 / 6,
    }
    assert metrics.grounding([])["share_grounded"] is None


def test_review_summary_counts_verdicts_and_leaves_rows_without_a_fix_out_of_the_fix_share():
    apps = {
        "a": [{"explanation": "correct", "fix": "works"}, {"explanation": "partly", "fix": "none"}],
        "b": [{"explanation": "correct", "fix": "flawed"}, {"explanation": "correct", "fix": "none"}],
    }
    result = metrics.review_summary(apps)
    assert result["explanations"] == {"correct": 3, "partly": 1}
    assert result["fixes"] == {"works": 1, "flawed": 1}
    assert result["share_correct"] == 0.75
    assert result["share_fix_works"] == 0.5
    low, high = result["share_correct_95ci"]
    assert low <= 0.75 <= high
