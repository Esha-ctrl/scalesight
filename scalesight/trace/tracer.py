"""One request per endpoint and data size, recording the queries, plans and connections it caused."""

import http.client
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import NamedTuple

from tqdm import tqdm

from scalesight import config
from scalesight.models import AppMap, Endpoint, Trace, TracedQuery
from scalesight.trace.docker_runner import STATS_DATABASE, Run
from scalesight.trace.explain_plans import parse_plans
from scalesight.trace.seed import LiveTable, seed

PATH_PARAMETER = re.compile(r"\{(\w+)\*?\}")
STATEMENTS = f"""
SELECT coalesce(json_agg(json_build_object('sql', s.query, 'calls', s.calls, 'total_ms', s.total_exec_time,
                                           'rows', s.rows) ORDER BY s.total_exec_time DESC), '[]')
FROM pg_stat_statements s JOIN pg_roles r ON r.oid = s.userid WHERE r.rolname = '{config.DB_USER}'
"""


class Call(NamedTuple):
    endpoint: str  # "GET /api/orders"
    method: str
    path: str  # parameters filled in
    body: dict | None


def calls(
    app: AppMap, tables: list[LiveTable], run: Run, requests: dict[str, dict]
) -> tuple[list[Call], list[str]]:
    """The request to send to each endpoint, and the endpoints skipped with the reason.

    `requests` gives the request for an endpoint, e.g. {"POST /api/orders": {"body": {...}}}; endpoints
    that change data and have none are skipped.
    """
    chosen, skipped = [], []
    for endpoint in app.endpoints:
        name = f"{endpoint.method} {endpoint.path}"
        given = requests.get(name)
        if given is None and endpoint.method not in ("GET", "ANY"):
            skipped.append(f"{name}: changes data and the manifest gives no request for it")
            continue
        method = "GET" if endpoint.method == "ANY" else endpoint.method
        path = (given or {}).get("path") or _fill_path(endpoint, tables, run)
        chosen.append(Call(name, method, path, (given or {}).get("body")))
    return chosen, skipped


def trace_app(
    run: Run, app: AppMap, sizes: tuple[int, ...], requests: dict[str, dict]
) -> tuple[list[Trace], list[str]]:
    """Seed each data size and call every endpoint once (after one untimed warm-up call)."""
    traces, skipped = [], []
    for size in sizes:
        chosen, skipped = calls(app, seed(run, size), run, requests)
        for call in tqdm(chosen, desc=f"tracing at {size:,} rows", unit="endpoint"):
            traces.append(trace_once(run, size, call))
    return traces, skipped


def trace_once(run: Run, size: int, call: Call) -> Trace:
    endpoint, method, path, body = call
    url = run.base_url + path
    restarts = run.app_restarts()
    _send(method, url, body)  # warm-up: first calls pay for compilation and connection setup
    if run.app_restarts() != restarts:
        run.wait_for_app()  # the warm-up crashed the app; measure the next call, not its restart
    run.psql("SELECT pg_stat_statements_reset()", database=STATS_DATABASE)
    marker, since = uuid.uuid4().hex, time.time() - 2
    run.psql(f"DO $$BEGIN RAISE LOG 'scalesight-start {marker}'; END$$")
    started = time.perf_counter()
    status, payload = _send(method, url, body)
    latency_ms = (time.perf_counter() - started) * 1000
    run.psql(f"DO $$BEGIN RAISE LOG 'scalesight-end {marker}'; END$$")
    log = run.db_logs(since)
    log = log[log.index(f"scalesight-start {marker}") : log.index(f"scalesight-end {marker}")]
    return Trace(
        endpoint=endpoint,
        data_size=size,
        url=path,
        status=status,
        latency_ms=latency_ms,
        payload_bytes=payload,
        connections_opened=sum(
            1
            for line in log.splitlines()
            if line.startswith(f"{config.DB_USER}|") and "connection authorized" in line
        ),
        queries=[TracedQuery(**q) for q in json.loads(run.psql(STATEMENTS, database=STATS_DATABASE))],
        plans=parse_plans(log, config.DB_USER),
        app_restarts=run.app_restarts() - restarts,
    )


def _send(method: str, url: str, body: dict | None) -> tuple[int, int]:
    """(status, response size in bytes). Error statuses are results too; 0 means no answer at all
    (connection dropped or timed out). The body is counted in chunks, never held whole."""
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        url, data=data, method=method, headers={"content-type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=config.REQUEST_TIMEOUT_S) as response:
            return response.status, _count(response)
    except urllib.error.HTTPError as error:
        return error.code, _count(error)
    except (urllib.error.URLError, ConnectionError, TimeoutError, http.client.HTTPException):
        return 0, 0


def _count(response) -> int:
    size = 0
    while chunk := response.read(1 << 20):
        size += len(chunk)
    return size


def _fill_path(endpoint: Endpoint, tables: list[LiveTable], run: Run) -> str:
    """Path with each {parameter} set to a value that exists: ids are 1 (the first seeded row);
    other names take the first row's value from a column of the same name."""

    def fill(match: re.Match) -> str:
        name = match[1]
        if name.lower().endswith("id"):
            return "1"
        for table in tables:
            if any(c.name == name for c in table.columns):
                value = run.psql(f'SELECT "{name}" FROM "{table.name}" ORDER BY 1 LIMIT 1') or "1"
                return urllib.parse.quote(value, safe="")
        return "1"

    return PATH_PARAMETER.sub(fill, endpoint.path)
