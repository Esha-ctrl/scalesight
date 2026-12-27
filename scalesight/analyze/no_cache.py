"""No caching of hot reads: a GET endpoint runs the same reads for every caller, with nothing cached."""

from scalesight import config
from scalesight.analyze.base import Analyzer, measured, traced
from scalesight.models import AppMap, Finding, QueryCall, Trace

AGGREGATES = {"count", "aggregate", "groupBy"}


def is_read(query: QueryCall) -> bool:
    return query.picks_columns is not None or query.operation in AGGREGATES


class NoCache(Analyzer):
    problem = "no_cache"
    verifiable_by_load = True

    def analyze(self, app: AppMap) -> list[Finding]:
        findings = []
        for endpoint in app.endpoints:
            if endpoint.method not in ("GET", "ANY") or "{" in endpoint.path or endpoint.caching:
                continue
            # No path parameters and no filters: every caller gets the same answer.
            shared = [q for q in endpoint.queries if is_read(q) and not q.filters]
            if shared:
                evidence = {"reads": [f"{q.operation} {q.model or '?'}" for q in shared]}
                findings.append(self.finding(endpoint, [q.code_ref for q in shared], evidence, "possible"))
        return findings

    def with_trace(self, finding: Finding, traces: list[Trace]) -> Finding:
        runs = traced(finding, traces)
        if not runs:
            return finding
        db_ms = {t.data_size: round(sum(q.total_ms for q in t.queries), 2) for t in runs}
        return measured(finding, {"db_ms": db_ms}, db_ms[runs[-1].data_size] >= config.EXPENSIVE_READ_MS)
