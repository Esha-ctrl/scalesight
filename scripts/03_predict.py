"""Predict each endpoint's breaking point from a trace run; compare with a load-test run if given.

    python scripts/03_predict.py results/20261226-185022_trace
    python scripts/03_predict.py results/A_trace results/B_trace --load results/C_load results/D_load

With several trace or load-test folders, an app found in more than one is taken from the last.
DELETE endpoints are not compared: the load test skips them (scripts/05_load_test.py).

Writes results/<timestamp>_predict/<app>/predictions.json: for every traced size, the prediction from
that size's own trace, and (the growth-term ablation) from the smallest size with and without growth
terms. With --load, also comparison.json: predicted vs. measured at the load test's data size.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scalesight import config  # noqa: E402
from scalesight.models import Finding, Prediction, Trace  # noqa: E402
from scalesight.predict.capacity import predict  # noqa: E402
from scalesight.verify.breakpoint import targets  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("traces", type=Path, nargs="+", help="results folders of trace runs")
    parser.add_argument("--load", type=Path, nargs="+", default=[], help="results folders of load-test runs")
    args = parser.parse_args()
    out = ROOT / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_predict"
    apps = {p.name: p for run in args.traces for p in sorted(run.iterdir()) if (p / "traces.json").is_file()}
    loads = {p.name: p for run in args.load for p in sorted(run.iterdir()) if (p / "summary.json").is_file()}
    for app_folder in apps.values():
        traces = [Trace(**t) for t in json.loads((app_folder / "traces.json").read_text())["traces"]]
        findings = [Finding(**f) for f in json.loads((app_folder / "findings.json").read_text())]
        answered = [t for t in traces if t.service]  # no service time: failed, or an older trace run
        smallest = min(t.data_size for t in traces)
        predictions = [predict(t, findings, t.data_size) for t in answered]
        for trace in (t for t in answered if t.data_size == smallest):
            for size in sorted({t.data_size for t in traces} - {smallest}):
                predictions += [predict(trace, findings, size, growth) for growth in (True, False)]
        folder = out / app_folder.name
        folder.mkdir(parents=True)
        write(folder / "predictions.json", {"traces": str(app_folder), "predictions": predictions})
        print(f"{app_folder.name}: {len(predictions)} predictions -> {folder}")
        load = loads.get(app_folder.name)
        if load:
            settings = json.loads((load.parent / "settings.json").read_text())
            own = {p.endpoint: p for p in predictions if p.from_size == p.data_size == settings["size"]}
            measured = json.loads((load / "summary.json").read_text())["endpoints"]
            rows = [
                compare(own[e], m) for e, m in measured.items() if e in own and not e.startswith("DELETE ")
            ]
            write(folder / "comparison.json", {"load": str(load), "settings": settings, "endpoints": rows})
            for row in rows:
                print(
                    f"  {row['endpoint']:30} predicted {row['predicted_rps']:7.1f}"
                    f"  measured {row['measured']}"
                )


def compare(prediction: Prediction, measured: dict) -> dict:
    """One endpoint: predicted vs. measured breaking point, and whether they are within 2x.

    The load test cannot resolve below its first step, so predictions are compared from there up; an
    endpoint that never broke is only known to hold above the last step.
    """
    predicted = max(prediction.breaking_rps, config.START_RPS)
    top = targets()[-1]
    median = measured["median_rps"]
    if measured["never_broke"] == measured["repeats"]:
        within = True if predicted >= top else (False if predicted * 2 < top else None)
        label, ratio = f"held above {top}", None
    elif median is None:
        within, label, ratio = None, f"mixed: {measured}", None
    else:
        ratio = median / predicted
        within, label = 0.5 <= ratio <= 2, f"{median} (spread {measured['min_rps']}-{measured['max_rps']})"
    return {
        "endpoint": prediction.endpoint,
        "predicted_rps": prediction.breaking_rps,
        "bottleneck": prediction.bottleneck,
        "measured": label,
        "measured_rps": median,  # None: held above the top step (held_above) or mixed repeats
        "held_above": measured["never_broke"] == measured["repeats"],
        "measured_over_predicted": ratio,
        "within_2x": within,  # None: cannot tell (censored or mixed repeats)
    }


def write(path: Path, data) -> None:
    def encode(value):
        return value.model_dump() if hasattr(value, "model_dump") else str(value)

    path.write_text(json.dumps(data, indent=2, default=encode), encoding="utf-8")


if __name__ == "__main__":
    main()
