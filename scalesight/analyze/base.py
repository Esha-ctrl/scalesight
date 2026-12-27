"""Analyser interface and the query facts the analysers share."""

import re
from abc import ABC, abstractmethod
from typing import Literal

from scalesight.models import AppMap, CodeRef, Endpoint, ExternalCall, Finding, QueryCall, Table, Trace

SQL_LIMIT = re.compile(r"\blimit\b|\bfetch\s+(first|next)\b", re.I)
SQL_AGGREGATE_ONLY = re.compile(r"^\s*select\s+(count|sum|avg|min|max)\s*\((?!.*\bgroup\s+by\b)", re.I | re.S)


class Analyzer(ABC):
    problem: str
    verifiable_by_load: bool

    @abstractmethod
    def analyze(self, app: AppMap) -> list[Finding]:
        """Findings from the code alone; traces add evidence later."""

    def with_trace(self, finding: Finding, traces: list[Trace]) -> Finding:
        """The finding with measured evidence from its endpoint's traces (one per data size)."""
        return finding

    def finding(
        self,
        endpoint: Endpoint,
        code_refs: list[CodeRef],
        evidence: dict,
        confidence: Literal["likely", "possible"],
    ) -> Finding:
        return Finding(
            problem=self.problem,
            endpoint=f"{endpoint.method} {endpoint.path}",
            code_refs=code_refs,
            evidence=evidence,
            source="code",
            confidence=confidence,
            verifiable_by_load=self.verifiable_by_load,
        )


def table_of(app: AppMap, query: QueryCall) -> Table | None:
    """The table a query targets, by ORM name or, for raw SQL, by database name."""
    return next((t for t in app.database.tables if query.model in (t.model, t.name)), None)


def columns_of(table: Table, fields: list[str]) -> list[str]:
    """Database names of the fields that are columns of `table`, in order, without repeats."""
    names = {c.field: c.name for c in table.columns} | {c.name: c.name for c in table.columns}
    return list(dict.fromkeys(names[f] for f in fields if f in names))


def returns_many(query: QueryCall) -> bool:
    """Whether a query reads a list of rows rather than one row or one aggregate."""
    if query.sql is not None:
        return query.operation in ("select", "with") and not SQL_AGGREGATE_ONLY.match(query.sql)
    return query.operation in ("findMany", "select", "selectDistinct", "selectDistinctOn")


def is_limited(query: QueryCall) -> bool:
    if query.sql is not None:
        return bool(SQL_LIMIT.search(query.sql))
    return bool({"take", "limit"} & set(query.args))


def unique_match(table: Table, columns: list[str]) -> bool:
    """Whether filtering on `columns` can match at most one row (they cover a unique key)."""
    keys = [table.primary_key] + [i.columns for i in table.indexes if i.unique]
    return any(key and set(key) <= set(columns) for key in keys)


def traced(finding: Finding, traces: list[Trace]) -> list[Trace]:
    """This finding's endpoint traces that got a successful answer, smallest data size first."""
    return sorted(
        (t for t in traces if t.endpoint == finding.endpoint and 0 < t.status < 400),
        key=lambda t: t.data_size,
    )


def failed_sizes(finding: Finding, traces: list[Trace]) -> list[int]:
    """Data sizes at which this finding's endpoint got no answer or crashed the app."""
    return sorted(
        t.data_size
        for t in traces
        if t.endpoint == finding.endpoint and (t.status == 0 or t.status >= 500 or t.app_restarts)
    )


def measured(finding: Finding, evidence: dict, confirmed: bool) -> Finding:
    return finding.model_copy(
        update={
            "source": "code+trace",
            "evidence": finding.evidence | {"trace": evidence},
            "confidence": "confirmed" if confirmed else finding.confidence,
        }
    )


def mentions(sql: str, table: str) -> bool:
    """Whether SQL refers to a table, quoted ("Order") or bare (orders)."""
    return re.search(rf'"{re.escape(table)}"|\b{re.escape(table)}\b', sql) is not None


def external_evidence(calls: list[ExternalCall]) -> dict:
    return {
        "calls": [
            c.model_dump(include={"library", "target", "paid", "timeout", "retry", "fallback"}) for c in calls
        ]
    }
