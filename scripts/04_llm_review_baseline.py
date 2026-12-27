"""LLM-only baseline: ask the LLM to review each app's whole back-end code for the ten problems.

    python scripts/04_llm_review_baseline.py
    python scripts/04_llm_review_baseline.py tests/fixtures/shop_nextjs_prisma --yes

The cost is estimated before anything is spent and a run over config.LLM_BUDGET_USD stops unless --yes.
Answers are cached in data/llm_cache, so a rerun (or a run stopped part-way) repeats no paid call.
Writes results/<timestamp>_baseline/<app>/review.json and run.json with the model, prompt version,
calls, tokens and cost.
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from tqdm import tqdm

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scalesight import benchmark, config  # noqa: E402
from scalesight.discover import discover  # noqa: E402
from scalesight.explain import baseline  # noqa: E402
from scalesight.explain.llm import check_budget, client_and_model, env_values, spent  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("apps", nargs="*", type=Path, help="app folders (default: every app with a manifest)")
    parser.add_argument("--yes", action="store_true", help="go ahead even if the estimate is over the budget")
    args = parser.parse_args()
    apps = args.apps or [benchmark.folder(m) for m in benchmark.every()]
    contents, unsupported = {}, []
    for app_dir in apps:
        app = discover(app_dir)
        if app.stack.supported:
            contents[app_dir.name] = baseline.app_code(app_dir, app, env_values(app_dir))
        else:
            unsupported.append(app_dir.name)
    if unsupported:
        print(f"unsupported, not reviewed: {', '.join(unsupported)}")
    client, model = client_and_model()
    check_budget(client, model, baseline.SYSTEM, list(contents.values()), args.yes)
    out = ROOT / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_baseline"
    usages = []
    for name, content in tqdm(contents.items(), desc="reviewing", unit="app"):
        review, error, usage = baseline.review(content, client, model)
        usages.append(usage)
        folder = out / name
        folder.mkdir(parents=True)
        saved = {"error": error, "findings": [f.model_dump() for f in review.findings] if review else None}
        (folder / "review.json").write_text(json.dumps(saved, indent=1), encoding="utf-8")
        tqdm.write(f"{name}: {error or f'{len(review.findings)} problems reported'}")
    run = {"model": model, "prompt_version": baseline.PROMPT_VERSION, "effort": config.LLM_EFFORT}
    used = spent(model, usages)
    run |= used | {"apps": list(contents), "unsupported": unsupported}
    out.mkdir(parents=True, exist_ok=True)
    (out / "run.json").write_text(json.dumps(run, indent=1), encoding="utf-8")
    print(f"spent: {used} -> {out}")


if __name__ == "__main__":
    main()
