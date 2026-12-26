"""Breaking points from load-test steps (CLAUDE.md §5.4: p95 over 1 s or more than 1% errors)."""

import math
from statistics import median
from typing import Literal

from scalesight import config
from scalesight.models import LoadStep, LoadTest


def targets() -> list[int]:
    """Offered rates for each step: START_RPS, then x STEP_FACTOR (rounded up, at least +1), up to MAX_RPS."""
    rates = [config.START_RPS]
    while (rate := max(rates[-1] + 1, math.ceil(rates[-1] * config.STEP_FACTOR))) <= config.MAX_RPS:
        rates.append(rate)
    return rates


def verdict(step: LoadStep) -> Literal["ok", "broke", "generator_limited"]:
    if step.p95_ms > config.P95_LIMIT_MS or step.error_rate > config.ERROR_RATE_LIMIT:
        return "broke"
    # With p95 under 1 s every simulated user keeps its one request per second, so a shortfall
    # means the generator itself could not keep up.
    if step.achieved_rps < config.GENERATOR_SHORTFALL * step.target_rps:
        return "generator_limited"
    return "ok"


def summary(tests: list[LoadTest]) -> dict:
    """Median breaking point over repeats and its spread; repeats that never broke are counted apart."""
    broke = sorted(t.breaking_rps for t in tests if t.breaking_rps is not None)
    return {
        "repeats": len(tests),
        "never_broke": len(tests) - len(broke),
        "median_rps": median(broke) if broke and len(broke) == len(tests) else None,
        "min_rps": broke[0] if broke else None,
        "max_rps": broke[-1] if broke else None,
    }
