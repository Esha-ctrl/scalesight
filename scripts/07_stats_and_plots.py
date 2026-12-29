"""Score reviewers against the frozen labels: precision and recall, overall and per problem.

    python scripts/07_stats_and_plots.py --code results/A_code --trace results/C_trace \
        --baseline results/B_baseline

Each ScaleSight run is scored twice: on every finding, and on the confirmed and likely ones only.
A finding matches a label when both name the same problem and endpoint. Only apps that every given
reviewer has a result for are scored, so the reviewers are compared on the same apps.
With --baseline, each ScaleSight reviewer is also compared with the LLM-only review app by app
(exact sign test on per-app precision and recall; apps where either value is undefined are dropped).
Refuses to run unless the labels are frozen and unchanged. Writes results/<timestamp>_stats/detection.json.
With --predict (a 03_predict.py run made with --load), also prediction.json: predicted vs. measured
breaking points over every app with a comparison.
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


def score(reported: dict[str, set], labels: dict[str, set], common: set[str]) -> dict:
    apps = {name: (reported[name], labels[name]) for name in sorted(common)}
    return {
        "apps_scored": sorted(apps),
        "overall": metrics.summary(apps),
        "per_problem": {
            p: metrics.summary(apps, p)
            for p in PROBLEMS
            if metrics.counts(apps, p) != {"tp": 0, "fp": 0, "fn": 0}
        },
        "per_app": {name: metrics.counts({name: pair}) for name, pair in apps.items()},
    }


def paired(first: dict, second: dict) -> dict:
    """Sign tests of two scored reviewers on per-app precision and recall."""
    tests = {}
    for name, measure in (("precision", metrics.precision), ("recall", metrics.recall)):
        values = [(measure(first["per_app"][a]), measure(second["per_app"][a])) for a in first["per_app"]]
        tests[name] = metrics.sign_test([v for v in values if None not in v])
    return tests


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--code", type=Path, help="results folder of a code-only run")
    parser.add_argument("--trace", type=Path, help="results folder of a trace run")
    parser.add_argument("--baseline", type=Path, help="results folder of an LLM-only baseline run")
    parser.add_argument("--predict", type=Path, help="results folder of a prediction run with comparisons")
    args = parser.parse_args()
    manifests = benchmark.every()
    benchmark.check_frozen(manifests)
    labels = {m.app: {(label.problem, label.endpoint) for label in m.problems} for m in manifests}
    reviewers = {}
    for kind, folder in (("code", args.code), ("trace", args.trace)):
        if folder:
            reviewers[f"{kind}_all"] = found(folder, "findings.json")
            reviewers[f"{kind}_confident"] = found(
                folder, "findings.json", lambda f: f["confidence"] in CONFIDENT
            )
    if args.baseline:
        reviewers["llm_only"] = found(args.baseline, "review.json")
    common = {app for app in labels if all(r[app] is not None for r in reviewers.values())}
    results = {name: score(reported, labels, common) for name, reported in reviewers.items()}
    vs_llm = {
        name: paired(results["llm_only"], result)
        for name, result in results.items()
        if "llm_only" in results and name != "llm_only"
    }
    out = ROOT / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_stats"
    out.mkdir(parents=True)
    sources = {
        "code": str(args.code),
        "trace": str(args.trace),
        "baseline": str(args.baseline),
        "labels_sha256": benchmark.labels_digest(manifests),
    }
    (out / "detection.json").write_text(
        json.dumps({"sources": sources, "reviewers": results, "llm_only_vs": vs_llm}, indent=1),
        encoding="utf-8",
    )

    if args.predict:
        rows = {
            path.parent.name: json.loads(path.read_text(encoding="utf-8"))["endpoints"]
            for path in sorted(args.predict.glob("*/comparison.json"))
        }
        prediction = {"source": str(args.predict)} | metrics.prediction_summary(rows)
        (out / "prediction.json").write_text(json.dumps(prediction, indent=1), encoding="utf-8")
        print(
            "prediction: " + ", ".join(f"{k} {v}" for k, v in prediction.items() if not isinstance(v, dict))
        )

    def show(value, ci):
        return "n/a" if value is None else f"{value:.2f} ({ci[0]:.2f}-{ci[1]:.2f})"

    left_out = sorted(set(labels) - common)
    print(f"{sum(len(labels[a]) for a in common)} labels in {len(common)} apps -> {out}")
    if left_out:
        print(f"left out, as some reviewer has no result for them: {left_out}")
    for name, result in results.items():
        o = result["overall"]
        p, r = show(o["precision"], o["precision_95ci"]), show(o["recall"], o["recall_95ci"])
        print(f"{name}: precision {p}, recall {r} [tp {o['tp']}, fp {o['fp']}, fn {o['fn']}]")
    for name, tests in vs_llm.items():
        print(f"llm_only vs {name}: " + "; ".join(f"{k} {v}" for k, v in tests.items()))


if __name__ == "__main__":
    main()
