"""Missing index: a query filters or sorts on columns no index starts with."""

from scalesight.analyze.base import Analyzer, columns_of, is_limited, measured, table_of, traced
from scalesight.models import AppMap, Finding, Trace

# Below this many rows Postgres often prefers a sequential scan even when an index exists.
LARGE_TABLE_ROWS = 100_000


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
                elif not filters and sorts and sorts[0] not in leading and is_limited(query):
                    # Only a "first N rows" query can stop early by reading a sorted index;
                    # one that returns every row reads the whole table either way.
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

    def with_trace(self, finding: Finding, traces: list[Trace]) -> Finding:
        runs = traced(finding, traces)
        if not runs:
            return finding
        table, columns = finding.evidence["table"], finding.evidence["columns"]
        scans = {}
        for trace in runs:
            nodes = [n for p in trace.plans for n in p.nodes if n.relation == table]
            scans[trace.data_size] = {
                "seq_scan": any(
                    n.node_type == "Seq Scan"
                    and (
                        finding.evidence["used_for"] == "sort" or any(c in (n.filter or "") for c in columns)
                    )
                    for n in nodes
                ),
                "index_scan": any(n.index for n in nodes),
                "rows_removed_by_filter": max((n.rows_removed_by_filter for n in nodes), default=0),
            }
        large = [s for size, s in scans.items() if size >= LARGE_TABLE_ROWS]
        return measured(finding, {"scans": scans}, bool(large) and all(s["seq_scan"] for s in large))
