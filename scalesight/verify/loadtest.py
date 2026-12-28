"""Stepped Locust load test against one endpoint of a local run, with a localhost-only guard.

Locust runs in a child process (`python -m scalesight.verify.loadtest <spec>`): it patches the standard
library on import (gevent), which must not happen in the process that drives Docker. The child prints
one JSON line per step; the parent decides when the endpoint has broken and stops it.
"""

from __future__ import annotations

import json
import subprocess
import sys
import urllib.parse
from pathlib import Path
from typing import TYPE_CHECKING

from scalesight import config
from scalesight.models import LoadStep, LoadTest
from scalesight.verify.breakpoint import targets, verdict

if TYPE_CHECKING:  # only for hints: the child process must import Locust before anything that loads ssl
    from scalesight.trace.docker_runner import Run
    from scalesight.trace.tracer import Call

LOCAL_HOSTS = {"127.0.0.1", "localhost"}
PROJECT_ROOT = Path(__file__).resolve().parents[2]
SPAWN_RATE = 100  # users started per second; Locust warns above this. 473 users take 4.7 s < STEP_SETTLE_S


def check_target(url: str, allowed_ports: set[int]) -> None:
    """Refuse any target but 127.0.0.1/localhost on a port published by the current run."""
    parts = urllib.parse.urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        port = None
    # A user part ("a@b@127.0.0.1") is refused: HTTP clients disagree on which host such a URL names.
    if (
        parts.scheme != "http"
        or "@" in parts.netloc
        or parts.hostname not in LOCAL_HOSTS
        or port not in allowed_ports
    ):
        raise ValueError(f"refusing load-test target {url!r}: only 127.0.0.1/localhost on this run's port")


def generator(run: Run, call: Call, rates: list[int], step_seconds: int) -> subprocess.Popen:
    """Start the load generator: it offers each rate in turn and prints one LoadStep JSON line per rate."""
    spec = {
        "url": run.base_url + call.path,
        "allowed_ports": [run.port],
        "method": call.method,
        "body": call.body,
        "headers": call.headers,
        "targets": rates,
        "step_seconds": step_seconds,
        "settle_seconds": config.STEP_SETTLE_S,
    }
    # -W ignore: Locust's dependencies print deprecation warnings that would bury the step lines.
    command = [sys.executable, "-W", "ignore", "-m", "scalesight.verify.loadtest", json.dumps(spec)]
    return subprocess.Popen(command, stdout=subprocess.PIPE, text=True, cwd=PROJECT_ROOT)


def load_test(
    run: Run, call: Call, data_size: int, repeat: int, step_seconds: int = config.STEP_SECONDS
) -> LoadTest:
    """Offer rising request rates to one endpoint until it breaks, the generator saturates or MAX_RPS."""
    restarts = run.app_restarts()
    steps, stopped, breaking = [], "max_rps", None
    with generator(run, call, targets(), step_seconds) as child:
        try:
            for line in child.stdout:
                step = LoadStep.model_validate_json(line)
                steps.append(step)
                result = "app_crashed" if run.app_restarts() != restarts else verdict(step)
                print(
                    f"    {call.endpoint} #{repeat}: {step.target_rps} rps offered, "
                    f"{step.achieved_rps:.1f} sent, p95 {step.p95_ms:.0f} ms, "
                    f"errors {step.error_rate:.1%} -> {result}",
                    flush=True,
                )
                if result != "ok":
                    stopped = result
                    breaking = step.target_rps if result in ("broke", "app_crashed") else None
                    break
        finally:
            child.terminate()
    if not steps:
        raise RuntimeError(f"load generator failed for {call.path} (exit {child.returncode})")
    return LoadTest(
        endpoint=call.endpoint,
        url=call.path,
        data_size=data_size,
        repeat=repeat,
        steps=steps,
        stopped=stopped,
        breaking_rps=breaking,
    )


def _generate(spec: dict) -> None:
    """Child process: run every step against the target and print each step's numbers."""
    check_target(spec["url"], set(spec["allowed_ports"]))
    # Imported here only: Locust monkey-patches the standard library when it is imported.
    import gevent
    from locust import constant_throughput, task
    from locust.contrib.fasthttp import FastHttpUser
    from locust.env import Environment
    from locust.log import setup_logging

    setup_logging("WARNING")
    parts = urllib.parse.urlsplit(spec["url"])
    path = urllib.parse.urlunsplit(("", "", parts.path or "/", parts.query, ""))

    class Caller(FastHttpUser):
        host = f"{parts.scheme}://{parts.netloc}"
        wait_time = constant_throughput(1)  # one request per user per second: users = offered rps

        @task
        def call(self) -> None:
            self.client.request(
                spec["method"], path, json=spec["body"], headers=spec["headers"], name="endpoint"
            )

    environment = Environment(user_classes=[Caller])
    runner = environment.create_local_runner()
    for rate in spec["targets"]:
        runner.start(rate, spawn_rate=min(rate, SPAWN_RATE))
        gevent.sleep(spec["settle_seconds"])
        environment.stats.reset_all()
        gevent.sleep(spec["step_seconds"])
        total = environment.stats.total
        step = LoadStep(
            target_rps=rate,
            achieved_rps=total.num_requests / spec["step_seconds"],
            requests=total.num_requests,
            failures=total.num_failures,
            p95_ms=total.get_response_time_percentile(0.95) or 0.0,
            median_ms=total.median_response_time or 0.0,
        )
        print(step.model_dump_json(), flush=True)
    runner.quit()


if __name__ == "__main__":
    _generate(json.loads(sys.argv[1]))
