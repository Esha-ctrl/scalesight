"""Command line: write a report for each app from earlier trace (and prediction) runs.

    python -m scalesight.cli review tests/fixtures/shop_nextjs_prisma --trace results/A_trace
    python -m scalesight.cli review APP [APP ...] --trace results/A_trace --predict results/B_predict \
        --explain

Writes results/<timestamp>_report/<app>/report.md and report.html, and with --explain also
explanations.json, plus run.json with the model, prompt version, calls, tokens and cost. With --explain
the cost is estimated before anything is spent; a run over config.LLM_BUDGET_USD stops unless --yes.
"""

import argparse
import json
from datetime import datetime
from pathlib import Path
from typing import NamedTuple

from tqdm import tqdm

from scalesight import config
from scalesight.analyze import analyze
from scalesight.discover import discover
from scalesight.explain.llm import (
    PROMPT_VERSION,
    ROOT,
    client_and_model,
    env_values,
    estimate,
    explain,
    request,
)
from scalesight.models import AppMap, Explanation, Finding, Prediction, Trace
from scalesight.report.render import render


class Reviewed(NamedTuple):
    app_dir: Path
    app: AppMap
    findings: list[Finding]
    sizes: list[int]
    skipped: list[str]
    predictions: list[Prediction]  # one per endpoint, at the load test's size or the largest traced size
    comparison: list[dict]


def load(app_dir: Path, trace_root: Path, predict_root: Path | None) -> Reviewed:
    data = json.loads((trace_root / app_dir.name / "traces.json").read_text(encoding="utf-8"))
    traces = [Trace(**t) for t in data["traces"]]
    app = discover(app_dir)
    sizes = sorted({t.data_size for t in traces})
    predictions, comparison, size = [], [], sizes[-1]
    if predict_root:
        folder = predict_root / app_dir.name
        if (folder / "comparison.json").is_file():
            compared = json.loads((folder / "comparison.json").read_text(encoding="utf-8"))
            comparison, size = compared["endpoints"], compared["settings"]["size"]
        made = json.loads((folder / "predictions.json").read_text(encoding="utf-8"))["predictions"]
        predictions = [p for p in map(Prediction.model_validate, made) if p.from_size == p.data_size == size]
    return Reviewed(
        app_dir, app, analyze(app, traces), sizes, data.get("skipped", []), predictions, comparison
    )


def capacity_evidence(finding: Finding, reviewed: Reviewed) -> dict:
    """The endpoint's predicted (and measured) breaking point, so the impact can give a number."""
    prediction = next((p for p in reviewed.predictions if p.endpoint == finding.endpoint), None)
    if prediction is None:
        return {}
    capacity = {
        "rows_per_table": prediction.data_size,
        "predicted_breaking_rps": round(prediction.breaking_rps, 1),
        "bottleneck": prediction.bottleneck,
    }
    measured = next((r["measured"] for r in reviewed.comparison if r["endpoint"] == finding.endpoint), None)
    return {"capacity": capacity | ({"measured_breaking_rps": measured} if measured else {})}


def explain_all(
    reviewed: list[Reviewed], spend_over_budget: bool
) -> tuple[list[dict[int, Explanation]], dict]:
    client, model = client_and_model()
    if model not in config.LLM_PRICES:
        raise SystemExit(f"No price for {model} in config.LLM_PRICES, so the cost cannot be estimated.")
    work = []
    for number, item in enumerate(reviewed):
        secrets = env_values(item.app_dir)
        for index, finding in enumerate(item.findings):
            work.append(
                (
                    number,
                    index,
                    finding,
                    request(finding, item.app_dir, capacity_evidence(finding, item), secrets),
                )
            )
    calls, tokens, cost = estimate(client, model, [sent for *_, sent in work])
    print(
        f"{len(work)} findings, {calls} not cached: {tokens:,} input tokens, about ${cost:.2f} with {model}"
    )
    if cost > config.LLM_BUDGET_USD and not spend_over_budget:
        raise SystemExit(
            f"That is over the ${config.LLM_BUDGET_USD:.2f} budget: rerun with --yes once it is agreed."
        )
    results: list[dict[int, Explanation]] = [{} for _ in reviewed]
    spent = {"api_calls": 0, "input_tokens": 0, "output_tokens": 0}
    for number, index, finding, sent in tqdm(work, desc="explaining", unit="finding"):
        explanation, usage = explain(finding, sent, client, model)
        results[number][index] = explanation
        spent["api_calls"] += bool(usage["input_tokens"])
        spent["input_tokens"] += usage["input_tokens"]
        spent["output_tokens"] += usage["output_tokens"]
    price_in, price_out = config.LLM_PRICES[model]
    spent["cost_usd"] = round(
        (spent["input_tokens"] * price_in + spent["output_tokens"] * price_out) / 1e6, 4
    )
    print(f"spent: {spent}")
    return results, {"model": model, "prompt_version": PROMPT_VERSION, "effort": config.LLM_EFFORT} | spent


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    review = commands.add_parser("review", help="write a report for each app")
    review.add_argument("apps", nargs="+", type=Path, help="app folders")
    review.add_argument("--trace", type=Path, required=True, help="results folder of a trace run")
    review.add_argument("--predict", type=Path, help="results folder of a prediction run")
    review.add_argument("--explain", action="store_true", help="add LLM explanations (costs money)")
    review.add_argument("--yes", action="store_true", help="go ahead even if the estimate is over the budget")
    args = parser.parse_args()
    reviewed = [load(app_dir, args.trace, args.predict) for app_dir in args.apps]
    explanations, run = explain_all(reviewed, args.yes) if args.explain else ([None] * len(reviewed), {})
    out = ROOT / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_report"
    for item, explained in zip(reviewed, explanations, strict=True):
        folder = out / item.app_dir.name
        render(
            folder,
            item.app_dir.name,
            item.app_dir.resolve(),
            item.app,
            item.findings,
            item.sizes,
            item.skipped,
            item.predictions,
            item.comparison,
            explained,
        )
        if explained is not None:
            dumped = [e.model_dump() for _, e in sorted(explained.items())]
            (folder / "explanations.json").write_text(json.dumps(dumped, indent=1), encoding="utf-8")
        print(f"{item.app_dir.name}: {len(item.findings)} findings -> {folder}")
    run |= {"trace": str(args.trace), "predict": str(args.predict) if args.predict else None}
    (out / "run.json").write_text(json.dumps(run, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
