"""Check the benchmark, build its paired variants, and freeze the labels.

    python scripts/01_prepare_benchmark.py
    python scripts/01_prepare_benchmark.py --freeze

For every manifest in benchmark/manifests: the app has a LICENSE or SOURCE.md, its stack is supported,
and every labelled endpoint exists. Files that look as if they hold a real secret are listed by name
(never by value) so they can be checked before anything is traced or sent to an LLM. A variant
(a manifest with base and patch) is built once in benchmark/variants as a copy of its base app with the
patch applied; the original app is never changed. --freeze records a hash of all labels in
benchmark/manifests/frozen.json, after which scoring stops if any label changes. Writes an inventory
to results/<timestamp>_benchmark/benchmark.json.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scalesight import benchmark  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--freeze", action="store_true", help="freeze the labels once they are final")
    args = parser.parse_args()
    manifests = benchmark.every()
    inventory = []
    for number, item in enumerate(manifests, 1):
        print(f"[{number}/{len(manifests)}] {item.app}", flush=True)
        if item.base:
            benchmark.build_variant(item)
        app_dir = benchmark.folder(item)
        if not app_dir.is_dir():
            inventory.append({"app": item.app, "problems": ["app folder missing"]})
            print("  app folder missing", flush=True)
            continue
        entry = {
            "app": item.app,
            "kind": item.source.kind if item.source else f"variant of {item.base}",
            "labels": len(item.problems),
            "problems": benchmark.blockers(item, app_dir),
            "secret_files": benchmark.secret_files(app_dir),
        }
        inventory.append(entry)
        for line in entry["problems"] + [f"check for a real secret: {f}" for f in entry["secret_files"]]:
            print(f"  {line}", flush=True)
    names = [m.app for m in manifests]
    mismatched = [p.stem for p in sorted(benchmark.MANIFESTS.glob("*.yaml")) if p.stem not in names]
    if mismatched:
        raise SystemExit(f"manifest file name and app name differ: {mismatched}")
    out = ROOT / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_benchmark"
    out.mkdir(parents=True)
    digest = benchmark.labels_digest(manifests)
    (out / "benchmark.json").write_text(
        json.dumps({"labels_sha256": digest, "apps": inventory}, indent=2), encoding="utf-8"
    )
    usable = [e for e in inventory if not e["problems"]]
    labels = sum(e["labels"] for e in usable)
    print(f"{len(usable)} of {len(inventory)} apps usable, {labels} labels -> {out}")
    if args.freeze:
        if benchmark.FROZEN.is_file():
            benchmark.check_frozen(manifests)
            print("labels were already frozen and are unchanged")
        elif len(usable) < len(inventory):
            raise SystemExit("not freezing: fix the apps listed above first")
        else:
            frozen = {"sha256": digest, "frozen_at": f"{datetime.now():%Y-%m-%d %H:%M}", "apps": names}
            benchmark.FROZEN.write_text(json.dumps(frozen, indent=2), encoding="utf-8")
            print(f"labels frozen in {benchmark.FROZEN}")


if __name__ == "__main__":
    main()
