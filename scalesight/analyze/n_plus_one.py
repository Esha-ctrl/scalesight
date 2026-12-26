"""N+1 queries: a query that runs once per item of a loop."""

from scalesight.analyze.base import Analyzer, returns_many, table_of
from scalesight.models import AppMap, Finding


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
