"""Write a sheet for reviewing the LLM's explanations by hand, and a file for the verdicts.

    python scripts/09_review_sheet.py --report results/A_report

For each explained finding, the sheet shows what the model was sent (code lines and evidence) next to
what it wrote. What was sent is rebuilt from the report run's trace and prediction folders and must match
a cached answer, so the sheet shows exactly what the model saw. Writes results/<timestamp>_review/
sheet.md (quotes the apps' code, so it is not tracked) and verdicts.csv, to be filled in by the reviewer.
"""

import argparse
import csv
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scalesight.cli import capacity_evidence, load  # noqa: E402
from scalesight.explain.llm import SYSTEM, cache_path, env_values, message, request  # noqa: E402
from scalesight.models import Explanation  # noqa: E402

GUIDE = """# Explanation review

For each finding, read the code and evidence the model was sent, then what it wrote. Fill in
`verdicts.csv` (one row per finding, same ids):

- `explanation`: **correct** (every sentence is true to the code and evidence, and the impact is a fair
  reading of the numbers), **partly** (the main point is right but a claim is wrong or overstated) or
  **wrong** (the main point is wrong).
- `fix`: **works** (it fixes the problem without changing what the endpoint returns to its callers),
  **flawed** (it helps but drops data a caller needs, changes behaviour or would not compile) or
  **wrong**. Leave `none` where there is no fix.
- `note`: anything worth saying, especially for partly, flawed and wrong.

Sources after each sentence are the code lines and evidence fields the model cited.
"""
FIELDS = ["id", "app", "problem", "endpoint", "explanation", "fix", "note"]


def sentences(title: str, items: list) -> list[str]:
    return [f"**{title}**", ""] + [f"- {s.text} _({', '.join(s.sources)})_" for s in items] + [""]


def entry(id_: str, explained: Explanation, sent: dict) -> list[str]:
    finding, output = explained.finding, explained.output
    lines = [f"## {id_}: {finding.problem} on `{finding.endpoint}`", ""]
    lines += [f"Confidence: {finding.confidence} ({finding.source}).", ""]
    for code in sent["code"]:
        lines += [f"`{code['file']}`, lines {code['start_line']}–{code['end_line']}:", "", "~~~~"]
        lines += [code["code"], "~~~~", ""]
    lines += ["Evidence:", "", "~~~~json", json.dumps(sent["evidence"], indent=1), "~~~~", ""]
    lines += sentences("Explanation", output.explanation) + sentences("Impact", output.impact)
    if output.fix_diff:
        lines += ["**Suggested fix**", "", "~~~~diff", output.fix_diff.rstrip("\n"), "~~~~", ""]
    return lines


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--report", type=Path, required=True, help="results folder of an explained report")
    args = parser.parse_args()
    run = json.loads((args.report / "run.json").read_text(encoding="utf-8"))
    sheet, rows = [GUIDE], []
    for folder in sorted(p.parent for p in args.report.glob("*/explanations.json")):
        app_dir = ROOT / "benchmark" / "apps" / folder.name
        reviewed = load(app_dir, ROOT / run["trace"], ROOT / run["predict"])
        stored = json.loads((folder / "explanations.json").read_text(encoding="utf-8"))
        secrets = env_values(app_dir)
        for index, (finding, data) in enumerate(zip(reviewed.findings, stored, strict=True)):
            explained = Explanation.model_validate(data)
            sent = request(finding, app_dir, capacity_evidence(finding, reviewed), secrets)
            same = finding.model_dump_json() == explained.finding.model_dump_json()  # JSON keys are strings
            if not same or not cache_path(run["model"], SYSTEM, message(sent)).is_file():
                raise SystemExit(f"{folder.name} #{index}: cannot rebuild what the model was sent")
            if explained.output is None:
                continue
            id_ = f"{folder.name}#{index}"
            sheet += entry(id_, explained, sent)
            fix = "" if explained.output.fix_diff else "none"
            rows.append([id_, folder.name, finding.problem, finding.endpoint, "", fix, ""])
    out = ROOT / "results" / f"{datetime.now():%Y%m%d-%H%M%S}_review"
    out.mkdir(parents=True)
    (out / "sheet.md").write_text("\n".join(sheet), encoding="utf-8")
    with (out / "verdicts.csv").open("w", newline="", encoding="utf-8") as file:
        csv.writer(file).writerows([FIELDS] + rows)
    (out / "settings.json").write_text(json.dumps({"report": str(args.report)}, indent=1), encoding="utf-8")
    print(f"{len(rows)} explanations to review -> {out}")


if __name__ == "__main__":
    main()
