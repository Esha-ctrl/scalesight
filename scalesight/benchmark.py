"""The benchmark: manifests, where each app lives, paired variants, checks before use, frozen labels."""

import hashlib
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path

import yaml

from scalesight.analyze.no_backup import WHOLE_APP
from scalesight.discover import discover
from scalesight.discover.syntax import app_files
from scalesight.explain.llm import redact
from scalesight.models import Manifest
from scalesight.trace.docker_runner import EXCLUDED_DIRS

BENCHMARK = Path(__file__).resolve().parent.parent / "benchmark"
MANIFESTS = BENCHMARK / "manifests"
FROZEN = MANIFESTS / "frozen.json"
TEXT_SUFFIXES = (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".json", ".prisma", ".sql", ".yaml", ".yml")


def load(app_dir: Path) -> Manifest | None:
    """The manifest for an app folder, found by the folder's name; None if it has none."""
    path = MANIFESTS / f"{app_dir.name}.yaml"
    return (
        Manifest.model_validate(yaml.safe_load(path.read_text(encoding="utf-8"))) if path.is_file() else None
    )


def every() -> list[Manifest]:
    return [load(Path(path.stem)) for path in sorted(MANIFESTS.glob("*.yaml"))]


def folder(manifest: Manifest) -> Path:
    return BENCHMARK / ("variants" if manifest.base else "apps") / manifest.app


def labels_digest(manifests: list[Manifest]) -> str:
    """SHA-256 of every app's labels, so a change after freezing is caught."""
    labels = {m.app: [label.model_dump() for label in m.problems] for m in manifests}
    return hashlib.sha256(json.dumps(labels, sort_keys=True).encode()).hexdigest()


def check_frozen(manifests: list[Manifest]) -> None:
    """Stop unless the labels were frozen and are unchanged since; scoring calls this first."""
    if not FROZEN.is_file():
        raise SystemExit("Labels are not frozen yet: run scripts/01_prepare_benchmark.py --freeze first.")
    if json.loads(FROZEN.read_text(encoding="utf-8"))["sha256"] != labels_digest(manifests):
        raise SystemExit(
            "Labels changed after they were frozen. Changing a label after seeing results needs agreement."
        )


def build_variant(variant: Manifest) -> None:
    """Copy the base app into benchmark/variants and apply the patch; an existing copy is left as it is."""
    target = folder(variant)
    if target.exists():
        return
    shutil.copytree(
        BENCHMARK / "apps" / variant.base,
        target,
        symlinks=True,  # copied as links, never followed out of the app
        ignore=shutil.ignore_patterns(*EXCLUDED_DIRS, ".env*"),
    )
    patch = BENCHMARK / "patches" / variant.patch
    applied = subprocess.run(["git", "apply", "-p1", str(patch)], cwd=target, capture_output=True, text=True)
    if applied.returncode:
        # A half-built copy would be traced as if it were the variant, so it goes aside for review.
        aside = BENCHMARK.parent / "_to_delete" / f"{variant.app}-{datetime.now():%Y%m%d-%H%M%S}"
        aside.parent.mkdir(exist_ok=True)
        shutil.move(target, aside)
        raise SystemExit(
            f"{variant.patch} does not apply to {variant.base}; copy moved to {aside}:\n{applied.stderr}"
        )


def blockers(item: Manifest, app_dir: Path) -> list[str]:
    """What stops this app from being used as it is."""
    found = []
    if item.source and not (any(app_dir.glob("LICENSE*")) or (app_dir / "SOURCE.md").is_file()):
        found.append("no LICENSE or SOURCE.md")
    app = discover(app_dir)
    if not app.stack.supported:
        found.append(f"unsupported: {', '.join(app.stack.unsupported)}")
    endpoints = {f"{e.method} {e.path}" for e in app.endpoints} | {WHOLE_APP}
    for name in sorted(({label.endpoint for label in item.problems} | set(item.requests)) - endpoints):
        found.append(f"no endpoint {name}")
    return found


def secret_files(app_dir: Path) -> list[str]:
    """Files that may hold a real secret: .env files, and files where redaction would change something."""
    names = [p for p in app_dir.rglob(".env*") if not EXCLUDED_DIRS & set(p.relative_to(app_dir).parts)]
    for path in app_files(app_dir, TEXT_SUFFIXES):
        text = path.read_text("utf-8", "replace")
        if redact(text) != text:
            names.append(path)
    return sorted({p.relative_to(app_dir).as_posix() for p in names})
