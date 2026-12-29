"""The README number check on a hand-made README and results file."""

import copy
import importlib.util
import json
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "check_readme_numbers.py"
spec = importlib.util.spec_from_file_location("check_readme_numbers", SCRIPT)
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)

MAPPING = {
    "files": {"run": "results/run/out.json"},
    "definitions": ["within 2×"],
    "numbers": [
        {
            "text": "recall 0.62 on 7 apps",
            "values": [
                {"file": "run", "key": "recall"},
                {"file": "run", "key": "apps", "count": "all", "format": "d"},
            ],
        },
        {"text": "1,000 rows", "values": [{"file": "run", "key": "sizes.0", "format": ",d"}]},
    ],
}
README = """# Tool

Intro with 5 numbers outside the results.

## Results

### 1. Finding (`results/20261229_stats`)

We saw recall 0.62 on 7 apps within 2× at 1,000 rows.

![plot](results/20261229_stats/p1.png)

## Licence 2026
"""


def run(tmp_path: Path, readme: str = README, mapping: dict = MAPPING) -> list[str]:
    (tmp_path / "results" / "run").mkdir(parents=True)
    out = {"recall": 0.6190, "apps": ["a"] * 7, "sizes": [1000]}
    (tmp_path / "results" / "run" / "out.json").write_text(json.dumps(out))
    return check.problems(readme, mapping, tmp_path)


def test_numbers_that_match_their_source_pass_and_headings_code_and_other_sections_are_skipped(tmp_path):
    assert run(tmp_path) == []


def test_a_number_that_differs_from_its_source_is_reported(tmp_path):
    readme = README.replace("0.62", "0.65")
    assert any("not in the results section" in p for p in run(tmp_path, readme))
    mapping = copy.deepcopy(MAPPING)
    mapping["numbers"][0]["text"] = "recall 0.65 on 7 apps"
    found = run(tmp_path / "again", readme, mapping)
    assert found == ["0.65 should be 0.62 (recall): 'recall 0.65 on 7 apps'"]


def test_a_number_with_no_source_is_reported(tmp_path):
    found = run(tmp_path, README.replace("rows.", "rows and 3 failures."))
    assert len(found) == 1 and found[0].startswith("no source for 3:")
