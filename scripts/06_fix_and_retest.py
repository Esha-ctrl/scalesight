"""Apply each suggested fix to a copy of its app, check the copy still works, and load-test it again.

    python scripts/06_fix_and_retest.py --report results/A_report --load results/B_load results/C_load
    python scripts/06_fix_and_retest.py --resume results/D_fixes

Only fixes a load test can check are retested: the finding is verifiable by load and its endpoint broke
below the top step in the original load test (--load; for an app in several folders the last one wins).
Each fix goes to benchmark/variants/<app>__fix_<n>, n being the finding's place in explanations.json.
The functional check sends every endpoint one request at config.FIX_CHECK_ROWS rows, to the original and
to the copy, and compares the answers (scalesight/verify/functional.py). A fix that passes is load-tested
with the original test's settings. Writes results/<timestamp>_fixes/<variant>/result.json as each fix
finishes, and summary.json (metrics.fix_summary). --resume skips finished fixes and saved repeats.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scalesight import benchmark, config, metrics  # noqa: E402
from scalesight.discover import discover  # noqa: E402
from scalesight.models import AppMap, Explanation, LoadTest  # noqa: E402
from scalesight.trace.docker_runner import Run, run_spec  # noqa: E402
from scalesight.trace.seed import seed  # noqa: E402
from scalesight.trace.tracer import calls, send  # noqa: E402
from scalesight.verify.breakpoint import summary, targets  # noqa: E402
from scalesight.verify.functional import differences, shape  # noqa: E402
from scalesight.verify.loadtest import load_test  # noqa: E402

VARIANTS = benchmark.BENCHMARK / "variants"


def saved_tests(path: Path) -> list[LoadTest]:
    return (
        [LoadTest.model_validate_json(line) for line in path.read_text().splitlines()]
        if path.is_file()
        else []
    )


def eligible(report: Path, loads: dict[str, Path]) -> list[tuple[str, int, Explanation, list[int | None]]]:
    """(app, n, explanation, original breaking points) for each fix the load test can check."""
    top = max(targets())
    found = []
    for path in sorted(report.glob("*/explanations.json")):
        app = path.parent.name
        if app not in loads:
            continue
        tests = saved_tests(loads[app] / "tests.jsonl")
        for n, item in enumerate(json.loads(path.read_text(encoding="utf-8"))):
            explanation = Explanation.model_validate(item)
            before = [t for t in tests if t.endpoint == explanation.finding.endpoint]
            measured = summary(before)["median_rps"] if before else None
            if (
                explanation.output
                and explanation.output.fix_diff.strip()
                and explanation.finding.verifiable_by_load
                and measured is not None
                and measured < top
            ):
                found.append((app, n, explanation, [t.breaking_rps for t in before]))
    return found


def answers(app: AppMap, run: Run, requests: dict) -> dict[str, list]:
    """Endpoint -> [status, structure of the answer] for one request each, at FIX_CHECK_ROWS rows."""
    chosen, _ = calls(app, seed(run, config.FIX_CHECK_ROWS), run, requests)
    run.wait_for_app()
    found = {}
    for call in chosen:
        if call.method != "DELETE":  # it would remove what the endpoints after it read
            status, body = send(call, run.base_url, read=lambda response: response.read())
            found[call.endpoint] = [status, shape(body)]
    return found


def retest(app: AppMap, run: Run, requests: dict, endpoint: str, settings: dict, saved: Path) -> list:
    """The fixed endpoint's breaking point in each repeat, at the original test's size and steps."""
    call = next(
        c for c in calls(app, seed(run, settings["size"]), run, requests)[0] if c.endpoint == endpoint
    )
    tests = saved_tests(saved)
    for repeat in range(len(tests) + 1, settings["repeats"] + 1):
        print(f"    load test {endpoint}, repeat {repeat}/{settings['repeats']}", flush=True)
        run.wait_for_app()
        test = load_test(run, call, settings["size"], repeat, settings["step_seconds"])
        tests.append(test)
        with saved.open("a", encoding="utf-8") as file:
            file.write(test.model_dump_json() + "\n")
    return [t.breaking_rps for t in tests]


def fix_and_retest(app_dir: Path, n: int, explanation: Explanation, before: list, folder: Path) -> dict:
    details = benchmark.load(app_dir)
    requests = details.requests if details else {}
    finding = explanation.finding
    result = {
        "app": app_dir.name,
        "finding": n,
        "problem": finding.problem,
        "endpoint": finding.endpoint,
        "applied": True,
        "started": None,
        "functional_passed": None,
        "functional_problems": [],
        "before": before,
        "after": None,
    }
    patch = folder / "fix.diff"
    patch.write_text(explanation.output.fix_diff, encoding="utf-8", newline="")  # git wants it as sent
    target = VARIANTS / folder.name
    if not target.exists():
        error = benchmark.patched_copy(app_dir, target, patch)
        if error:
            print(f"    does not apply: {error}", flush=True)
            return result | {"applied": False, "apply_error": error}
    original = json.loads((folder.parent / app_dir.name / "original.json").read_text(encoding="utf-8"))
    app = discover(target)
    try:
        with Run(target, run_spec(target, app.stack, details and details.run)) as run:
            result["started"] = True
            try:
                problems = differences(answers(app, run, requests), original)
            except (RuntimeError, TimeoutError) as error:  # e.g. the app exits on the first request
                problems = [f"app failed: {str(error)[-1000:]}"]
            result.update(functional_passed=not problems, functional_problems=problems)
            print(f"    functional check: {'passed' if not problems else problems}", flush=True)
            if not problems:
                load = json.loads((folder.parent / "settings.json").read_text(encoding="utf-8"))["load"]
                saved = folder / "tests.jsonl"
                result["after"] = retest(app, run, requests, finding.endpoint, load[app_dir.name], saved)
    except (RuntimeError, TimeoutError) as error:
        if result["started"]:
            raise  # the run broke during the load test, which records a crash itself
        print(f"    does not start: {str(error)[:300]}", flush=True)
        result.update(started=False, start_error=str(error)[-3000:])
    return result


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--report", type=Path, help="results folder of a review run made with --explain")
    parser.add_argument("--load", type=Path, nargs="+", help="results folders of the original load tests")
    parser.add_argument("--resume", type=Path, help="results folder of an earlier run to continue")
    args = parser.parse_args()
    out = args.resume or ROOT / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_fixes"
    if args.resume:
        saved = json.loads((out / "settings.json").read_text(encoding="utf-8"))
        report, loads = Path(saved["report"]), {app: Path(p) for app, p in saved["load_folders"].items()}
    elif args.report and args.load:
        report = args.report
        loads = {p.name: p for folder in args.load for p in sorted(folder.iterdir()) if p.is_dir()}
        out.mkdir(parents=True)
        settings = {
            "report": str(report),
            "load_folders": {app: str(p) for app, p in loads.items()},
            "load": {app: json.loads((p.parent / "settings.json").read_text()) for app, p in loads.items()},
            "functional_check_rows": config.FIX_CHECK_ROWS,
        }
        (out / "settings.json").write_text(json.dumps(settings, indent=1), encoding="utf-8")
    else:
        parser.error("give --report and --load, or --resume")
    fixes = eligible(report, loads)
    print(f"{len(fixes)} fixes to check -> {out}", flush=True)
    for count, (app, n, explanation, before) in enumerate(fixes, 1):
        folder = out / f"{app}__fix_{n}"
        if (folder / "result.json").is_file():
            continue
        app_dir = benchmark.BENCHMARK / "apps" / app
        original = out / app / "original.json"
        if not original.is_file():
            print(f"recording the original {app}'s answers", flush=True)
            details, app_map = benchmark.load(app_dir), discover(app_dir)
            with Run(app_dir, run_spec(app_dir, app_map.stack, details and details.run)) as run:
                found = answers(app_map, run, details.requests if details else {})
            original.parent.mkdir(exist_ok=True)
            original.write_text(json.dumps(found, indent=1), encoding="utf-8")
        finding = explanation.finding
        print(f"[{count}/{len(fixes)}] {folder.name}: {finding.problem} on {finding.endpoint}", flush=True)
        folder.mkdir(exist_ok=True)
        result = fix_and_retest(app_dir, n, explanation, before, folder)
        (folder / "result.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
        print(f"    before {before}, after {result['after']}", flush=True)
    results: dict[str, list[dict]] = {}
    for path in sorted(out.glob("*__fix_*/result.json")):
        result = json.loads(path.read_text(encoding="utf-8"))
        results.setdefault(result["app"], []).append(result)
    fix_metrics = metrics.fix_summary(results)
    (out / "summary.json").write_text(json.dumps(fix_metrics, indent=1), encoding="utf-8")
    print("summary: " + ", ".join(f"{k} {v}" for k, v in fix_metrics.items()), flush=True)


if __name__ == "__main__":
    main()
