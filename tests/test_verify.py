import math

import pytest

from scalesight import config
from scalesight.models import LoadStep, LoadTest
from scalesight.verify.breakpoint import summary, targets, verdict
from scalesight.verify.loadtest import check_target

# Localhost guard


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:51000/api/orders",
        "http://localhost:51000/",
    ],
)
def test_guard_accepts_this_runs_local_port(url):
    check_target(url, {51000})


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:5432/",  # a local port this run did not publish
        "http://127.0.0.1/",  # no port
        "https://127.0.0.1:51000/",
        "http://example.com:51000/",
        "http://10.0.0.5:51000/",
        "http://0.0.0.0:51000/",
        "http://[::1]:51000/",
        "http://127.0.0.1.example.com:51000/",
        "http://user@example.com:51000@127.0.0.1:51000/",
        "http://127.0.0.1:51000@example.com/",
        "http://user@127.0.0.1:51000/",
        "http://127.0.0.1:99999/",
        "file:///etc/passwd",
    ],
)
def test_guard_refuses_anything_else(url):
    with pytest.raises(ValueError, match="refusing"):
        check_target(url, {51000})


# Steps and breaking points


def step(target, achieved=None, p95=100.0, failures=0, requests=None):
    achieved = target if achieved is None else achieved
    requests = round(achieved * 60) if requests is None else requests
    return LoadStep(
        target_rps=target,
        achieved_rps=achieved,
        requests=requests,
        failures=failures,
        p95_ms=p95,
        median_ms=50.0,
    )


def test_targets_grow_by_the_step_factor_and_stop_at_the_maximum():
    rates = targets()
    assert rates[:6] == [1, 2, 3, 5, 8, 12]
    assert rates[-1] <= config.MAX_RPS < math.ceil(rates[-1] * config.STEP_FACTOR)


def test_verdicts():
    assert verdict(step(10)) == "ok"
    assert verdict(step(10, p95=1001)) == "broke"
    assert verdict(step(10, failures=7, requests=600)) == "broke"  # 1.2% errors
    assert verdict(step(10, failures=6, requests=600)) == "ok"  # exactly 1%
    assert verdict(step(100, achieved=60)) == "generator_limited"
    assert verdict(step(10, requests=0)) == "broke"  # no answers at all


def load(breaking):
    stopped = "broke" if breaking else "max_rps"
    return LoadTest(
        endpoint="GET /x", url="/x", data_size=1, repeat=1, steps=[], stopped=stopped, breaking_rps=breaking
    )


def test_summary_reports_median_and_spread():
    assert summary([load(12), load(8), load(18)]) == {
        "repeats": 3,
        "never_broke": 0,
        "median_rps": 12,
        "min_rps": 8,
        "max_rps": 18,
    }


def test_summary_has_no_median_when_a_repeat_never_broke():
    assert summary([load(12), load(None), load(18)])["median_rps"] is None
