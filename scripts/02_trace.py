"""Trace apps: discover, run in Docker, seed each data size, call every endpoint once, analyse.

    python scripts/02_trace.py tests/fixtures/shop_nextjs_prisma --sizes 1000,100000
    python scripts/02_trace.py --resume results/20261226-140000_trace
    python scripts/02_trace.py --code-only

With --code-only nothing runs in Docker: findings come from the code alone, in results/<timestamp>_code.

Writes results/<timestamp>_trace/<app>/{app_map,traces,findings}.json, one folder per app;
with --resume, apps that already have findings.json are skipped.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scalesight import benchmark, config  # noqa: E402
from scalesight.analyze import analyze  # noqa: E402
from scalesight.discover import discover  # noqa: E402
from scalesight.trace.docker_runner import Run, run_spec  # noqa: E402
from scalesight.trace.tracer import trace_app  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "apps", nargs="*", type=Path, help="app folders (default: every app with a benchmark manifest)"
    )
    parser.add_argument("--sizes", default=",".join(map(str, config.DATA_SIZES)), help="rows per table")
    parser.add_argument("--resume", type=Path, help="results folder of an earlier run to continue")
    parser.add_argument("--code-only", action="store_true", help="analyse the code without running the apps")
    args = parser.parse_args()
    apps = args.apps or [benchmark.folder(m) for m in benchmark.every()]
    sizes = tuple(int(s) for s in args.sizes.split(","))
    kind = "code" if args.code_only else "trace"
    out = args.resume or ROOT / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_{kind}"
    for number, app_dir in enumerate(apps, 1):
        folder = out / app_dir.name
        if (folder / "findings.json").is_file():
            print(f"[{number}/{len(apps)}] {app_dir.name}: done earlier, skipped", flush=True)
            continue
        print(f"[{number}/{len(apps)}] {app_dir.name}", flush=True)
        folder.mkdir(parents=True, exist_ok=True)
        app = discover(app_dir)
        write(folder / "app_map.json", app.model_dump())
        if not app.stack.supported:
            print(f"  unsupported: {', '.join(app.stack.unsupported)}", flush=True)
            write(folder / "findings.json", [])
            continue
        if args.code_only:
            findings = analyze(app)
            write(folder / "findings.json", [f.model_dump() for f in findings])
            print(f"  {len(findings)} findings from the code -> {folder}", flush=True)
            continue
        details = benchmark.load(app_dir)
        with Run(app_dir, run_spec(app_dir, app.stack, details and details.run), explain=True) as run:
            traces, skipped = trace_app(run, app, sizes, details.requests if details else {})
        write(
            folder / "traces.json",
            {"sizes": sizes, "skipped": skipped, "traces": [t.model_dump() for t in traces]},
        )
        write(folder / "findings.json", [f.model_dump() for f in analyze(app, traces)])
        print(f"  {len(traces)} traces, {len(skipped)} endpoints skipped -> {folder}", flush=True)


def write(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")


if __name__ == "__main__":
    main()
