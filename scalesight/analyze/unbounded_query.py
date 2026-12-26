"""Unbounded query: a list read with no limit, so its cost grows with the table."""

from scalesight.analyze.base import (
    Analyzer,
    columns_of,
    failed_sizes,
    is_limited,
    measured,
    returns_many,
    table_of,
    traced,
    unique_match,
)
from scalesight.models import AppMap, Finding, Trace

# Data sizes grow 100x between steps; a response that grows at least this much grows with the table.
GROWTH = 10
# Growth is measured from at least this size, so a near-empty response ("[]" -> one row) is not growth.
MIN_PAYLOAD_BYTES = 1_000


class UnboundedQuery(Analyzer):
    problem = "unbounded_query"
    verifiable_by_load = True

    def analyze(self, app: AppMap) -> list[Finding]:
        findings = []
        for endpoint in app.endpoints:
            for query in endpoint.queries:
                if not returns_many(query) or is_limited(query):
                    continue
                table = table_of(app, query)
                filters = columns_of(table, query.filters) if table else []
                if table and unique_match(table, filters):
                    continue
                findings.append(
                    self.finding(
                        endpoint,
                        [query.code_ref],
                        {
                            "table": table.name if table else query.model,
                            "operation": query.operation,
                            "filters": filters,
                        },
                        # With no filter the result is the whole table; a filter on a non-unique
                        # column still grows, but more slowly.
                        "likely" if table and not query.filters else "possible",
                    )
                )
        return findings

    def with_trace(self, finding: Finding, traces: list[Trace]) -> Finding:
        runs = traced(finding, traces)
        if len(runs) < 2:
            return finding
        payload = {t.data_size: t.payload_bytes for t in runs}
        grows = payload[runs[-1].data_size] >= GROWTH * max(payload[runs[0].data_size], MIN_PAYLOAD_BYTES)
        evidence = {"payload_bytes": payload, "failed_at_sizes": failed_sizes(finding, traces)}
        return measured(finding, evidence, grows)
