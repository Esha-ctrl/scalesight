import math

import pytest

from scalesight import config
from scalesight.models import CodeRef, Finding, HeldLoad, Service, Trace, TracedQuery
from scalesight.predict.capacity import P95_PER_MEAN, breaking_rps, hold_rate, predict


def p95_ms(rate, latency_ms, service_ms):
    """The model's own queue: p95 at `rate` requests per second."""
    utilisation = rate * service_ms / 1000
    return P95_PER_MEAN * (latency_ms - service_ms + service_ms / (1 - utilisation))


@pytest.mark.parametrize(("latency", "service"), [(10, 10), (12, 4), (200, 150), (40, 1)])
def test_breaking_point_is_where_p95_reaches_the_limit(latency, service):
    rate = breaking_rps(latency, service)
    assert p95_ms(rate, latency, service) == pytest.approx(config.P95_LIMIT_MS)
    assert p95_ms(rate * 0.9, latency, service) < config.P95_LIMIT_MS


def test_known_answer():
    # S = 10 ms alone: mean allowed 1000 / ln 20 = 333.8 ms, so λ = 100 * (1 - 10 / 333.8) = 97.0 rps
    assert breaking_rps(10, 10) == pytest.approx(97.0, abs=0.05)


def test_too_slow_even_alone_breaks_at_zero():
    assert breaking_rps(latency_ms=400, service_ms=350) == 0.0


def trace(endpoint, latency, cpu, queries=(), size=1_000):
    return Trace(
        endpoint=endpoint,
        data_size=size,
        url="/",
        status=200,
        latency_ms=latency,
        payload_bytes=100,
        connections_opened=0,
        queries=[TracedQuery(sql=sql, calls=1, total_ms=ms, rows=1) for sql, ms in queries],
        plans=[],
        app_restarts=0,
        service=Service(samples=100, median_latency_ms=latency, cpu_ms=cpu),
    )


def finding(problem, endpoint, table, confidence="likely"):
    return Finding(
        problem=problem,
        endpoint=endpoint,
        code_refs=[CodeRef(file="a.ts", start_line=1, end_line=2)],
        evidence={"table": table},
        source="code",
        confidence=confidence,
        verifiable_by_load=True,
    )


def test_bottleneck_is_the_largest_cpu_share_per_limit():
    # the proxy has half a CPU, so its 3 ms count as 6 ms of its capacity
    result = predict(trace("GET /a", 12, {"app": 5.0, "db": 1.0, "proxy": 3.0}), [], 1_000)
    assert (result.bottleneck, result.service_ms) == ("proxy", 6.0)
    assert result.breaking_rps == pytest.approx(breaking_rps(12, 6))


def test_unbounded_list_grows_every_containers_cpu_with_the_table():
    base = trace("GET /items", 30, {"app": 2.0, "db": 1.0, "proxy": 0.5})
    grown = predict(base, [finding("unbounded_query", "GET /items", "items")], 100_000)
    assert grown.cpu_ms == {"app": 200.0, "db": 100.0, "proxy": 50.0}
    assert grown.latency_ms == pytest.approx(30 + 350 - 3.5)
    assert grown.breaking_rps == 0.0


def test_missing_index_grows_the_database_share_spent_on_that_table():
    queries = [('SELECT * FROM "Order" WHERE "userId" = $1', 3.0), ('SELECT * FROM "User"', 1.0)]
    base = trace("GET /orders", 10, {"app": 2.0, "db": 1.0, "proxy": 0.2}, queries)
    grown = predict(base, [finding("missing_index", "GET /orders", "Order")], 10_000)
    assert grown.cpu_ms["db"] == pytest.approx(1.0 * (1 + 0.75 * 9))
    assert grown.cpu_ms["app"] == 2.0 and grown.bottleneck == "db"


def test_without_growth_terms_or_for_possible_findings_nothing_grows():
    base = trace("GET /items", 30, {"app": 2.0, "db": 1.0, "proxy": 0.5})
    unbounded = finding("unbounded_query", "GET /items", "items")
    assert predict(base, [unbounded], 100_000, growth=False).latency_ms == 30
    possible = finding("unbounded_query", "GET /items", "items", confidence="possible")
    assert predict(base, [possible], 100_000).latency_ms == 30
    assert math.isclose(predict(base, [unbounded], 1_000).latency_ms, 30)


def service(latency, cpu):
    return Service(samples=100, median_latency_ms=latency, cpu_ms=cpu)


@pytest.mark.parametrize(
    ("latency", "cpu", "rate"),
    [
        (10, {"app": 2.0, "db": 10.0, "proxy": 1.0}, 40),  # 40% of 1000 / 10 ms
        (10, {"app": 2.0, "db": 1.0, "proxy": 1.0}, 100),  # 200 rps, capped
        (10, {"app": 2.0, "db": 1.0, "proxy": 5.0}, 40),  # the proxy's half CPU makes 5 ms count as 10
        (200, {"app": 199.0, "db": 1.0, "proxy": 1.0}, 2),  # breaks at just over 2 rps
        (400, {"app": 350.0, "db": 1.0, "proxy": 1.0}, None),  # too slow alone: nothing would overlap
    ],
)
def test_hold_rate_aims_at_the_busy_share_up_to_the_cap(latency, cpu, rate):
    assert hold_rate(service(latency, cpu)) == rate


def held(cpu, error_rate=0.0):
    return HeldLoad(
        offered_rps=40,
        achieved_rps=40.0,
        p95_ms=50.0,
        error_rate=error_rate,
        cpu_ms=cpu,
        idle_cpu_ms_per_s={},
    )


def test_cpu_under_load_replaces_one_at_a_time_cpu():
    base = trace("GET /orders", 10, {"app": 2.0, "db": 4.0, "proxy": 1.0})
    base.service.load = held({"app": 2.0, "db": 12.0, "proxy": 1.0})
    result = predict(base, [], 1_000)
    assert (result.cpu_from, result.bottleneck, result.service_ms) == ("load", "db", 12.0)
    assert result.latency_ms == 10  # one request alone is as fast as measured; load adds only queueing
    assert result.breaking_rps == pytest.approx(breaking_rps(10, 12))


def test_a_hold_with_errors_is_not_used():
    base = trace("GET /orders", 10, {"app": 2.0, "db": 4.0, "proxy": 1.0})
    base.service.load = held({"app": 0.1, "db": 0.1, "proxy": 0.1}, error_rate=0.5)
    result = predict(base, [], 1_000)
    assert (result.cpu_from, result.service_ms) == ("one_at_a_time", 4.0)
