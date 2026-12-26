"""N+1 queries: a query that runs once per item of a loop."""

from scalesight.analyze.base import Analyzer, measured, mentions, returns_many, table_of, traced
from scalesight.models import AppMap, Finding, Trace

REPEATED = 2  # one statement run this many times in a single request is a loop of queries


class NPlusOne(Analyzer):
    problem = "n_plus_one"
    verifiable_by_load = True

    def analyze(self, app: AppMap) -> list[Finding]:
        findings = []
        for endpoint in app.endpoints:
            list_queries = [q for q in endpoint.queries if q.loop is None and returns_many(q)]
            for query in endpoint.queries:
                if query.loop is None:
                    continue
                table = table_of(app, query)
                findings.append(
                    self.finding(
                        endpoint,
                        [query.loop, query.code_ref],
                        {
                            "table": table.name if table else query.model,
                            "operation": query.operation,
                            # A list read in the same handler is most likely what the loop walks over.
                            "list_query_in_handler": bool(list_queries),
                        },
                        "likely" if list_queries else "possible",
                    )
                )
        return findings

    def with_trace(self, finding: Finding, traces: list[Trace]) -> Finding:
        runs = traced(finding, traces)
        if not runs:
            return finding
        calls = {
            t.data_size: max(
                (q.calls for q in t.queries if mentions(q.sql, finding.evidence["table"])), default=0
            )
            for t in runs
        }
        return measured(finding, {"calls_per_request": calls}, max(calls.values()) >= REPEATED)
