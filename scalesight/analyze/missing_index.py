"""Missing index: a query filters or sorts on columns no index starts with."""

from scalesight.analyze.base import Analyzer, columns_of, table_of
from scalesight.models import AppMap, Finding


class MissingIndex(Analyzer):
    problem = "missing_index"
    verifiable_by_load = True

    def analyze(self, app: AppMap) -> list[Finding]:
        findings, seen = [], set()
        for endpoint in app.endpoints:
            for query in endpoint.queries:
                table = table_of(app, query)
                if table is None:
                    continue
                keys = [table.primary_key] + [i.columns for i in table.indexes]
                leading = {key[0] for key in keys if key}
                filters, sorts = columns_of(table, query.filters), columns_of(table, query.sorts)
                if filters and not leading & set(filters):
                    columns, used_for, confidence = filters, "filter", "likely"
                elif not filters and sorts and sorts[0] not in leading:
                    columns, used_for, confidence = sorts[:1], "sort", "possible"
                else:
                    continue
                if (endpoint.method, endpoint.path, table.name, tuple(columns)) in seen:
                    continue
                seen.add((endpoint.method, endpoint.path, table.name, tuple(columns)))
                findings.append(
                    self.finding(
                        endpoint,
                        [query.code_ref],
                        {
                            "table": table.name,
                            "columns": columns,
                            "used_for": used_for,
                            "operation": query.operation,
                            "existing_keys": [key for key in keys if key],
                        },
                        confidence,
                    )
                )
        return findings
