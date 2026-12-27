"""Report for one app: findings ranked by impact with their evidence and explanations, predicted vs.
measured breaking points, the app map, and what was not checked. It never says an app will scale."""

import json
import math
import os
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, select_autoescape

from scalesight.models import AppMap, Explanation, Finding, Prediction

TEMPLATES = Path(__file__).parent / "templates"
PROBLEM_NAMES = {
    "n_plus_one": "N+1 queries",
    "missing_index": "Missing index",
    "unbounded_query": "Unbounded query",
    "over_fetching": "Over-fetching",
    "no_cache": "No caching of a hot read",
    "connection_per_request": "Connection per request",
    "slow_external_call": "Slow external call",
    "no_rate_limit": "No rate limit on paid calls",
    "no_retry": "No retry or fallback",
    "no_backup": "No backups",
}
CONFIDENCE_ORDER = {"confirmed": 0, "likely": 1, "possible": 2}
ALWAYS_NOT_CHECKED = [
    "The frontend, server actions and anything not reached from the endpoints listed above.",
    "How outside services behave: calls to them are checked in the code only, because the test containers "
    "run offline and outside services are not stubbed.",
    "Load: problems marked as checked by code only, or as a design flag, were not load-tested.",
    "Production capacity: breaking points come from a laptop with fixed container limits, so they compare "
    "endpoints and designs rather than predict real traffic, and they are optimistic for endpoints where "
    "the database does most of the work.",
]
_environment = Environment(
    loader=FileSystemLoader(TEMPLATES),
    autoescape=select_autoescape(enabled_extensions=("html.j2",), default=False),
    trim_blocks=True,
    lstrip_blocks=True,
)
_environment.filters["thousands"] = "{:,}".format
_environment.filters["rps"] = lambda rate: "under 1 rps" if rate < 1 else f"{rate:.0f} rps"


def seriousness(finding: Finding, capacity: dict[str, float]) -> tuple:
    """Sort key, most serious first: confirmed before likely before possible, load-verifiable before
    not, then the endpoint predicted to break soonest."""
    return (
        CONFIDENCE_ORDER[finding.confidence],
        not finding.verifiable_by_load,
        capacity.get(finding.endpoint, math.inf),
    )


def render(
    out: Path,
    app_name: str,
    app_dir: Path,
    app: AppMap,
    findings: list[Finding],
    sizes: list[int],
    skipped: list[str],
    predictions: list[Prediction] = (),
    comparison: list[dict] = (),
    explanations: dict[int, Explanation] | None = None,
) -> None:
    """Write report.md and report.html into `out`; `explanations` is keyed by index in `findings`."""
    capacity = {p.endpoint: p.breaking_rps for p in predictions}
    rows = []
    for index, finding in sorted(enumerate(findings), key=lambda pair: seriousness(pair[1], capacity)):
        explanation = (explanations or {}).get(index)
        rows.append(
            {
                "finding": finding,
                "name": PROBLEM_NAMES.get(finding.problem, finding.problem),
                "refs": [
                    {
                        "label": f"{r.file}:{r.start_line}"
                        + (f"-{r.end_line}" if r.end_line != r.start_line else ""),
                        "href": Path(os.path.relpath(app_dir / r.file, out)).as_posix(),
                    }
                    for r in finding.code_refs
                ],
                "evidence": json.dumps(finding.evidence, indent=1, default=str),
                "capacity": capacity.get(finding.endpoint),
                "explanation": explanation,
                "explained": explanations is not None,
            }
        )
    context = {
        "app_name": app_name,
        "stack": app.stack,
        "sizes": sizes,
        "rows": rows,
        "predictions": sorted(predictions, key=lambda p: p.breaking_rps),
        "comparison": {row["endpoint"]: row for row in comparison},
        "endpoints": app.endpoints,
        "not_checked": [*app.stack.unsupported, *(f"Not traced: {s}" for s in skipped), *ALWAYS_NOT_CHECKED],
    }
    out.mkdir(parents=True, exist_ok=True)
    for name in ("report.md", "report.html"):
        (out / name).write_text(_environment.get_template(f"{name}.j2").render(**context), encoding="utf-8")
