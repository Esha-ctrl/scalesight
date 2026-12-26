"""Capacity model: each endpoint's breaking point from its measured service times.

A request uses CPU in the app, the database and the proxy, measured per request by the tracer. Divided
by each container's CPU limit, the largest of these is the bottleneck, modelled as a single-server
queue: at λ requests per second the mean response time is R(λ) = L - S + S / (1 - λS), with L the
median latency of one request at a time and S the bottleneck's service time. Response times in such a
queue are close to exponential, so p95 ≈ ln(20)·R. The breaking point is the λ where p95 reaches the limit.

Growth terms scale a trace to a larger data size, per finding: an unbounded list grows every container's
CPU with the table; a missing index grows the database's share spent on that table's queries. Latency
grows by the CPU time added. Other costs stay as measured.
"""

import math

from scalesight import config
from scalesight.analyze.base import mentions
from scalesight.models import Finding, Prediction, Trace

P95_PER_MEAN = math.log(20)  # p95 of an exponential distribution, in units of its mean
GROWING = ("likely", "confirmed")  # "possible" findings add no growth


def breaking_rps(latency_ms: float, service_ms: float) -> float:
    """Requests per second at which p95 reaches the limit; 0 if one request alone is already too slow."""
    allowed_mean = config.P95_LIMIT_MS / P95_PER_MEAN
    queueing_room = allowed_mean - (latency_ms - service_ms)  # S / (1 - λS) may grow up to this
    if queueing_room <= service_ms:
        return 0.0
    return 1000 / service_ms * (1 - service_ms / queueing_room)


def predict(trace: Trace, findings: list[Finding], size: int, growth: bool = True) -> Prediction:
    """Predicted breaking point of the trace's endpoint at `size` rows, starting from the trace."""
    cpu = dict(trace.service.cpu_ms)
    ratio = size / trace.data_size
    problems = [f for f in findings if f.endpoint == trace.endpoint and f.confidence in GROWING]
    if growth and ratio != 1:
        if any(f.problem == "unbounded_query" for f in problems):
            cpu = {role: ms * ratio for role, ms in cpu.items()}
        else:
            tables = {f.evidence["table"] for f in problems if f.problem == "missing_index"}
            query_ms = sum(q.total_ms for q in trace.queries)
            scanned_ms = sum(q.total_ms for q in trace.queries if any(mentions(q.sql, t) for t in tables))
            if query_ms:
                cpu["db"] *= 1 + scanned_ms / query_ms * (ratio - 1)
    latency = trace.service.median_latency_ms + sum(cpu.values()) - sum(trace.service.cpu_ms.values())
    shares = {role: ms / config.LIMITS[role][0] for role, ms in cpu.items()}
    bottleneck = max(shares, key=shares.get)
    return Prediction(
        endpoint=trace.endpoint,
        data_size=size,
        from_size=trace.data_size,
        growth_terms=growth,
        latency_ms=latency,
        cpu_ms=cpu,
        bottleneck=bottleneck,
        service_ms=shares[bottleneck],
        breaking_rps=breaking_rps(latency, shares[bottleneck]),
    )
