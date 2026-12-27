"""LLM-only baseline: the app's whole back-end code, redacted, under one fixed prompt that asks for the
same ten problems ScaleSight looks for. Its answers are scored against the same manifests."""

from pathlib import Path

import anthropic

from scalesight.analyze.no_backup import WHOLE_APP
from scalesight.discover.syntax import app_files
from scalesight.explain.llm import ask, numbered_lines, redact
from scalesight.models import AppMap, BaselineReview
from scalesight.trace.docker_runner import EXCLUDED_DIRS

PROMPT_VERSION = "baseline_v1"
SYSTEM = (Path(__file__).parent / "prompts" / f"{PROMPT_VERSION}.md").read_text(encoding="utf-8")
CODE_SUFFIXES = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".prisma", ".sql", "package.json")


def app_code(app_dir: Path, app: AppMap, secrets: set[str]) -> str:
    """The user message: every source file with numbered lines, secrets redacted, then the endpoint list."""
    parts = []
    for path in app_files(app_dir, CODE_SUFFIXES):
        relative = path.relative_to(app_dir)
        if EXCLUDED_DIRS & set(relative.parts):
            continue
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        parts.append(
            f"=== {relative.as_posix()} ===\n{redact(numbered_lines(lines, 1, len(lines)), secrets)}"
        )
    endpoints = [f"{e.method} {e.path}" for e in app.endpoints] + [WHOLE_APP]
    return "\n\n".join([*parts, "=== Endpoints ===\n" + "\n".join(endpoints)])


def review(
    content: str, client: anthropic.Anthropic, model: str
) -> tuple[BaselineReview | None, str | None, dict]:
    return ask(SYSTEM, content, BaselineReview, client, model)
