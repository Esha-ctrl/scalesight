"""Score reviewers against the frozen labels: precision and recall, overall and per problem.

    python scripts/07_stats_and_plots.py --code results/A_code --baseline results/B_baseline

A ScaleSight run (--code, or a trace run) is scored twice: on every finding, and on the confirmed
and likely ones only. A finding matches a label when both name the same problem and endpoint.
Refuses to run unless the labels are frozen and unchanged. Writes results/<timestamp>_stats/detection.json.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scalesight import benchmark, metrics  # noqa: E402
from scalesight.models import Problem  # noqa: E402

PROBLEMS = Problem.__args__
CONFIDENT = ("confirmed", "likely")


def found(folder: Path, file: str, keep=lambda finding: True) -> dict[str, set | None]:
    """App -> (problem, endpoint) pairs a reviewer reported; None when it has no result for the app."""
    reported = {}
    for app in benchmark.every():
        path = folder / app.app / file
        data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
        findings = data.get("findings") if isinstance(data, dict) else data
        reported[app.app] = (
            None if findings is None else {(f["problem"], f["endpoint"]) for f in findings if keep(f)}
        )
    return reported


def score(reported: dict[str, set | None], labels: dict[str, set]) -> dict:
    apps = {name: (keys, labels[name]) for name, keys in reported.items() if keys is not None}
    return {
        "apps_scored": sorted(apps),
        "apps_missing": sorted(name for name, keys in reported.items() if keys is None),
        "overall": metrics.summary(apps),
        "per_problem": {
            p: metrics.summary(apps, p)
            for p in PROBLEMS
            if metrics.counts(apps, p) != {"tp": 0, "fp": 0, "fn": 0}
        },
        "per_app": {name: metrics.counts({name: pair}) for name, pair in apps.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--code", type=Path, help="results folder of a code-only or trace run")
    parser.add_argument("--baseline", type=Path, help="results folder of an LLM-only baseline run")
    args = parser.parse_args()
    manifests = benchmark.every()
    benchmark.check_frozen(manifests)
    labels = {m.app: {(label.problem, label.endpoint) for label in m.problems} for m in manifests}
    reviewers = {}
    if args.code:
        reviewers["scalesight_all"] = found(args.code, "findings.json")
        reviewers["scalesight_confident"] = found(
            args.code, "findings.json", lambda f: f["confidence"] in CONFIDENT
        )
    if args.baseline:
        reviewers["llm_only"] = found(args.baseline, "review.json")
    results = {name: score(reported, labels) for name, reported in reviewers.items()}
    out = ROOT / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_stats"
    out.mkdir(parents=True)
    sources = {
        "code": str(args.code),
        "baseline": str(args.baseline),
        "labels_sha256": benchmark.labels_digest(manifests),
    }
    (out / "detection.json").write_text(
        json.dumps({"sources": sources, "reviewers": results}, indent=1), encoding="utf-8"
    )

    def show(value, ci):
        return "n/a" if value is None else f"{value:.2f} ({ci[0]:.2f}-{ci[1]:.2f})"

    print(f"{sum(map(len, labels.values()))} labels in {len(labels)} apps -> {out}")
    for name, result in results.items():
        o = result["overall"]
        missing = f", no result for {result['apps_missing']}" if result["apps_missing"] else ""
        p, r = show(o["precision"], o["precision_95ci"]), show(o["recall"], o["recall_95ci"])
        print(f"{name}: precision {p}, recall {r} [tp {o['tp']}, fp {o['fp']}, fn {o['fn']}]{missing}")


if __name__ == "__main__":
    main()
