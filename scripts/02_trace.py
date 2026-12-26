"""Trace apps: discover, run in Docker, seed each data size, call every endpoint once, analyse.

    python scripts/02_trace.py tests/fixtures/shop_nextjs_prisma --sizes 1000,100000
    python scripts/02_trace.py --resume results/20261226-140000_trace

Writes results/<timestamp>_trace/<app>/{app_map,traces,findings}.json, one folder per app;
with --resume, apps that already have findings.json are skipped.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scalesight import config  # noqa: E402
from scalesight.analyze import analyze  # noqa: E402
from scalesight.discover import discover  # noqa: E402
from scalesight.trace.docker_runner import Run, run_spec  # noqa: E402
from scalesight.trace.tracer import trace_app  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "apps", nargs="*", type=Path, help="app folders (default: every app in benchmark/apps)"
    )
    parser.add_argument("--sizes", default=",".join(map(str, config.DATA_SIZES)), help="rows per table")
    parser.add_argument("--resume", type=Path, help="results folder of an earlier run to continue")
    args = parser.parse_args()
    apps = args.apps or sorted(p for p in (ROOT / "benchmark" / "apps").iterdir() if p.is_dir())
    sizes = tuple(int(s) for s in args.sizes.split(","))
    out = args.resume or ROOT / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_trace"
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
        manifest = ROOT / "benchmark" / "manifests" / f"{app_dir.name}.yaml"
        details = yaml.safe_load(manifest.read_text(encoding="utf-8")) if manifest.is_file() else {}
        with Run(app_dir, run_spec(app_dir, app.stack, details.get("run")), explain=True) as run:
            traces, skipped = trace_app(run, app, sizes, details.get("requests", {}))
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
