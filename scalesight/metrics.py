"""Detection metrics: a reviewer's findings matched to the frozen labels by (problem, endpoint),
pooled over apps, with bootstrap 95% confidence intervals that resample whole apps."""

import random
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


def interval(
    apps: Apps, statistic: Callable[[dict[str, int]], float | None], problem: str | None = None
) -> tuple[float, float] | None:
    """Percentile 95% interval of the statistic over resamples of whole apps (with replacement)."""
    names = sorted(apps)
    rng = random.Random(config.SEED)
    values = []
    for _ in range(config.BOOTSTRAP_RESAMPLES):
        sample = {str(i): apps[name] for i, name in enumerate(rng.choices(names, k=len(names)))}
        value = statistic(counts(sample, problem))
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
        "precision_95ci": interval(apps, precision, problem),
        "recall": recall(c),
        "recall_95ci": interval(apps, recall, problem),
    }
