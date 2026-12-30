"""Dashboard over the results the README reports: streamlit run app.py --server.address 127.0.0.1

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
TOP_STEP = 473
REVIEWERS = {
    "llm_only": "LLM reads the code",
    "code_all": "ScaleSight: code rules",
    "trace_all": "ScaleSight: code + trace",
}
PROBLEMS = {
    "n_plus_one": ("One query per item in a list", "The database is asked once for every item shown."),
    "missing_index": ("Missing index", "The database reads the whole table to find a few rows."),
    "unbounded_query": ("List with no limit", "Every row is sent back, however big the table gets."),
    "over_fetching": ("Fetches more than it needs", "Whole records are read when a few fields would do."),
    "no_cache": ("Same read repeated", "The same database read runs again for every visitor."),
    "connection_per_request": (
        "New connection per request",
        "A fresh database connection for every request.",
    ),
    "slow_external_call": ("Waits on an outside service", "Calls another service with no time limit."),
    "no_rate_limit": ("No limit on paid calls", "One user can run up a paid API bill."),
    "no_retry": ("No retry on failure", "One outside service down takes the feature down."),
    "no_backup": ("No backups found", "Nothing in the code backs up the database."),
}
ICONS = {
    "n_plus_one": "🔁",
    "missing_index": "🗂️",
    "unbounded_query": "🌊",
    "over_fetching": "🎒",
    "no_cache": "♻️",
    "connection_per_request": "🔌",
    "slow_external_call": "🐢",
    "no_rate_limit": "💸",
    "no_retry": "🧱",
    "no_backup": "💾",
}
STYLE = """
<style>
[data-testid="stCaptionContainer"] { font-size: 1rem; }
button[data-baseweb="tab"] p { font-size: 1.15rem; }
[data-testid="stMetricLabel"] p { font-size: 1.05rem; }
.hero {
  padding: 2rem 2.2rem; border-radius: 1.2rem; color: white; margin-bottom: 1.5rem;
  background: linear-gradient(120deg, #257de0 0%, #8e5bd6 55%, #f47230 100%);
}
.hero h1 { color: white; font-size: 3.2rem; margin: 0; padding: 0; }
.hero p { font-size: 1.4rem; margin: 0.4rem 0 0 0; }
.icon { font-size: 2.6rem; line-height: 1.2; }
</style>
"""
VERDICTS = {
    "correct": ("green", "Explanation correct"),
    "partly": ("orange", "Explanation partly right"),
    "wrong": ("red", "Explanation wrong"),
    "works": ("green", "Fix works"),
    "flawed": ("orange", "Fix flawed"),
}


def read(path: str | Path) -> dict | list:
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def source(record: dict) -> Path:
    """The run folder a results file was made from; runs on Windows wrote it with backslashes."""
    return ROOT / record["source"].replace("\\", "/")


def percent(value: float) -> str:
    return f"{value:.0%}"


@st.cache_data
def load() -> dict:
    files = yaml.safe_load((ROOT / "docs" / "readme_numbers.yaml").read_text(encoding="utf-8"))["files"]
    stats = Path(files["stats"]).parent
    prediction, review = read(stats / "prediction.json"), read(stats / "review.json")
    explanations = read(stats / "explanations.json")
    with (source(review) / "verdicts.csv").open(encoding="utf-8") as file:
        verdicts = list(csv.DictReader(file))
    return {
        "detection": read(stats / "detection.json")["reviewers"],
        "prediction": prediction,
        "fixes": read(files["fixes"]),
        "fix_results": [
            read(p.relative_to(ROOT))
            for p in sorted((ROOT / Path(files["fixes"]).parent).glob("*/result.json"))
        ],
        "review": review,
        "report": source(explanations),
        "verdicts": verdicts,
        "endpoints": {
            p.parent.name: read(p.relative_to(ROOT))["endpoints"]
            for p in sorted(source(prediction).glob("*/comparison.json"))
        },
    }


def show(chart: alt.TopLevelMixin, column=st) -> None:
    """Draw a chart with text large enough to read at a glance."""
    column.altair_chart(
        chart.configure_axis(labelFontSize=15, titleFontSize=16)
        .configure_legend(labelFontSize=16, symbolSize=200)
        .configure_title(fontSize=18, anchor="start"),
        width="stretch",
    )


def median_capacity(breaking: list[int | None]) -> int:
    return sorted(TOP_STEP if b is None else b for b in breaking)[len(breaking) // 2]


def intro_page(data: dict) -> None:
    st.markdown(
        '<div class="hero"><h1>🔭 ScaleSight</h1>'
        "<p>Will an app built with AI coding tools cope when more people turn up?</p></div>",
        unsafe_allow_html=True,
    )
    st.write(
        "AI tools can build a web app that works for ten test users. Whether it still works for a thousand "
        "depends on design choices nobody reviewed: a list that sends every row, a database search with no "
        "index, the same slow read repeated for every visitor. ScaleSight reads such an app, says where it "
        "is likely to break as traffic grows and why, and then checks itself by load-testing a local copy."
    )

    st.header("⚙️ How it works")
    steps = [
        ("📖", "1. Read", "Finds the app's endpoints and the design problems in its code."),
        ("⏱️", "2. Measure", "Runs the app in Docker with realistic data and times one request per endpoint."),
        (
            "🔮",
            "3. Predict",
            "Estimates how many requests per second each endpoint can take before it breaks.",
        ),
        ("💬", "4. Explain", "An AI model explains each problem in plain words and suggests a fix."),
        ("🏋️", "5. Check", "Load-tests the local copy to see where each endpoint really breaks."),
    ]
    for column, (icon, title, text) in zip(st.columns(len(steps)), steps, strict=True):
        with column.container(border=True, height="stretch"):
            st.markdown(f'<div class="icon">{icon}</div>', unsafe_allow_html=True)
            st.markdown(f"**{title}**")
            st.write(text)

    st.header("🎯 What we found")
    llm, rules = data["detection"]["llm_only"]["overall"], data["detection"]["code_all"]["overall"]
    labels = llm["tp"] + llm["fn"]
    p, f, r = data["prediction"], data["fixes"], data["review"]
    fixes_judged = sum(r["fixes"].values())
    cards = [
        (
            "🔍 Finding problems",
            percent(llm["recall"]),
            f"of {labels} known problems were found by an AI model simply reading the code.",
            f"ScaleSight's own rules found {percent(rules['recall'])}.",
        ),
        (
            "📈 Predicting load",
            f"{round(p['within_2x'] * p['endpoints'])} of {p['endpoints']}",
            "endpoints broke within a factor of two of the predicted load.",
            "The load test is coarse, so this is weaker than it looks.",
        ),
        (
            "🛠️ Fixes under load",
            f"{f['raised']} of {f['fixes']}",
            "suggested fixes let the endpoint take more load.",
            f"But only {r['fixes']['works']} of {fixes_judged} fixes were safe to apply as written.",
        ),
        (
            "💬 Explanations",
            f"{r['explanations']['correct']} of {sum(r['explanations'].values())}",
            "plain-language explanations were judged correct.",
            "Judged by Claude, the model that wrote them, not by a person.",
        ),
    ]
    for column, (title, number, text, caveat) in zip(st.columns(len(cards)), cards, strict=True):
        with column.container(border=True, height="stretch"):
            st.markdown(f"**{title}**")
            st.markdown(f"# {number}")
            st.write(text)
            st.caption(caveat)

    st.header("💡 In short")
    st.markdown(
        "- 🤖 **To spot problems, an AI model reading the code did better** than ScaleSight's "
        "rule-based checks.\n"
        "- 📏 **To say how much a problem matters, measuring helped:** predictions from one timed request "
        "per endpoint landed close to the load tests.\n"
        "- ⚠️ **The suggested fixes made endpoints faster, mostly by sending less data,** which would change "
        "what the app returns. A faster endpoint is not the same as a working fix."
    )
    apps = len(data["detection"]["llm_only"]["apps_scored"])
    st.info(
        icon="🧪",
        body=f"Tested on {apps} open-source apps on one laptop, so the numbers compare designs; they are not "
        "production capacity. With this few apps, treat every result as a direction, not a proof. Use the "
        "tabs above for the detail.",
    )


def bar_chart(frame: pd.DataFrame, measure: str, title: str) -> alt.LayerChart:
    y = alt.Y("Reviewer:N", sort=list(REVIEWERS.values()), title=None, axis=alt.Axis(labelLimit=320))
    base = alt.Chart(frame).encode(y=y)
    x = alt.X(
        f"{measure}:Q",
        scale=alt.Scale(domain=[0, 1.15]),  # room for the label past the interval
        axis=alt.Axis(format="%", values=[0, 0.2, 0.4, 0.6, 0.8, 1]),
        title=None,
    )
    bars = base.mark_bar(color=SERIES[0], cornerRadiusEnd=6, height=26).encode(
        x=x, tooltip=["Reviewer", alt.Tooltip(f"{measure}:Q", format=".0%")]
    )
    spread = base.mark_rule(color="#9a9a9a", strokeWidth=2).encode(
        x=f"{measure}_low:Q", x2=f"{measure}_high:Q"
    )
    ink = "#e6e6e6" if st.context.theme.type == "dark" else "#191919"
    labels = base.mark_text(align="left", dx=8, fontWeight="bold", fontSize=16, color=ink).encode(
        x=f"{measure}_high:Q", text=alt.Text(f"{measure}:Q", format=".0%")
    )
    return alt.layer(bars, spread, labels).properties(title=title, height=220)


def detection_page(data: dict) -> None:
    llm = data["detection"]["llm_only"]["overall"]
    labels = llm["tp"] + llm["fn"]
    st.header("🕵️ Who spots the real problems?")
    st.write(
        f"Before any results were computed, {labels} design problems were labelled by hand in the test apps. "
        "Each reviewer then looked at the same apps, and its reports were compared with those labels."
    )
    rows = []
    for name, label in REVIEWERS.items():
        o = data["detection"][name]["overall"]
        rows.append(
            {
                "Reviewer": label,
                "Found": o["recall"],
                "Found_low": o["recall_95ci"][0],
                "Found_high": o["recall_95ci"][1],
                "Real": o["precision"],
                "Real_low": o["precision_95ci"][0],
                "Real_high": o["precision_95ci"][1],
            }
        )
    frame = pd.DataFrame(rows)
    left, right = st.columns(2)
    show(bar_chart(frame, "Found", f"How many of the {labels} problems did it find?"), left)
    show(bar_chart(frame, "Real", "How many of its reports were real problems?"), right)
    st.caption(
        "The grey line across each bar is the range the result could plausibly take with a different set of "
        "apps (a 95% bootstrap interval). Wide lines mean few apps."
    )
    for column, (name, label) in zip(st.columns(len(REVIEWERS)), REVIEWERS.items(), strict=True):
        o = data["detection"][name]["overall"]
        with column.container(border=True):
            st.markdown(f"**{label}**")
            st.markdown(f"✅ found **{o['tp']}**  \n🙈 missed **{o['fn']}**  \n🚨 false alarms **{o['fp']}**")
    st.write(
        "Adding the trace did not change which problems ScaleSight reported: it adds measurements to what "
        "the code rules find, not new findings. Its value shows up in the predictions."
    )


def prediction_page(data: dict) -> None:
    p = data["prediction"]
    st.header("🔮 Can it guess when an endpoint breaks?")
    st.write(
        "An endpoint counts as broken once its slowest 1 in 20 requests take more than a second, or more "
        "than 1 in 100 fail. ScaleSight predicted, for each endpoint, how many requests per second it could "
        "take before that happens. The load test then raised the traffic step by step until it did."
    )
    a, b, c = st.columns(3)
    a.metric(
        "Within a factor of two", f"{round(p['within_2x'] * p['endpoints'])} of {p['endpoints']} endpoints"
    )
    b.metric("First endpoint to break named correctly", f"{percent(p['breaks_first_correct'])} of apps")
    c.metric(
        "Endpoints held, compared with the prediction", f"{p['median_measured_over_predicted']:.1f}× as much"
    )

    points = []
    for app, rows in data["endpoints"].items():
        for row in rows:
            if row["held_above"]:
                kind, measured = "never broke in the test", TOP_STEP
            elif row["measured_rps"] == 1:
                kind, measured = "broke at the lowest load", 1
            else:
                kind, measured = "broke in between", row["measured_rps"]
            predicted = max(row["predicted_rps"], 0.5)  # a prediction of 0 rps cannot sit on a log axis
            points.append(
                {
                    "App": app,
                    "Endpoint": row["endpoint"],
                    "Predicted": predicted,
                    "Measured": measured,
                    "Result": kind,
                }
            )
    frame = pd.DataFrame(points)
    edge = max(frame["Predicted"].max(), TOP_STEP) * 1.5
    scale = alt.Scale(type="log", domain=[0.4, edge], nice=False)
    kinds = ["broke in between", "broke at the lowest load", "never broke in the test"]
    dots = (
        alt.Chart(frame)
        .mark_point(size=180, filled=True, opacity=0.9, stroke="white", strokeWidth=2)
        .encode(
            x=alt.X("Predicted:Q", scale=scale, title="Predicted: requests per second it can take"),
            y=alt.Y("Measured:Q", scale=scale, title="Measured: requests per second it took"),
            color=alt.Color(
                "Result:N",
                scale=alt.Scale(domain=kinds, range=SERIES),
                legend=alt.Legend(orient="top", title=None),
            ),
            shape=alt.Shape(
                "Result:N", scale=alt.Scale(domain=kinds, range=["circle", "square", "triangle-up"])
            ),
            tooltip=["App", "Endpoint", alt.Tooltip("Predicted:Q", format=".1f"), "Measured", "Result"],
        )
    )
    band = pd.DataFrame({"x": [0.4, edge]})
    band = band.assign(low=band.x / 2, high=band.x * 2, same=band.x)
    shade = alt.Chart(band).mark_area(color=SERIES[0], opacity=0.08).encode(x="x:Q", y="low:Q", y2="high:Q")
    line = alt.Chart(band).mark_line(color=MUTED, strokeWidth=1).encode(x="x:Q", y="same:Q")
    show(alt.layer(shade, line, dots).properties(height=520))
    st.info(
        icon="👀",
        body="**How to read this:** each dot is one endpoint. On the grey line the prediction was "
        "exact; inside the shaded band it was within a factor of two. Dots above the line took more "
        "load than predicted. Squares broke at the lowest load tested and triangles never broke up to "
        f"{TOP_STEP} requests per second, so for those the test only shows the prediction was on the "
        "right side.",
    )


def fixes_page(data: dict) -> None:
    st.header("🛠️ Do the suggested fixes help?")
    st.write(
        "For each problem, the AI model suggested a code change. Each change that a load test could check "
        "was applied to a copy of the app and load-tested again, and every change was also read against "
        "the code."
    )
    st.subheader("🏋️ Under load: how much traffic the endpoint took, before and after")
    rows = []
    for fix in data["fix_results"]:
        name = f"{PROBLEMS[fix['problem']][0]}: {fix['endpoint']} ({fix['app']})"
        rows += [
            {"Fix": name, "When": "before the fix", "Requests per second": median_capacity(fix["before"])},
            {"Fix": name, "When": "after the fix", "Requests per second": median_capacity(fix["after"])},
        ]
    frame = pd.DataFrame(rows)
    y = alt.Y("Fix:N", title=None, sort=None, axis=alt.Axis(labelLimit=520))
    x = alt.X(
        "Requests per second:Q",
        scale=alt.Scale(type="log", domain=[0.8, 600], nice=False),
        title="Requests per second (log scale)",
    )
    link = (
        alt.Chart(frame)
        .mark_rule(color=MUTED, strokeWidth=3)
        .encode(x="min(Requests per second):Q", x2="max(Requests per second):Q", y=y)
    )
    dots = (
        alt.Chart(frame)
        .mark_point(size=200, filled=True, opacity=1, stroke="white", strokeWidth=2)
        .encode(
            x=x,
            y=y,
            color=alt.Color(
                "When:N",
                scale=alt.Scale(domain=["before the fix", "after the fix"], range=SERIES[:2]),
                legend=alt.Legend(orient="top", title=None),
            ),
            tooltip=["Fix", "When", "Requests per second"],
        )
    )
    show(alt.layer(link, dots).properties(height=40 * frame["Fix"].nunique()))
    st.caption(f"Medians of three runs. {TOP_STEP} means the endpoint never broke in the test.")

    r = data["review"]
    st.subheader("🧐 Read against the code: would the fix be safe to apply?")
    verdicts = [
        ("works", "✅ Works", "fixes the problem without changing what the app returns"),
        ("flawed", "⚠️ Flawed", "caps the list, so anyone who needs every row silently gets fewer"),
        ("wrong", "❌ Wrong", "caps the list for a problem that is about extra fields, so the problem stays"),
    ]
    for column, (key, title, text) in zip(st.columns(len(verdicts)), verdicts, strict=True):
        with column.container(border=True, height="stretch"):
            st.markdown(f"# {r['fixes'].get(key, 0)}")
            st.markdown(f"**{title}**")
            st.write(text)
    st.warning(
        "Most fixes made endpoints faster by sending back less data. That is why the load test looks good "
        "while most fixes would not be safe to ship as written. These verdicts were made by Claude, the "
        "model that wrote the fixes, not by a person."
    )


def explorer_page(data: dict) -> None:
    st.header("🧭 Explore an app")
    apps = sorted({row["app"] for row in data["verdicts"]})
    app = st.selectbox("Choose an app", apps)
    findings = [row for row in data["verdicts"] if row["app"] == app]
    fixes = {fix["finding"]: fix for fix in data["fix_results"] if fix["app"] == app}
    path = data["report"] / app / "explanations.json"
    explained = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None
    st.write(f"ScaleSight reported {len(findings)} problems in this app.")
    for row in findings:
        index = int(row["id"].split("#")[1])
        name, meaning = PROBLEMS[row["problem"]]
        with st.container(border=True):
            st.markdown(f"#### {ICONS[row['problem']]} {name} on `{row['endpoint']}`")
            st.caption(meaning)
            badges = [
                f":{VERDICTS[v][0]}-badge[{VERDICTS[v][1]}]"
                for v in (row["explanation"], row["fix"])
                if v in VERDICTS
            ]
            if row["fix"] == "wrong":
                badges.append(":red-badge[Fix wrong]")
            st.markdown(" ".join(badges) or ":gray-badge[No fix suggested]")
            if fix := fixes.get(index):
                st.write(
                    f"🏋️ Load test: broke at {median_capacity(fix['before'])} requests per second before the "
                    f"fix, {median_capacity(fix['after'])} after."
                )
            if row["note"]:
                st.caption(f"Review note: {row['note']}")
            if explained and (output := explained[index]["output"]):
                with st.expander("Read the explanation"):
                    st.markdown("\n".join(f"- {s['text']}" for s in output["explanation"] + output["impact"]))
                    if output["fix_diff"]:
                        st.code(output["fix_diff"], language="diff")
    if explained is None:
        st.caption(
            "The explanations themselves are only on the machine that ran them, as they quote the app's code."
        )


def main() -> None:
    st.set_page_config(page_title="ScaleSight", page_icon="🔭", layout="wide")
    st.markdown(STYLE, unsafe_allow_html=True)
    data = load()
    pages = st.tabs(
        ["🏠 What is ScaleSight", "🔍 Finding problems", "📈 Predicting load", "🛠️ Fixes", "🧭 Explore an app"]
    )
    for tab, page in zip(
        pages, (intro_page, detection_page, prediction_page, fixes_page, explorer_page), strict=True
    ):
        with tab:
            page(data)


main()
