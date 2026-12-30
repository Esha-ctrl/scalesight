"""One request per endpoint and data size, recording the queries, plans and connections it caused."""

import http.client
import io
import json
import re
import statistics
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable
from typing import Any, NamedTuple

from tqdm import tqdm

from scalesight import config
from scalesight.models import AppMap, Endpoint, HeldLoad, LoadStep, Service, Trace, TracedQuery
from scalesight.predict.capacity import hold_rate
from scalesight.trace.docker_runner import STATS_DATABASE, Run
from scalesight.trace.explain_plans import parse_plans
from scalesight.trace.seed import LiveTable, seed
from scalesight.verify.loadtest import generator

PATH_PARAMETER = re.compile(r"\{(\w+)\*?\}")
STATEMENTS = f"""
SELECT coalesce(json_agg(json_build_object('sql', s.query, 'calls', s.calls, 'total_ms', s.total_exec_time,
                                           'rows', s.rows) ORDER BY s.total_exec_time DESC), '[]')
FROM pg_stat_statements s JOIN pg_roles r ON r.oid = s.userid WHERE r.rolname = '{config.DB_USER}'
"""
GENERATOR_START_S = 2  # the load generator's start-up (importing Locust) before its settle period begins


class Call(NamedTuple):
    endpoint: str  # "GET /api/orders"
    method: str
    path: str  # parameters filled in
    body: dict | list | None
    headers: dict[str, str] = {}


def calls(
    app: AppMap, tables: list[LiveTable], run: Run, requests: dict[str, dict]
) -> tuple[list[Call], list[str]]:
    """The request to send to each endpoint, and the endpoints skipped with the reason.

    `requests` gives the request for an endpoint, e.g. {"POST /api/orders": {"body": {...}}}, and may set
    its "path", "method" (for an endpoint that takes any method) and "headers"; endpoints that change
    data and have none are skipped.
    """
    chosen, skipped = [], []
    for endpoint in app.endpoints:
        name = f"{endpoint.method} {endpoint.path}"
        given = requests.get(name)
        if given is None and endpoint.method not in ("GET", "ANY"):
            skipped.append(f"{name}: changes data and the manifest gives no request for it")
            continue
        given = given or {}
        method = given.get("method") or ("GET" if endpoint.method == "ANY" else endpoint.method)
        path = given.get("path") or _fill_path(endpoint, tables, run)
        chosen.append(Call(name, method, path, given.get("body"), given.get("headers", {})))
    return chosen, skipped


def trace_app(
    run: Run, app: AppMap, sizes: tuple[int, ...], requests: dict[str, dict]
) -> tuple[list[Trace], list[str]]:
    """Seed each data size and call every endpoint once (after one untimed warm-up call)."""
    traces, skipped = [], []
    for size in sizes:
        chosen, skipped = calls(app, seed(run, size), run, requests)
        for call in tqdm(chosen, desc=f"tracing at {size:,} rows", unit="endpoint"):
            trace = trace_once(run, size, call)
            if 0 < trace.status < 400 and not trace.app_restarts:
                trace.service = measure_service(run, call)
                if trace.service and (rate := hold_rate(trace.service)):
                    trace.service.load = measure_load(run, call, rate)
            traces.append(trace)
    return traces, skipped


def trace_once(run: Run, size: int, call: Call) -> Trace:
    restarts = run.app_restarts()
    send(call, run.base_url)  # warm-up: first calls pay for compilation and connection setup
    if run.app_restarts() != restarts:
        run.wait_for_app()  # the warm-up crashed the app; measure the next call, not its restart
    run.psql("SELECT pg_stat_statements_reset()", database=STATS_DATABASE)
    marker, since = uuid.uuid4().hex, time.time() - 2
    run.psql(f"DO $$BEGIN RAISE LOG 'scalesight-start {marker}'; END$$")
    started = time.perf_counter()
    status, payload = send(call, run.base_url)
    latency_ms = (time.perf_counter() - started) * 1000
    run.psql(f"DO $$BEGIN RAISE LOG 'scalesight-end {marker}'; END$$")
    log = run.db_logs(since)
    log = log[log.index(f"scalesight-start {marker}") : log.index(f"scalesight-end {marker}")]
    return Trace(
        endpoint=call.endpoint,
        data_size=size,
        url=call.path,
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


def measure_service(run: Run, call: Call) -> Service | None:
    """CPU per request in each container, and the median latency, over a series of calls in a row."""
    latencies: list[float] = []
    before, started = run.cpu_ns(), time.monotonic()
    while len(latencies) < config.SERVICE_SAMPLES and time.monotonic() - started < config.SERVICE_SECONDS:
        sent = time.perf_counter()
        status, _ = send(call, run.base_url)
        if not 0 < status < 400:
            return None
        latencies.append((time.perf_counter() - sent) * 1000)
    after = run.cpu_ns()
    return Service(
        samples=len(latencies),
        median_latency_ms=statistics.median(latencies),
        cpu_ms={role: (after[role] - before[role]) / 1e6 / len(latencies) for role in after},
    )


def measure_load(run: Run, call: Call, rate: int) -> HeldLoad | None:
    """CPU per request in each container while the endpoint is held at `rate` requests per second,
    minus what each container uses with no requests at all. None if the app crashed or nothing answered."""
    before, started = run.cpu_ns(), time.monotonic()
    time.sleep(config.IDLE_SECONDS)
    after = run.cpu_ns()
    idle = {role: (after[role] - before[role]) / 1e6 / (time.monotonic() - started) for role in after}
    restarts = run.app_restarts()
    with generator(run, call, [rate], config.HOLD_SECONDS) as child:
        time.sleep(GENERATOR_START_S + config.STEP_SETTLE_S)
        before, started = run.cpu_ns(), time.monotonic()
        line = child.stdout.readline()
        after, seconds = run.cpu_ns(), time.monotonic() - started
    if not line or run.app_restarts() != restarts:
        run.wait_for_app()
        return None
    step = LoadStep.model_validate_json(line)
    answered = step.achieved_rps * seconds  # the rate is steady, so this counts the CPU window's requests
    if not answered:
        return None
    return HeldLoad(
        offered_rps=rate,
        achieved_rps=step.achieved_rps,
        p95_ms=step.p95_ms,
        error_rate=step.error_rate,
        cpu_ms={
            role: max(0.0, (after[role] - before[role]) / 1e6 - idle[role] * seconds) / answered
            for role in after
        },
        idle_cpu_ms_per_s=idle,
    )


def send(call: Call, base_url: str, read: Callable | None = None) -> tuple[int, Any]:
    """(status, response size in bytes). Error statuses are results too; 0 means no answer at all
    (connection dropped or timed out). The body is counted in chunks, never held whole, unless `read`
    (given the response) says otherwise."""
    read = read or _count
    data = json.dumps(call.body).encode() if call.body is not None else None
    headers = {"content-type": "application/json"} | call.headers
    request = urllib.request.Request(base_url + call.path, data=data, method=call.method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=config.REQUEST_TIMEOUT_S) as response:
            return response.status, read(response)
    except urllib.error.HTTPError as error:
        return error.code, read(error)
    except (urllib.error.URLError, ConnectionError, TimeoutError, http.client.HTTPException):
        return 0, read(io.BytesIO())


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
