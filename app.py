"""Dashboard over the results the README reports: streamlit run app.py

Reads only files in results/, found through docs/readme_numbers.yaml so it shows the same runs as the
README. It runs nothing and spends nothing. Explanations are shown where the report run is present
locally; that folder quotes the benchmark apps' code, so it is not in the repo.
"""

import csv
import json
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st
import yaml

ROOT = Path(__file__).resolve().parent
MUTED = "#666666"
SERIES = ["#257de0", "#f47230", "#00b894"]
REVIEWERS = {
    "llm_only": "LLM-only review",
    "code_all": "Code analysis only",
    "code_confident": "Code analysis, confirmed and likely only",
    "trace_all": "Code + trace",
    "trace_confident": "Code + trace, confirmed and likely only",
}


def read(path: str | Path) -> dict | list:
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def with_ci(value: float | None, ci: list | None) -> str:
    return "n/a" if value is None else f"{value:.2f} ({ci[0]:.2f}–{ci[1]:.2f})"


@st.cache_data
def load() -> dict:
    files = yaml.safe_load((ROOT / "docs" / "readme_numbers.yaml").read_text(encoding="utf-8"))["files"]
    stats = Path(files["stats"]).parent
    detection, prediction = read(stats / "detection.json"), read(stats / "prediction.json")
    review = read(stats / "review.json")
    explanations = read(stats / "explanations.json")
    fix_folder = Path(files["fixes"]).parent
    with (ROOT / review["source"] / "verdicts.csv").open(encoding="utf-8") as file:
        verdicts = list(csv.DictReader(file))
    return {
        "stats": stats,
        "detection": detection,
        "prediction": prediction,
        "fixes": read(files["fixes"]),
        "fix_results": [read(p.relative_to(ROOT)) for p in sorted((ROOT / fix_folder).glob("*/result.json"))],
        "review": review,
        "grounding": explanations,
        "report": ROOT / explanations["source"],
        "verdicts": verdicts,
        "endpoints": {
            p.parent.name: read(p.relative_to(ROOT))["endpoints"]
            for p in sorted((ROOT / prediction["source"]).glob("*/comparison.json"))
        },
    }


def results_tab(data: dict) -> None:
    st.subheader("Finding the problems")
    rows = [
        {
            "Reviewer": label,
            "Precision": with_ci(o["precision"], o["precision_95ci"]),
            "Recall": with_ci(o["recall"], o["recall_95ci"]),
            "Found": o["tp"],
            "False alarms": o["fp"],
            "Missed": o["fn"],
        }
        for name, label in REVIEWERS.items()
        if (o := data["detection"]["reviewers"].get(name, {}).get("overall"))
    ]
    st.dataframe(pd.DataFrame(rows), hide_index=True)
    st.image(str(ROOT / data["stats"] / "detection.png"))

    p, f, r, g = data["prediction"], data["fixes"], data["review"], data["grounding"]
    st.subheader("Predicting where it breaks")
    st.dataframe(
        pd.DataFrame(
            [
                ("Predicted within 2× of measured", with_ci(p["within_2x"], p["within_2x_95ci"])),
                (
                    "Median measured ÷ predicted",
                    with_ci(p["median_measured_over_predicted"], p["median_ratio_95ci"]),
                ),
                ("Correct 'breaks first' endpoint", f"{p['breaks_first_correct']:.2f}"),
                ("Rank correlation (median Spearman)", f"{p['spearman_median']:.2f}"),
            ],
            columns=["Metric", "Value"],
        ),
        hide_index=True,
    )
    st.subheader("Suggested fixes and explanations")
    st.dataframe(
        pd.DataFrame(
            [
                ("Fixes that raised the breaking point", f"{f['raised']} of {f['fixes']}"),
                ("Median capacity gain", f"{f['median_gain']:.0f}×"),
                (
                    "Explanations judged correct (by Claude)",
                    with_ci(r["share_correct"], r["share_correct_95ci"]),
                ),
                (
                    "Fixes judged to work (by Claude)",
                    with_ci(r["share_fix_works"], r["share_fix_works_95ci"]),
                ),
                ("Sentences citing only what the model was sent", f"{g['share_grounded']:.2f}"),
            ],
            columns=["Metric", "Value"],
        ),
        hide_index=True,
    )
    st.caption(
        "Intervals are bootstrap 95% intervals over apps. The review was done by Claude, the model that "
        "wrote the explanations, not by a person. See the README for what each number does and does not show."
    )


def app_tab(data: dict) -> None:
    apps = sorted({row["app"] for row in data["verdicts"]})
    app = st.selectbox("App", apps)
    fixes = {f["finding"]: f for f in data["fix_results"] if f["app"] == app}
    rows = []
    for row in (r for r in data["verdicts"] if r["app"] == app):
        index = int(row["id"].split("#")[1])
        fix = fixes.get(index)
        rows.append(
            {
                "#": index,
                "Problem": row["problem"],
                "Endpoint": row["endpoint"],
                "Explanation": row["explanation"],
                "Fix": row["fix"],
                "Broke at before → after (rps)": (
                    f"{fix['before']} → {[a if a else 'held' for a in fix['after']]}" if fix else ""
                ),
                "Review note": row["note"],
            }
        )
    st.dataframe(pd.DataFrame(rows), hide_index=True)
    path = data["report"] / app / "explanations.json"
    if not path.is_file():
        st.info(
            "The explanations themselves are only on the machine that ran them (they quote the app's code)."
        )
        return
    for index, explained in enumerate(json.loads(path.read_text(encoding="utf-8"))):
        finding, output = explained["finding"], explained["output"]
        with st.expander(f"#{index} {finding['problem']} on {finding['endpoint']}"):
            if output is None:
                st.write(f"No explanation: {explained['error']}")
                continue
            st.markdown("\n".join(f"- {s['text']}" for s in output["explanation"]))
            st.markdown("**Impact**\n\n" + "\n".join(f"- {s['text']}" for s in output["impact"]))
            if output["fix_diff"]:
                st.code(output["fix_diff"], language="diff")


def prediction_tab(data: dict) -> None:
    top = max(r["predicted_rps"] for rows in data["endpoints"].values() for r in rows)
    points = []
    for app, rows in data["endpoints"].items():
        for r in rows:
            if r["held_above"]:
                kind, measured = "held to the top step", 473
            elif r["measured_rps"] == 1:
                kind, measured = "broke at the first step", 1
            else:
                kind, measured = "broke in between", r["measured_rps"]
            predicted = max(r["predicted_rps"], 0.5)  # a prediction of 0 rps cannot sit on a log axis
            points.append(
                {
                    "App": app,
                    "Endpoint": r["endpoint"],
                    "Predicted": predicted,
                    "Measured": measured,
                    "Result": kind,
                }
            )
    frame = pd.DataFrame(points)
    scale = alt.Scale(type="log", domain=[0.4, max(top, 473) * 1.5])
    kinds = ["broke in between", "broke at the first step", "held to the top step"]
    dots = (
        alt.Chart(frame)
        .mark_point(size=90, filled=True, opacity=0.85, stroke="white", strokeWidth=2)
        .encode(
            x=alt.X("Predicted:Q", scale=scale, title="Predicted breaking point (requests per second)"),
            y=alt.Y("Measured:Q", scale=scale, title="Measured breaking point (requests per second)"),
            color=alt.Color(
                "Result:N", scale=alt.Scale(domain=kinds, range=SERIES), legend=alt.Legend(orient="top")
            ),
            shape=alt.Shape(
                "Result:N", scale=alt.Scale(domain=kinds, range=["circle", "square", "triangle-up"])
            ),
            tooltip=["App", "Endpoint", alt.Tooltip("Predicted:Q", format=".1f"), "Measured", "Result"],
        )
    )
    band = pd.DataFrame({"x": [0.4, max(top, 473) * 1.5]})
    lines = [
        alt.Chart(band.assign(y=band.x * factor))
        .mark_line(color=MUTED, strokeDash=dash, strokeWidth=1)
        .encode(x="x:Q", y="y:Q")
        for factor, dash in ((1, []), (2, [4, 4]), (0.5, [4, 4]))
    ]
    st.altair_chart(alt.layer(*lines, dots).properties(height=480), width="stretch")
    st.caption(
        "Solid line: prediction equals measurement; dashed: within 2×. Endpoints that broke at the first "
        "step or held to the top step only bound the true breaking point. Predictions of 0 rps are drawn "
        "at 0.5."
    )

    st.subheader("Fixes: breaking point before and after")
    rows = []
    for f in data["fix_results"]:
        name = f"{f['app']} #{f['finding']} {f['problem']}"
        for when, values in (("before", f["before"]), ("after", f["after"])):
            capacities = sorted(473 if v is None else v for v in values)
            rows.append({"Fix": name, "Endpoint": f["endpoint"], "When": when, "Median": capacities[1]})
    fixes = pd.DataFrame(rows)
    chart = (
        alt.Chart(fixes)
        .mark_point(size=90, filled=True, stroke="white", strokeWidth=2)
        .encode(
            x=alt.X(
                "Median:Q",
                scale=alt.Scale(type="log", domain=[0.8, 600]),
                title="Median breaking point (requests per second; 473 = held to the top step)",
            ),
            y=alt.Y("Fix:N", title=None, sort=None),
            color=alt.Color(
                "When:N",
                scale=alt.Scale(domain=["before", "after"], range=SERIES[:2]),
                legend=alt.Legend(orient="top"),
            ),
            tooltip=["Fix", "Endpoint", "When", "Median"],
        )
    )
    rule = (
        alt.Chart(fixes)
        .mark_rule(color=MUTED)
        .encode(x="min(Median):Q", x2="max(Median):Q", y=alt.Y("Fix:N", sort=None))
    )
    st.altair_chart((rule + chart).properties(height=30 * fixes["Fix"].nunique()), width="stretch")
    st.caption(
        "A higher breaking point is not the same as a working fix: most row caps return less data "
        "(see the review)."
    )


def main() -> None:
    st.set_page_config(page_title="ScaleSight results", layout="wide")
    st.title("ScaleSight results")
    st.caption("Seven open-source apps at 100,000 rows. Every figure is read from results/.")
    data = load()
    results, explorer, predicted = st.tabs(["Results", "App explorer", "Predicted vs. measured"])
    with results:
        results_tab(data)
    with explorer:
        app_tab(data)
    with predicted:
        prediction_tab(data)


main()
