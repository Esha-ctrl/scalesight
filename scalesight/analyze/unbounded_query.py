"""Unbounded query: a list read with no limit, so its cost grows with the table."""

import re

from scalesight.analyze.base import Analyzer, columns_of, returns_many, table_of, unique_match
from scalesight.models import AppMap, Finding, QueryCall

SQL_LIMIT = re.compile(r"\blimit\b|\bfetch\s+(first|next)\b", re.I)


def is_limited(query: QueryCall) -> bool:
    if query.sql is not None:
        return bool(SQL_LIMIT.search(query.sql))
    return bool({"take", "limit"} & set(query.args))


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
