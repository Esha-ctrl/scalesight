"""Over-fetching: a list query reads whole rows when the code could name the columns it needs."""

from scalesight.analyze.base import (
    Analyzer,
    columns_of,
    measured,
    mentions,
    returns_many,
    table_of,
    traced,
    unique_match,
)
from scalesight.models import AppMap, Finding, Trace


class OverFetching(Analyzer):
    problem = "over_fetching"
    verifiable_by_load = True

    def analyze(self, app: AppMap) -> list[Finding]:
        findings = []
        for endpoint in app.endpoints:
            for query in endpoint.queries:
                table = table_of(app, query)
                if table is None or query.picks_columns is not False or not returns_many(query):
                    continue
                if unique_match(table, columns_of(table, query.filters)):
                    continue  # at most one row
                evidence = {
                    "table": table.name,
                    "columns": [c.name for c in table.columns],
                    "operation": query.operation,
                    "includes_relations": "include" in query.args or "with" in query.args,
                }
                # "possible" only: which fields the client really uses is not known from the back end.
                findings.append(self.finding(endpoint, [query.code_ref], evidence, "possible"))
        return findings

    def with_trace(self, finding: Finding, traces: list[Trace]) -> Finding:
        runs = traced(finding, traces)
        if not runs:
            return finding
        sizes = {}
        for trace in runs:
            rows = sum(q.rows for q in trace.queries if mentions(q.sql, finding.evidence["table"]))
            sizes[trace.data_size] = {
                "payload_bytes": trace.payload_bytes,
                "rows": rows,
                "bytes_per_row": round(trace.payload_bytes / rows) if rows else None,
            }
        return measured(finding, {"sizes": sizes}, confirmed=False)
