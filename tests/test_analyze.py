from pathlib import Path

import pytest

from scalesight.analyze import analyze
from scalesight.analyze.missing_index import MissingIndex
from scalesight.analyze.n_plus_one import NPlusOne
from scalesight.analyze.unbounded_query import UnboundedQuery
from scalesight.discover import discover
from scalesight.discover.data_access import SQL_START, sql_shape
from scalesight.models import (
    AppMap,
    CodeRef,
    Column,
    Endpoint,
    Index,
    Plan,
    PlanNode,
    QueryCall,
    Schema,
    Stack,
    Table,
    Trace,
    TracedQuery,
)

FIXTURES = Path(__file__).parent / "fixtures"
REF = CodeRef(file="api.ts", start_line=1, end_line=1)


def found(app_name):
    return {(f.problem, f.endpoint, f.confidence) for f in analyze(discover(FIXTURES / app_name))}


def app_with(query: QueryCall, *other: QueryCall, indexes=(), primary_key=("id",)) -> AppMap:
    """One endpoint over an `items` table with columns id, owner_id, created_at."""
    table = Table(
        name="items",
        model="Item",
        columns=[
            Column(field=field, name=name, type="Int", nullable=False)
            for field, name in (("id", "id"), ("ownerId", "owner_id"), ("createdAt", "created_at"))
        ],
        primary_key=list(primary_key),
        indexes=[Index(columns=c, unique=u) for c, u in indexes],
        foreign_keys=[],
    )
    return AppMap(
        stack=Stack(frameworks=["Next.js"], data_access=["Prisma"], unsupported=[], supported=True),
        endpoints=[Endpoint(method="GET", path="/items", handler=REF, queries=[query, *other])],
        database=Schema(tables=[table]),
    )


def prisma(operation="findMany", args=(), filters=(), sorts=(), loop=None) -> QueryCall:
    return QueryCall(
        library="prisma",
        model="Item",
        operation=operation,
        args=list(args),
        filters=list(filters),
        sorts=list(sorts),
        code_ref=REF,
        loop=loop,
    )


def sql(statement: str) -> QueryCall:
    table, filters, sorts = sql_shape(statement)
    return QueryCall(
        library="pg",
        model=table,
        operation=SQL_START.match(statement)[1].lower(),
        args=[],
        filters=filters,
        sorts=sorts,
        sql=statement,
        code_ref=REF,
    )


# The planted problems in the test apps are found.


def test_planted_problems_in_shop():
    assert {
        ("n_plus_one", "GET /api/orders", "likely"),
        ("missing_index", "GET /api/users/{id}/orders", "likely"),
        ("unbounded_query", "GET /api/products", "likely"),
    } <= found("shop_nextjs_prisma")


def test_planted_problems_in_drizzle_and_pg_apps():
    assert ("missing_index", "GET /api/v1/users/{id}/posts", "likely") in found("express_drizzle")
    assert ("unbounded_query", "GET /todos", "likely") in found("express_pg_js")


def test_clean_endpoints_have_no_findings():
    shop = {endpoint for _, endpoint, _ in found("shop_nextjs_prisma")}
    assert not shop & {"GET /api/products/{id}", "POST /api/products", "DELETE /api/products/{id}"}
    todos = {endpoint for _, endpoint, _ in found("express_pg_js")}
    assert not todos & {"GET /todos/{id}", "DELETE /todos/{id}", "GET /health"}


# N+1


def test_n_plus_one_after_a_list_query_is_likely():
    loop = CodeRef(file="api.ts", start_line=5, end_line=9)
    app = app_with(prisma(args=["take"]), prisma("findUnique", filters=["id"], loop=loop))
    (finding,) = NPlusOne().analyze(app)
    assert (finding.confidence, finding.code_refs[0], finding.evidence["list_query_in_handler"]) == (
        "likely",
        loop,
        True,
    )


def test_n_plus_one_without_a_list_query_is_possible():
    loop = CodeRef(file="api.ts", start_line=5, end_line=9)
    (finding,) = NPlusOne().analyze(app_with(prisma("create", loop=loop)))
    assert finding.confidence == "possible"


def test_no_n_plus_one_outside_loops():
    assert NPlusOne().analyze(app_with(prisma(args=["take"]), prisma("findUnique", filters=["id"]))) == []


# Missing index


def test_filter_on_unindexed_column():
    (finding,) = MissingIndex().analyze(app_with(prisma("findMany", filters=["ownerId"])))
    assert (finding.evidence["columns"], finding.evidence["used_for"], finding.confidence) == (
        ["owner_id"],
        "filter",
        "likely",
    )


@pytest.mark.parametrize(
    "indexes",
    [
        [(["owner_id"], False)],
        [(["owner_id", "created_at"], False)],
        [(["owner_id", "created_at"], True)],
    ],
)
def test_filter_covered_by_an_index_starting_with_it(indexes):
    assert MissingIndex().analyze(app_with(prisma(filters=["ownerId"]), indexes=indexes)) == []


def test_index_not_starting_with_the_filtered_column_does_not_help():
    app = app_with(prisma(filters=["ownerId"]), indexes=[(["created_at", "owner_id"], False)])
    assert len(MissingIndex().analyze(app)) == 1


def test_primary_key_filter_is_covered():
    assert MissingIndex().analyze(app_with(prisma("findUnique", filters=["id"]))) == []


def test_sort_without_index_is_possible_and_indexed_sort_is_not():
    (finding,) = MissingIndex().analyze(app_with(prisma(args=["take"], sorts=["createdAt"])))
    assert (finding.evidence["used_for"], finding.confidence) == ("sort", "possible")
    app = app_with(prisma(args=["take"], sorts=["createdAt"]), indexes=[(["created_at"], False)])
    assert MissingIndex().analyze(app) == []


def test_raw_sql_filter_uses_database_column_names():
    (finding,) = MissingIndex().analyze(app_with(sql("SELECT * FROM items WHERE owner_id = $1 LIMIT 5")))
    assert finding.evidence["columns"] == ["owner_id"]


def test_fields_that_are_not_columns_are_ignored():
    assert MissingIndex().analyze(app_with(prisma(filters=["owner"]))) == []


# Unbounded query


def test_list_without_limit_or_filter_is_likely():
    (finding,) = UnboundedQuery().analyze(app_with(prisma()))
    assert finding.confidence == "likely"


def test_filtered_list_without_limit_is_possible():
    (finding,) = UnboundedQuery().analyze(app_with(prisma(filters=["ownerId"])))
    assert (finding.confidence, finding.evidence["filters"]) == ("possible", ["owner_id"])


@pytest.mark.parametrize(
    "query",
    [
        prisma(args=["take"]),
        prisma("findFirst"),
        prisma("findUnique", filters=["id"]),
        prisma("count"),
        prisma(filters=["id"]),
        sql("SELECT * FROM items ORDER BY created_at LIMIT 20"),
        sql("SELECT count(*) FROM items"),
        sql("SELECT * FROM items WHERE id = $1"),
        sql("DELETE FROM items WHERE owner_id = $1"),
    ],
)
def test_bounded_reads_and_writes_are_not_flagged(query):
    assert UnboundedQuery().analyze(app_with(query)) == []


def test_unique_index_match_is_bounded():
    app = app_with(prisma(filters=["ownerId", "createdAt"]), indexes=[(["owner_id", "created_at"], True)])
    assert UnboundedQuery().analyze(app) == []


def test_raw_sql_list_without_limit():
    (finding,) = UnboundedQuery().analyze(app_with(sql("SELECT id FROM items ORDER BY created_at")))
    assert finding.evidence["table"] == "items"


def test_grouped_aggregate_is_a_list():
    assert (
        len(UnboundedQuery().analyze(app_with(sql("SELECT owner_id, count(*) FROM items GROUP BY owner_id"))))
        == 1
    )


# Trace evidence


def trace(endpoint="GET /items", size=1_000, payload=1_000, queries=(), plans=(), status=200, restarts=0):
    return Trace(
        endpoint=endpoint,
        data_size=size,
        url="/items",
        status=status,
        latency_ms=5.0,
        payload_bytes=payload,
        connections_opened=0,
        queries=list(queries),
        plans=list(plans),
        app_restarts=restarts,
    )


def scan(node_type="Seq Scan", relation="items", filter_='("owner_id" = 1)', index=None):
    node = PlanNode(
        node_type=node_type,
        relation=relation,
        index=index,
        filter=filter_,
        actual_rows=10,
        loops=1,
        rows_removed_by_filter=99_990,
    )
    return Plan(query="SELECT ...", duration_ms=40.0, shared_hit_blocks=0, shared_read_blocks=0, nodes=[node])


def code_finding(analyzer, app):
    (finding,) = analyzer.analyze(app)
    return finding


def test_repeated_statement_confirms_n_plus_one():
    loop = CodeRef(file="api.ts", start_line=5, end_line=9)
    finding = code_finding(NPlusOne(), app_with(prisma(args=["take"]), prisma("findUnique", loop=loop)))
    queries = [TracedQuery(sql='SELECT * FROM "items" WHERE "id" = $1', calls=50, total_ms=9.0, rows=50)]
    measured = NPlusOne().with_trace(finding, [trace(queries=queries)])
    assert (measured.confidence, measured.source, measured.evidence["trace"]) == (
        "confirmed",
        "code+trace",
        {"calls_per_request": {1_000: 50}},
    )


def test_single_call_leaves_n_plus_one_unconfirmed():
    loop = CodeRef(file="api.ts", start_line=5, end_line=9)
    finding = code_finding(NPlusOne(), app_with(prisma(args=["take"]), prisma("findUnique", loop=loop)))
    queries = [TracedQuery(sql='SELECT * FROM "items" WHERE "id" = $1', calls=1, total_ms=1.0, rows=1)]
    assert NPlusOne().with_trace(finding, [trace(queries=queries)]).confidence == "likely"


def test_seq_scan_on_a_large_table_confirms_missing_index():
    finding = code_finding(MissingIndex(), app_with(prisma(filters=["ownerId"])))
    traces = [trace(size=1_000, plans=[scan()]), trace(size=100_000, plans=[scan()])]
    measured = MissingIndex().with_trace(finding, traces)
    assert measured.confidence == "confirmed"
    assert measured.evidence["trace"]["scans"][100_000]["seq_scan"] is True


def test_seq_scan_only_on_a_small_table_is_not_proof():
    finding = code_finding(MissingIndex(), app_with(prisma(filters=["ownerId"])))
    assert MissingIndex().with_trace(finding, [trace(size=1_000, plans=[scan()])]).confidence == "likely"


def test_index_scan_on_a_large_table_does_not_confirm():
    finding = code_finding(MissingIndex(), app_with(prisma(filters=["ownerId"])))
    index_scan = scan("Index Scan", index="items_owner_idx")
    assert (
        MissingIndex().with_trace(finding, [trace(size=100_000, plans=[index_scan])]).confidence == "likely"
    )


def test_payload_growing_with_the_table_confirms_unbounded_query():
    finding = code_finding(UnboundedQuery(), app_with(prisma()))
    traces = [trace(size=1_000, payload=50_000), trace(size=100_000, payload=5_000_000)]
    measured = UnboundedQuery().with_trace(finding, traces)
    assert (measured.confidence, measured.evidence["trace"]["payload_bytes"]) == (
        "confirmed",
        {1_000: 50_000, 100_000: 5_000_000},
    )


def test_no_answer_at_the_largest_size_is_a_failure_not_an_empty_response():
    finding = code_finding(UnboundedQuery(), app_with(prisma()))
    traces = [
        trace(size=1_000, payload=50_000),
        trace(size=100_000, payload=5_000_000),
        trace(size=1_000_000, payload=0, status=0, restarts=1),
    ]
    measured = UnboundedQuery().with_trace(finding, traces)
    assert measured.confidence == "confirmed"
    assert measured.evidence["trace"]["failed_at_sizes"] == [1_000_000]
    assert 1_000_000 not in measured.evidence["trace"]["payload_bytes"]


def test_flat_payload_and_failed_requests_do_not_confirm():
    finding = code_finding(UnboundedQuery(), app_with(prisma()))
    flat = [trace(size=1_000, payload=5_000), trace(size=100_000, payload=5_200)]
    assert UnboundedQuery().with_trace(finding, flat).confidence == "likely"
    failed = [trace(size=1_000, payload=100, status=500), trace(size=100_000, payload=90_000, status=500)]
    assert UnboundedQuery().with_trace(finding, failed) == finding


def test_sort_without_limit_is_left_to_the_unbounded_query_finding():
    assert MissingIndex().analyze(app_with(prisma(sorts=["createdAt"]))) == []


def test_growth_from_a_near_empty_response_does_not_confirm():
    finding = code_finding(UnboundedQuery(), app_with(prisma()))
    traces = [trace(size=1_000, payload=2), trace(size=100_000, payload=349)]
    assert UnboundedQuery().with_trace(finding, traces).confidence == "likely"
