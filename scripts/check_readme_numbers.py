"""Check that every number in the README's results section comes from a file in results/.

    python scripts/check_readme_numbers.py

docs/readme_numbers.yaml lists README snippets and, for each number in a snippet (in order), the results
file, key and format it comes from. Every number in the results section must sit in a listed snippet or
in one of the file's `definitions`: settings and metric definitions such as "within 2×", which are not
results. Headings, `code spans` and link targets are skipped. Exits 1 and lists every problem otherwise.
"""

import json
import re
import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
NUMBER = re.compile(r"\d+(?:,\d{3})*(?:\.\d+)?")
SKIPPED = re.compile(r"`[^`]*`|^#.*$|\]\([^)]*\)", re.MULTILINE)


def results_section(readme: str) -> str:
    """The README's results section, with headings and code spans blanked out."""
    start = readme.index("\n## Results")
    end = readme.find("\n## ", start + 1)
    section = readme[start : end if end != -1 else len(readme)]
    return SKIPPED.sub(lambda m: " " * len(m.group()), section)


def lookup(spec: dict, files: dict[str, str], root: Path) -> str:
    """A number as the README should show it: the key(s) summed or counted, then scaled and formatted."""
    data = json.loads((root / files[spec["file"]]).read_text(encoding="utf-8"))

    def at(key: str):
        value = data
        for part in key.split("."):
            value = value[int(part)] if isinstance(value, list) else value[part]
        if spec.get("count"):
            items = list(value.values() if isinstance(value, dict) else value)
            return sum(item is not None for item in items) if spec["count"] == "known" else len(items)
        return value

    keys = spec["key"] if isinstance(spec["key"], list) else [spec["key"]]
    value = sum(at(k) for k in keys) - sum(at(k) for k in spec.get("minus", []))
    return format(value * spec.get("scale", 1), spec.get("format", ".2f"))


def problems(readme: str, mapping: dict, root: Path) -> list[str]:
    section = results_section(readme)
    found, covered = [], set()
    for text in mapping.get("definitions", []) + [entry["text"] for entry in mapping["numbers"]]:
        spans = [m.span() for m in re.finditer(re.escape(text), section)]
        if not spans:
            found.append(f"not in the results section: {text!r}")
        covered.update(i for start, end in spans for i in range(start, end))
    for entry in mapping["numbers"]:
        shown = NUMBER.findall(entry["text"])
        if len(shown) != len(entry["values"]):
            found.append(f"{len(shown)} numbers but {len(entry['values'])} sources: {entry['text']!r}")
            continue
        for number, spec in zip(shown, entry["values"], strict=True):
            expected = lookup(spec, mapping["files"], root)
            if number != expected:
                found.append(f"{number} should be {expected} ({spec['key']}): {entry['text']!r}")
    for m in NUMBER.finditer(section):
        if m.start() not in covered:
            context = section[max(0, m.start() - 40) : m.end() + 40].replace("\n", " ")
            found.append(f"no source for {m.group()}: ...{context}...")
    return found


def main() -> None:
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    mapping = yaml.safe_load((ROOT / "docs" / "readme_numbers.yaml").read_text(encoding="utf-8"))
    found = problems(readme, mapping, ROOT)
    print("\n".join(found) or "every number in the results section matches results/")
    sys.exit(1 if found else 0)


if __name__ == "__main__":
    main()
