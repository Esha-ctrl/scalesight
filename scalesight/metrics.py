"""Detection metrics (a reviewer's findings matched to the frozen labels by (problem, endpoint),
pooled over apps) and prediction metrics (predicted vs. measured breaking points), with bootstrap
95% confidence intervals that resample whole apps."""

import math
import random
import statistics
from collections import Counter
from collections.abc import Callable

from scalesight import config

Key = tuple[str, str]  # (problem, endpoint)
Apps = dict[str, tuple[set[Key], set[Key]]]  # app -> (found, labelled)


def counts(apps: Apps, problem: str | None = None) -> dict[str, int]:
    """True positives, false positives and false negatives pooled over apps, for one problem or all."""
    total = {"tp": 0, "fp": 0, "fn": 0}
    for found, labelled in apps.values():
        if problem:
            found, labelled = ({k for k in keys if k[0] == problem} for keys in (found, labelled))
        total["tp"] += len(found & labelled)
        total["fp"] += len(found - labelled)
        total["fn"] += len(labelled - found)
    return total


def precision(c: dict[str, int]) -> float | None:
    return c["tp"] / (c["tp"] + c["fp"]) if c["tp"] + c["fp"] else None


def recall(c: dict[str, int]) -> float | None:
    return c["tp"] / (c["tp"] + c["fn"]) if c["tp"] + c["fn"] else None


def interval(apps: dict, statistic: Callable[[dict], float | None]) -> tuple[float, float] | None:
    """Percentile 95% interval of the statistic over resamples of whole apps (with replacement)."""
    names = sorted(apps)
    rng = random.Random(config.SEED)
    values = []
    for _ in range(config.BOOTSTRAP_RESAMPLES):
        sample = {str(i): apps[name] for i, name in enumerate(rng.choices(names, k=len(names)))}
        value = statistic(sample)
        if value is not None:
            values.append(value)
    if not values:
        return None
    values.sort()
    return values[int(0.025 * (len(values) - 1))], values[int(0.975 * (len(values) - 1))]


def summary(apps: Apps, problem: str | None = None) -> dict:
    c = counts(apps, problem)
    return c | {
        "precision": precision(c),
        "precision_95ci": interval(apps, lambda sample: precision(counts(sample, problem))),
        "recall": recall(c),
        "recall_95ci": interval(apps, lambda sample: recall(counts(sample, problem))),
    }


def sign_test(pairs: list[tuple[float, float]]) -> dict:
    """Exact two-sided sign test on paired values (one pair per app); ties are dropped."""
    first, second = sum(a > b for a, b in pairs), sum(a < b for a, b in pairs)
    n = first + second
    tail = sum(math.comb(n, i) for i in range(min(first, second) + 1)) / 2**n
    return {
        "first_better": first,
        "second_better": second,
        "ties": len(pairs) - n,
        "p_value": min(1.0, 2 * tail) if n else None,
    }


Rows = dict[str, list[dict]]  # app -> comparison rows: predicted_rps, measured_rps, held_above, within_2x


def resolved(row: dict) -> bool:
    """Measured between the load test's first step and its top: neither floor nor ceiling."""
    return row["measured_rps"] is not None and row["measured_rps"] > config.START_RPS


def share_within_2x(apps: Rows, only_resolved: bool = False) -> float | None:
    rows = [r for rs in apps.values() for r in rs if r["within_2x"] is not None]
    rows = [r for r in rows if resolved(r)] if only_resolved else rows
    return sum(r["within_2x"] for r in rows) / len(rows) if rows else None


def median_ratio(apps: Rows) -> float | None:
    """Median of measured / predicted over resolved rows; predictions below the first step count as it."""
    ratios = [
        r["measured_rps"] / max(r["predicted_rps"], config.START_RPS)
        for rs in apps.values()
        for r in rs
        if resolved(r)
    ]
    return statistics.median(ratios) if ratios else None


def _measured(row: dict) -> float:
    return float("inf") if row["held_above"] else row["measured_rps"]


def _known(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r["held_above"] or r["measured_rps"] is not None]  # drops mixed repeats


def breaks_first(rows: list[dict]) -> bool | None:
    """Is the endpoint predicted to break first among those measured to break first (ties included)?"""
    rows = _known(rows)
    if len(rows) < 2:
        return None
    lowest = min(map(_measured, rows))
    first = min(rows, key=lambda r: r["predicted_rps"])
    return _measured(first) == lowest


def _ranks(values: list[float]) -> list[float]:
    ordered = sorted(values)
    return [ordered.index(v) + (ordered.count(v) - 1) / 2 for v in values]  # ties share their mean rank


def spearman(rows: list[dict]) -> float | None:
    """Rank correlation of predicted and measured capacity in one app; None below 3 endpoints or no spread."""
    rows = _known(rows)
    if len(rows) < 3:
        return None
    x, y = _ranks([r["predicted_rps"] for r in rows]), _ranks([_measured(r) for r in rows])
    if len(set(x)) < 2 or len(set(y)) < 2:
        return None
    return statistics.correlation(x, y)


def share(values: list) -> float | None:
    known = [v for v in values if v is not None]
    return sum(known) / len(known) if known else None


def prediction_summary(apps: Rows) -> dict:
    per_app_first = {a: breaks_first(rs) for a, rs in apps.items()}
    per_app_rho = {a: spearman(rs) for a, rs in apps.items()}
    rhos = [v for v in per_app_rho.values() if v is not None]
    return {
        "endpoints": sum(map(len, apps.values())),
        "resolved_endpoints": sum(resolved(r) for rs in apps.values() for r in rs),
        "within_2x": share_within_2x(apps),
        "within_2x_95ci": interval(apps, share_within_2x),
        "within_2x_resolved": share_within_2x(apps, only_resolved=True),
        "within_2x_resolved_95ci": interval(apps, lambda sample: share_within_2x(sample, True)),
        "median_measured_over_predicted": median_ratio(apps),
        "median_ratio_95ci": interval(apps, median_ratio),
        "breaks_first_correct": share(list(per_app_first.values())),
        "breaks_first_per_app": per_app_first,
        "spearman_median": statistics.median(rhos) if rhos else None,
        "spearman_per_app": per_app_rho,
    }


Fixes = dict[str, list[dict]]  # app -> fix results: applied, started, functional_passed, before, after


def _capacities(breaking: list[int | None]) -> list[float]:
    return [float("inf") if rps is None else rps for rps in breaking]  # None: never broke


def raised(fix: dict) -> bool:
    """Works and raised the breaking point beyond the run-to-run spread: every retest above every original."""
    if not fix["functional_passed"] or not fix["after"]:
        return False
    return min(_capacities(fix["after"])) > max(_capacities(fix["before"]))


def gain(fix: dict) -> float:
    """Median breaking point after the fix over the median before; inf if it no longer broke."""
    return statistics.median(_capacities(fix["after"])) / statistics.median(_capacities(fix["before"]))


def _every(apps: Fixes) -> list[dict]:
    return [fix for fixes in apps.values() for fix in fixes]


def share_raised(apps: Fixes) -> float | None:
    fixes = _every(apps)
    return sum(map(raised, fixes)) / len(fixes) if fixes else None


def share_broke_check(apps: Fixes) -> float | None:
    checked = [f for f in _every(apps) if f["functional_passed"] is not None]
    return sum(not f["functional_passed"] for f in checked) / len(checked) if checked else None


def fix_summary(apps: Fixes) -> dict:
    """Fix metrics over every fix with a diff; one that does not apply or start counts as not raising."""
    fixes = _every(apps)
    tested = [f for f in fixes if f["functional_passed"] and f["after"]]
    gains = [gain(f) for f in tested]
    return {
        "fixes": len(fixes),
        "applied": sum(f["applied"] for f in fixes),
        "started": sum(bool(f["started"]) for f in fixes),
        "functional_checked": sum(f["functional_passed"] is not None for f in fixes),
        "load_tested": len(tested),
        "raised": sum(map(raised, fixes)),
        "share_raised": share_raised(apps),
        "share_raised_95ci": interval(apps, share_raised),
        "share_broke_functional_check": share_broke_check(apps),
        "share_broke_functional_check_95ci": interval(apps, share_broke_check),
        "median_gain": statistics.median(gains) if gains else None,
        "no_longer_broke": sum(g == float("inf") for g in gains),
    }


def grounding(explanations: list[dict]) -> dict:
    """How many explanation and impact sentences cite only code lines or evidence fields that were sent.
    This checks that each cited source exists, not that it supports the sentence."""
    answered = [e for e in explanations if e["output"]]
    sentences = sum(len(e["output"]["explanation"]) + len(e["output"]["impact"]) for e in answered)
    ungrounded = sum(len(e["ungrounded"]) for e in answered)
    return {
        "explained": len(answered),
        "sentences": sentences,
        "ungrounded": ungrounded,
        "share_grounded": (sentences - ungrounded) / sentences if sentences else None,
    }


def _verdicts(apps: dict[str, list[dict]], column: str) -> list[str]:
    return [row[column] for rows in apps.values() for row in rows if row[column] != "none"]


def share_judged(apps: dict[str, list[dict]], column: str, verdict: str) -> float | None:
    verdicts = _verdicts(apps, column)
    return verdicts.count(verdict) / len(verdicts) if verdicts else None


def review_summary(apps: dict[str, list[dict]]) -> dict:
    """Counts of each verdict on the explanations and on their fixes ("none" rows have no fix), and the
    share judged correct or working, from a review sheet's verdicts grouped by app."""
    return {
        "explanations": dict(Counter(_verdicts(apps, "explanation"))),
        "fixes": dict(Counter(_verdicts(apps, "fix"))),
        "share_correct": share_judged(apps, "explanation", "correct"),
        "share_correct_95ci": interval(apps, lambda sample: share_judged(sample, "explanation", "correct")),
        "share_fix_works": share_judged(apps, "fix", "works"),
        "share_fix_works_95ci": interval(apps, lambda sample: share_judged(sample, "fix", "works")),
    }
