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
breaking points over every app with a comparison. With --report (an explained report run), also
explanations.json: how many explanation sentences cite only code and evidence that was sent. With
--review (a 09_review_sheet.py folder whose verdicts.csv is filled in), also review.json: the verdicts.
Plots go in the same folder as PNG files.
"""

import argparse
import csv
import json
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scalesight import benchmark, config, metrics  # noqa: E402
from scalesight.models import Problem  # noqa: E402
from scalesight.verify.breakpoint import targets  # noqa: E402

PROBLEMS = Problem.__args__
CONFIDENT = ("confirmed", "likely")
INK, MUTED, GRID = "#191919", "#666666", "#e5e5e5"
SERIES = ("#257de0", "#f47230", "#00b894")
SHOWN = {"llm_only": "LLM-only review", "code_all": "Code analysis only", "trace_all": "Code + trace"}
plt.rcParams.update(
    {
        "font.size": 10,
        "text.color": INK,
        "axes.labelcolor": INK,
        "axes.edgecolor": MUTED,
        "xtick.color": MUTED,
        "ytick.color": MUTED,
        "axes.spines.top": False,
        "axes.spines.right": False,
    }
)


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


def plot_detection(results: dict, path: Path) -> None:
    """Precision and recall per reviewer, with their bootstrap 95% intervals."""
    shown = [name for name in SHOWN if name in results]
    fig, axes = plt.subplots(1, 2, figsize=(9, 0.6 * len(shown) + 1.4), sharey=True)
    for ax, measure in zip(axes, ("precision", "recall"), strict=True):
        for y, name in enumerate(shown):
            o = results[name]["overall"]
            low, high = o[f"{measure}_95ci"]
            ax.plot([low, high], [y, y], color=SERIES[0], linewidth=2, solid_capstyle="round")
            ax.plot(o[measure], y, "o", color=SERIES[0], markersize=8, markeredgecolor="white")
            ax.annotate(
                f"{o[measure]:.2f}",
                (o[measure], y),
                xytext=(0, 9),
                textcoords="offset points",
                ha="center",
                color=INK,
            )
        ax.set(xlim=(0, 1), title=measure.capitalize(), ylim=(len(shown) - 0.4, -0.6))
        ax.grid(axis="x", color=GRID)
        ax.set_axisbelow(True)
    axes[0].set_yticks(range(len(shown)), [SHOWN[n] for n in shown])
    fig.text(
        0.01, 0.01, "Dot: pooled over apps. Line: bootstrap 95% interval over apps.", color=MUTED, fontsize=8
    )
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    fig.savefig(path, dpi=150)
    plt.close(fig)


def plot_prediction(rows: dict, top: int, path: Path) -> None:
    """Predicted vs. measured breaking point per endpoint, on log axes, with the 2x band."""
    floor = config.START_RPS
    kinds = {
        "broke between the first and top step": ("o", SERIES[0]),
        f"broke at the first step ({floor} rps)": ("v", SERIES[1]),
        f"held to the top step ({top} rps)": ("^", SERIES[2]),
    }
    points = {kind: Counter() for kind in kinds}
    for r in (r for rs in rows.values() for r in rs):
        if r["measured_rps"] is None and not r["held_above"]:
            continue
        x = max(r["predicted_rps"], floor)
        kind = list(kinds)[2 if r["held_above"] else 0 if metrics.resolved(r) else 1]
        points[kind][(x, top if r["held_above"] else r["measured_rps"])] += 1
    fig, ax = plt.subplots(figsize=(6.4, 5.6))
    edge = (0.7, 7000)
    ax.fill_between(
        edge, [e / 2 for e in edge], [e * 2 for e in edge], color=GRID, linewidth=0, label="within 2×"
    )
    ax.plot(edge, edge, color=MUTED, linewidth=1, linestyle="--", label="measured = predicted")
    for kind, (marker, colour) in kinds.items():
        xy = points[kind]
        ax.scatter(
            [x for x, _ in xy],
            [y for _, y in xy],
            marker=marker,
            s=60,
            color=colour,
            edgecolor="white",
            linewidth=1.5,
            label=kind,
            zorder=3,
        )
        for (x, y), n in xy.items():
            if n > 1:
                ax.annotate(
                    f"×{n}", (x, y), xytext=(7, -3), textcoords="offset points", color=INK, fontsize=8
                )
    ax.set(
        xscale="log",
        yscale="log",
        xlim=edge,
        ylim=(0.7, 1500),
        xlabel="Predicted breaking point (requests per second)",
        ylabel="Measured breaking point (requests per second)",
    )
    ax.grid(color=GRID, linewidth=0.6)
    ax.set_axisbelow(True)
    ax.legend(loc="upper left", frameon=False, fontsize=8)
    fig.text(
        0.01,
        0.01,
        f"Predictions below {floor} rps are drawn at {floor}. Median of 3 load tests.",
        color=MUTED,
        fontsize=8,
    )
    fig.tight_layout(rect=(0, 0.03, 1, 1))
    fig.savefig(path, dpi=150)
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--code", type=Path, help="results folder of a code-only run")
    parser.add_argument("--trace", type=Path, help="results folder of a trace run")
    parser.add_argument("--baseline", type=Path, help="results folder of an LLM-only baseline run")
    parser.add_argument("--predict", type=Path, help="results folder of a prediction run with comparisons")
    parser.add_argument("--report", type=Path, help="results folder of a report run with explanations")
    parser.add_argument("--review", type=Path, help="results folder of a filled-in review sheet")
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
    plot_detection(results, out / "detection.png")

    if args.predict:
        rows = {
            path.parent.name: json.loads(path.read_text(encoding="utf-8"))["endpoints"]
            for path in sorted(args.predict.glob("*/comparison.json"))
        }
        prediction = {"source": str(args.predict)} | metrics.prediction_summary(rows)
        (out / "prediction.json").write_text(json.dumps(prediction, indent=1), encoding="utf-8")
        plot_prediction(rows, max(targets()), out / "prediction.png")
        print(
            "prediction: " + ", ".join(f"{k} {v}" for k, v in prediction.items() if not isinstance(v, dict))
        )

    if args.report:
        explained = [
            item
            for path in sorted(args.report.glob("*/explanations.json"))
            for item in json.loads(path.read_text(encoding="utf-8"))
        ]
        grounding = {"source": str(args.report)} | metrics.grounding(explained)
        (out / "explanations.json").write_text(json.dumps(grounding, indent=1), encoding="utf-8")
        print(f"explanations: {grounding}")

    if args.review:
        by_app = {}
        with (args.review / "verdicts.csv").open(encoding="utf-8") as file:
            for row in csv.DictReader(file):
                by_app.setdefault(row["app"], []).append(row)
        review = {"source": str(args.review)} | metrics.review_summary(by_app)
        (out / "review.json").write_text(json.dumps(review, indent=1), encoding="utf-8")
        print(f"review: {review}")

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
