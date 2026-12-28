"""Discovery of outside calls, clients and caches, and the seven analysers that use them."""

import json
from pathlib import Path

import pytest

from scalesight import config
from scalesight.analyze import analyze
from scalesight.analyze.connection_per_request import ConnectionPerRequest
from scalesight.analyze.no_backup import NoBackup
from scalesight.analyze.no_cache import NoCache
from scalesight.analyze.no_rate_limit import NoRateLimit
from scalesight.analyze.no_retry import NoRetry
from scalesight.analyze.over_fetching import OverFetching
from scalesight.discover import discover
from scalesight.discover.stack import backup_hints
from scalesight.models import AppMap, CodeRef, Endpoint, ExternalCall, Schema, Stack, Trace, TracedQuery

FIXTURES = Path(__file__).parent / "fixtures"
REF = CodeRef(file="api.ts", start_line=1, end_line=1)
DESIGN = {
    "over_fetching",
    "no_cache",
    "connection_per_request",
    "slow_external_call",
    "no_rate_limit",
    "no_retry",
}


def test_design_fixture_flags_exactly_the_planted_problems():
    found = {
        (f.problem, f.endpoint, f.confidence)
        for f in analyze(discover(FIXTURES / "design_problems"))
        if f.problem in DESIGN
    }
    assert found == {
        ("slow_external_call", "POST /api/chat", "likely"),
        ("no_rate_limit", "POST /api/chat", "likely"),
        ("slow_external_call", "GET /api/weather", "likely"),
        ("no_retry", "GET /api/weather", "possible"),
        ("connection_per_request", "GET /api/report", "likely"),
        ("over_fetching", "GET /api/report", "possible"),
        ("no_cache", "GET /api/report", "possible"),
    }


def test_design_fixture_facts():
    endpoints = {f"{e.method} {e.path}": e for e in discover(FIXTURES / "design_problems").endpoints}
    (chat,) = endpoints["POST /api/chat"].external_calls
    assert (chat.library, chat.paid, chat.timeout, chat.retry) == ("openai", True, False, True)
    (rates,) = endpoints["GET /api/rates"].external_calls
    assert (rates.target, rates.timeout, rates.fallback) == ("https://rates.example.com/latest", True, True)
    (status,) = endpoints["GET /api/status"].external_calls
    assert (status.timeout, status.retry) == (True, True)
    assert [c.library for c in endpoints["GET /api/report"].clients] == ["pg Client"]
    assert endpoints["GET /api/summary"].clients == []  # created once, kept in a module variable
    assert endpoints["GET /api/latest"].caching == ["Cache-Control header"]


def next_app(tmp_path: Path, route: str, dependencies=("ai",)) -> Endpoint:
    """A one-route Next.js + Prisma app; returns its endpoint."""
    deps = {"next": "15.0.0", "@prisma/client": "6.0.0"} | {d: "1.0.0" for d in dependencies}
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": deps}))
    (tmp_path / "prisma").mkdir()
    (tmp_path / "prisma" / "schema.prisma").write_text(
        'datasource db {\n  provider = "postgresql"\n  url = env("DATABASE_URL")\n}\n'
        "model Item {\n  id Int @id\n  name String\n}\n"
    )
    folder = tmp_path / "app" / "api" / "x"
    folder.mkdir(parents=True)
    (folder / "route.ts").write_text(route)
    (endpoint,) = discover(tmp_path).endpoints
    return endpoint


def test_ai_sdk_call_is_paid_and_retried_unless_retries_are_off(tmp_path):
    endpoint = next_app(
        tmp_path,
        'import { generateText } from "ai";\n'
        "export async function GET() {\n"
        '  await generateText({ model: "m", prompt: "a" });\n'
        "  const signal = AbortSignal.timeout(5000);\n"
        '  await generateText({ model: "m", prompt: "b", maxRetries: 0, abortSignal: signal });\n'
        "  return Response.json({});\n}\n",
    )
    first, second = endpoint.external_calls
    assert (first.paid, first.retry, first.timeout) == (True, True, False)
    assert (second.retry, second.timeout) == (False, True)


def test_a_model_handle_is_followed_to_its_paid_client(tmp_path):
    endpoint = next_app(
        tmp_path,
        'import { GoogleGenerativeAI } from "@google/generative-ai";\n'
        'const genAI = new GoogleGenerativeAI("k");\n'
        "export async function GET() {\n"
        '  const model = genAI.getGenerativeModel({ model: "m" });\n'
        '  const result = await model.generateContent("hi");\n'
        "  return Response.json(result);\n}\n",
        dependencies=("@google/generative-ai",),
    )
    (call,) = endpoint.external_calls  # getGenerativeModel makes no request
    assert (call.library, call.paid, call.code_ref.start_line) == ("@google/generative-ai", True, 5)


def test_fetch_to_a_paid_host_in_a_retry_loop(tmp_path):
    endpoint = next_app(
        tmp_path,
        "export async function GET() {\n"
        "  for (let attempt = 0; attempt < 3; attempt++) {\n"
        "    try {\n"
        '      return await fetch("https://api.openai.com/v1/responses", { method: "POST" });\n'
        "    } catch {}\n"
        "  }\n}\n",
    )
    (call,) = endpoint.external_calls
    assert (call.paid, call.retry, call.fallback, call.timeout) == (True, True, True, False)


def test_a_call_inside_a_function_given_to_a_constructor(tmp_path):
    endpoint = next_app(
        tmp_path,
        "export async function GET() {\n"
        "  const data = await new Promise((resolve) => {\n"
        '    fetch("https://example.com/a").then(resolve);\n'
        "  });\n"
        "  return Response.json(data);\n}\n",
    )
    (call,) = endpoint.external_calls
    assert (call.retry, call.fallback) == (False, False)


def test_an_app_function_named_fetch_is_not_an_outside_call(tmp_path):
    endpoint = next_app(
        tmp_path,
        "async function fetch(id: number) { return id; }\n"
        "export async function GET() {\n  return Response.json(await fetch(1));\n}\n",
    )
    assert endpoint.external_calls == []


def test_clients_kept_for_reuse_are_not_per_request(tmp_path):
    endpoint = next_app(
        tmp_path,
        'import { PrismaClient } from "@prisma/client";\n'
        "const g = globalThis as unknown as { prisma?: PrismaClient };\n"
        "export async function GET() {\n"
        "  g.prisma ??= new PrismaClient();\n"
        "  const fresh = new PrismaClient();\n"
        "  return Response.json(await fresh.item.findMany({ select: { id: true } }));\n}\n",
    )
    (client,) = endpoint.clients
    assert (client.library, client.code_ref.start_line) == ("PrismaClient", 5)


def test_route_revalidation_counts_as_caching(tmp_path):
    endpoint = next_app(
        tmp_path,
        'import { PrismaClient } from "@prisma/client";\n'
        "const prisma = new PrismaClient();\n"
        "export const revalidate = 60;\n"
        "export async function GET() {\n  return Response.json(await prisma.item.findMany());\n}\n",
    )
    assert endpoint.caching == ["revalidate"]
    app = AppMap(
        stack=Stack(frameworks=["Next.js"], data_access=["Prisma"], unsupported=[], supported=True),
        endpoints=[endpoint],
        database=Schema(tables=[]),
    )
    assert NoCache().analyze(app) == []


def external(**flags) -> ExternalCall:
    values = {
        "library": "fetch",
        "target": None,
        "paid": False,
        "timeout": False,
        "retry": False,
        "fallback": False,
    }
    return ExternalCall(**(values | flags), code_ref=REF)


def app(*calls: ExternalCall, dependencies=(), backups=()) -> AppMap:
    return AppMap(
        stack=Stack(frameworks=["Express"], data_access=["pg"], unsupported=[], supported=True),
        endpoints=[
            Endpoint(method="POST", path="/chat", handler=REF, queries=[], external_calls=list(calls))
        ],
        database=Schema(tables=[]),
        dependencies=list(dependencies),
        backup_hints=list(backups),
    )


def test_rate_limit_package_lowers_confidence_to_possible():
    paid = external(library="openai", paid=True)
    assert [f.confidence for f in NoRateLimit().analyze(app(paid))] == ["likely"]
    assert [f.confidence for f in NoRateLimit().analyze(app(paid, dependencies=["express-rate-limit"]))] == [
        "possible"
    ]
    assert NoRateLimit().analyze(app(external())) == []


def test_retry_fallback_and_axios_retry_each_clear_no_retry():
    assert len(NoRetry().analyze(app(external()))) == 1
    assert NoRetry().analyze(app(external(retry=True), external(fallback=True))) == []
    assert NoRetry().analyze(app(external(library="axios"), dependencies=["axios-retry"])) == []


def test_no_backup_is_one_whole_app_flag_unless_there_is_a_sign_of_backups():
    (finding,) = NoBackup().analyze(app())
    assert (finding.endpoint, finding.confidence, finding.verifiable_by_load) == (
        "(whole app)",
        "possible",
        False,
    )
    assert NoBackup().analyze(app(backups=["docker-compose.yml: pg_dump"])) == []


def test_backup_hints_from_compose_scripts_and_env_template(tmp_path):
    (tmp_path / "docker-compose.yml").write_text("services:\n  backup:\n    command: pg_dump app\n")
    (tmp_path / "package.json").write_text(json.dumps({"scripts": {"db:save": "pg_dumpall > all.sql"}}))
    (tmp_path / ".env.example").write_text("DATABASE_URL=postgres://u:p@ep-x.eu-central-1.aws.neon.tech/db\n")
    (tmp_path / ".env").write_text("DATABASE_URL=postgres://u:p@db.supabase.co/db\n")  # never read
    assert backup_hints(tmp_path) == [
        "docker-compose.yml: backup",
        "package.json script db:save: pg_dumpall",
        ".env.example: managed database (Neon)",
    ]


def trace(endpoint: str, size: int, connections=0, queries=(), payload=100) -> Trace:
    return Trace(
        endpoint=endpoint,
        data_size=size,
        url="/",
        status=200,
        latency_ms=10,
        payload_bytes=payload,
        connections_opened=connections,
        queries=[TracedQuery(sql=sql, calls=1, total_ms=ms, rows=rows) for sql, ms, rows in queries],
        plans=[],
        app_restarts=0,
    )


def test_trace_confirms_a_connection_per_request():
    (finding,) = ConnectionPerRequest().analyze(discover(FIXTURES / "design_problems"))
    reused = ConnectionPerRequest().with_trace(finding, [trace("GET /api/report", 1_000)])
    opened = ConnectionPerRequest().with_trace(finding, [trace("GET /api/report", 1_000, connections=1)])
    assert (reused.confidence, opened.confidence) == ("likely", "confirmed")
    assert opened.evidence["trace"] == {"connections_opened": {1_000: 1}}


@pytest.mark.parametrize(
    ("db_ms", "confidence"), [(config.EXPENSIVE_READ_MS, "confirmed"), (1.0, "possible")]
)
def test_trace_confirms_an_uncached_read_only_when_it_is_expensive(db_ms, confidence):
    (finding,) = NoCache().analyze(discover(FIXTURES / "design_problems"))
    traces = [trace("GET /api/report", 1_000, queries=[("SELECT * FROM orders", 0.5, 10)])]
    traces.append(trace("GET /api/report", 100_000, queries=[("SELECT * FROM orders", db_ms, 10)]))
    assert NoCache().with_trace(finding, traces).confidence == confidence


def test_over_fetching_trace_adds_bytes_per_row_but_never_confirms():
    (finding,) = OverFetching().analyze(discover(FIXTURES / "design_problems"))
    traces = [
        trace("GET /api/report", 1_000, queries=[("SELECT * FROM orders", 1.0, 1_000)], payload=150_000)
    ]
    updated = OverFetching().with_trace(finding, traces)
    assert updated.confidence == "possible"
    assert updated.evidence["trace"]["sizes"][1_000]["bytes_per_row"] == 150
