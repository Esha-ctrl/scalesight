"""Manifests, paired variants, the checks before an app is used, frozen labels and the baseline message."""

import shutil
from pathlib import Path

import pydantic
import pytest
import yaml

from scalesight import benchmark
from scalesight.discover import discover
from scalesight.explain import baseline
from scalesight.models import Manifest

FIXTURE = Path(__file__).parent / "fixtures" / "express_pg_js"
SOURCE = {"kind": "repo", "licence": "MIT", "url": "https://example.com/app", "commit": "abc123"}
LABEL = {"problem": "unbounded_query", "endpoint": "GET /todos", "origin": "natural", "confirmed_by": "read"}
PATCH = """--- a/db.js
+++ b/db.js
@@ -1,2 +1,2 @@
-{first}
+// changed in the variant
 
"""


@pytest.fixture
def bench(tmp_path, monkeypatch):
    root = tmp_path / "benchmark"
    for name in ("apps", "variants", "manifests", "patches"):
        (root / name).mkdir(parents=True)
    monkeypatch.setattr(benchmark, "BENCHMARK", root)
    monkeypatch.setattr(benchmark, "MANIFESTS", root / "manifests")
    monkeypatch.setattr(benchmark, "FROZEN", root / "manifests" / "frozen.json")
    app = root / "apps" / "todos"
    shutil.copytree(FIXTURE, app, ignore=shutil.ignore_patterns("node_modules"))
    (app / "LICENSE").write_text("MIT")
    return root


def write_manifest(root: Path, **fields) -> Manifest:
    (root / "manifests" / f"{fields['app']}.yaml").write_text(yaml.safe_dump(fields))
    return benchmark.load(Path(fields["app"]))


def test_a_manifest_has_either_a_source_or_a_base_and_patch():
    Manifest(app="a", source=SOURCE)
    Manifest(app="b", base="a", patch="b.patch")
    for fields in ({}, {"source": SOURCE, "base": "a", "patch": "p"}, {"base": "a"}, {"patch": "p"}):
        with pytest.raises(pydantic.ValidationError):
            Manifest(app="x", **fields)


def test_a_variant_is_a_patched_copy_and_the_original_is_untouched(bench):
    original = bench / "apps" / "todos"
    (original / "node_modules").mkdir()
    (original / ".env").write_text("DATABASE_URL=postgres://u:p@h/db")
    first = (original / "db.js").read_text().splitlines()[0]
    (bench / "patches" / "todos__x.patch").write_bytes(PATCH.format(first=first).encode())
    variant = write_manifest(bench, app="todos__x", base="todos", patch="todos__x.patch")
    benchmark.build_variant(variant)
    copy = bench / "variants" / "todos__x"
    assert (copy / "db.js").read_text().splitlines()[0] == "// changed in the variant"
    assert (original / "db.js").read_text().splitlines()[0] == first
    assert not (copy / "node_modules").exists() and not (copy / ".env").exists()


def test_a_patch_that_does_not_apply_leaves_no_variant_behind(bench):
    (bench / "patches" / "bad.patch").write_bytes(PATCH.format(first="a line that is not there").encode())
    variant = write_manifest(bench, app="todos__bad", base="todos", patch="bad.patch")
    with pytest.raises(SystemExit, match="does not apply"):
        benchmark.build_variant(variant)
    assert not (bench / "variants" / "todos__bad").exists()
    assert list((bench.parent / "_to_delete").iterdir())  # moved aside, never deleted


def test_blockers_name_a_missing_licence_and_labels_for_endpoints_that_do_not_exist(bench):
    app = bench / "apps" / "todos"
    good = write_manifest(bench, app="todos", source=SOURCE, problems=[LABEL])
    assert benchmark.blockers(good, app) == []
    (app / "LICENSE").unlink()
    wrong = write_manifest(bench, app="todos", source=SOURCE, problems=[LABEL | {"endpoint": "GET /nothing"}])
    assert benchmark.blockers(wrong, app) == ["no LICENSE or SOURCE.md", "no endpoint GET /nothing"]


def test_files_that_may_hold_a_secret_are_listed_by_name(bench):
    app = bench / "apps" / "todos"
    (app / ".env.local").write_text("X=1")
    (app / "keys.js").write_text('const stripe = "sk_live_51Habcdefghijklmnop";')
    assert benchmark.secret_files(app) == [".env.local", "keys.js"]


def test_scoring_stops_unless_the_labels_are_frozen_and_unchanged(bench):
    manifests = [write_manifest(bench, app="todos", source=SOURCE, problems=[LABEL])]
    with pytest.raises(SystemExit, match="not frozen"):
        benchmark.check_frozen(manifests)
    benchmark.FROZEN.write_text(f'{{"sha256": "{benchmark.labels_digest(manifests)}"}}')
    benchmark.check_frozen(manifests)
    changed = [write_manifest(bench, app="todos", source=SOURCE, problems=[LABEL | {"origin": "planted"}])]
    with pytest.raises(SystemExit, match="changed after they were frozen"):
        benchmark.check_frozen(changed)


def test_the_baseline_gets_numbered_redacted_code_and_the_endpoint_list(tmp_path):
    app = tmp_path / "todos"
    shutil.copytree(FIXTURE, app, ignore=shutil.ignore_patterns("node_modules"))
    (app / "node_modules" / "pkg").mkdir(parents=True)
    (app / "node_modules" / "pkg" / "index.js").write_text("module.exports = 1")
    (app / "config.js").write_text('module.exports = { secret: "correct-horse-battery" };')
    content = baseline.app_code(app, discover(app), {"correct-horse-battery"})
    assert '=== config.js ===\n1 | module.exports = { secret: "<redacted>" };' in content
    assert "node_modules" not in content and "correct-horse" not in content
    endpoints = content.split("=== Endpoints ===\n")[1].splitlines()
    assert "GET /todos" in endpoints and endpoints[-1] == "(whole app)"
