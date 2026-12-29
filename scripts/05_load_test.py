"""Load-test apps: seed one data size, then run the stepped load test on every endpoint, repeated.

    python scripts/05_load_test.py tests/fixtures/shop_nextjs_prisma
    python scripts/05_load_test.py tests/fixtures/shop_nextjs_prisma --repeats 1 --step-seconds 10
    python scripts/05_load_test.py --resume results/20261226-200000_load

Writes results/<timestamp>_load/<app>/tests.jsonl (one finished test per line, saved as it goes) and
summary.json (median breaking point and spread per endpoint). --resume skips tests already saved.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scalesight import benchmark, config  # noqa: E402
from scalesight.discover import discover  # noqa: E402
from scalesight.models import LoadTest  # noqa: E402
from scalesight.trace.docker_runner import Run, run_spec  # noqa: E402
from scalesight.trace.seed import seed  # noqa: E402
from scalesight.trace.tracer import calls, send  # noqa: E402
from scalesight.verify.breakpoint import summary, targets  # noqa: E402
from scalesight.verify.loadtest import load_test  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "apps", nargs="*", type=Path, help="app folders (default: every app with a benchmark manifest)"
    )
    parser.add_argument("--size", type=int, default=config.LOAD_DATA_SIZE, help="rows per table")
    parser.add_argument("--repeats", type=int, default=config.LOAD_REPEATS)
    parser.add_argument("--step-seconds", type=int, default=config.STEP_SECONDS)
    parser.add_argument("--resume", type=Path, help="results folder of an earlier run to continue")
    args = parser.parse_args()
    apps = args.apps or [benchmark.folder(m) for m in benchmark.every()]
    out = args.resume or ROOT / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_load"
    out.mkdir(parents=True, exist_ok=True)
    settings = {
        "size": args.size,
        "repeats": args.repeats,
        "step_seconds": args.step_seconds,
        "settle_seconds": config.STEP_SETTLE_S,
        "targets": targets(),
        "p95_limit_ms": config.P95_LIMIT_MS,
        "error_rate_limit": config.ERROR_RATE_LIMIT,
        "limits": config.LIMITS,
    }
    (out / "settings.json").write_text(json.dumps(settings, indent=2), encoding="utf-8")
    worst_minutes = len(targets()) * (args.step_seconds + config.STEP_SETTLE_S) / 60
    print(f"each test runs at most {worst_minutes:.0f} min; most endpoints break much earlier", flush=True)
    for number, app_dir in enumerate(apps, 1):
        print(f"[{number}/{len(apps)}] {app_dir.name}", flush=True)
        app = discover(app_dir)
        if not app.stack.supported:
            print(f"  unsupported: {', '.join(app.stack.unsupported)}", flush=True)
            continue
        folder = out / app_dir.name
        folder.mkdir(exist_ok=True)
        saved = folder / "tests.jsonl"
        tests = (
            [LoadTest.model_validate_json(line) for line in saved.read_text().splitlines()]
            if saved.is_file()
            else []
        )
        done = {(t.endpoint, t.repeat) for t in tests}
        details = benchmark.load(app_dir)
        with Run(app_dir, run_spec(app_dir, app.stack, details and details.run)) as run:
            chosen, skipped = calls(app, seed(run, args.size), run, details.requests if details else {})
            for call in list(chosen):
                if call.method == "DELETE":
                    # After the first request the record is gone, so a load test would measure only
                    # "not found"; and the check below would delete what other endpoints read.
                    chosen.remove(call)
                    skipped.append(f"{call.endpoint}: deletes the record it is sent to")
                    continue
                status, _ = send(call, run.base_url)
                if not 0 < status < 400:
                    # Every answer would count as a failure, so the test would only measure the error.
                    chosen.remove(call)
                    skipped.append(f"{call.endpoint}: answers {status or 'nothing'} to a single request")
            todo = [(c, r) for c in chosen for r in range(1, args.repeats + 1) if (c.endpoint, r) not in done]
            print(f"  {len(todo)} tests to run ({len(done)} saved earlier, {len(skipped)} endpoints skipped)")
            for count, (call, repeat) in enumerate(todo, 1):
                print(f"  test {count}/{len(todo)}: {call.endpoint}, repeat {repeat}", flush=True)
                run.wait_for_app()
                test = load_test(run, call, args.size, repeat, args.step_seconds)
                tests.append(test)
                with saved.open("a", encoding="utf-8") as file:
                    file.write(test.model_dump_json() + "\n")
        by_endpoint = {c.endpoint: summary([t for t in tests if t.endpoint == c.endpoint]) for c in chosen}
        report = {"endpoints": by_endpoint, "skipped": skipped}
        (folder / "summary.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        for endpoint, result in by_endpoint.items():
            print(f"  {endpoint}: {result}", flush=True)


if __name__ == "__main__":
    main()
