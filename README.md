# ScaleSight — Will Your AI-Built App Scale?

**Reads an AI-built web app, predicts where its design will break under load, explains why in plain language — and then checks its own predictions with real load tests.**

> **Status:** work in progress. Detection, prediction and fix results are in; explanations are still `TBD`. A CI check (`scripts/check_readme_numbers.py`) fails the build if a number in the results section does not match a file in `results/`.
>
> *ScaleSight is a working name.*

AI coding tools (Cursor, Claude Code, Bolt, Lovable) write apps that work on the first try with ten test users. Whether they still work with a thousand users depends on design choices nobody reviewed: a database query inside a loop, a missing index, a list endpoint with no limit, a paid AI API call with no rate limit. The people shipping these apps often can't spot these problems, and AI code reviewers flag them inconsistently.

ScaleSight acts like a senior engineer reviewing the design:

1. **Analyse** — read the code and database schema, find the endpoints and the design problems in them.
2. **Trace** — run the app locally in Docker, call every endpoint once with realistic data, and record what really happens (queries per request, query plans, payload sizes, external calls).
3. **Predict** — estimate, for every endpoint, the load at which it breaks (p95 latency over 1 s or more than 1% errors), and which endpoint breaks first.
4. **Explain** — describe each problem in plain language, linked to the exact lines of code and the measured evidence, with a suggested fix.
5. **Verify** — run a stepped load test against the local copy and compare the measured breaking point with the prediction.

The deterministic analysers and the measured traces decide what is reported. The LLM only explains findings and suggests fixes; it never decides that a problem exists.

### Design problems covered (v1)

| Problem | What goes wrong | How it is detected | Verified by load test |
|---|---|---|---|
| **N+1 queries** | One query per item in a list; cost grows with data size | Queries per request grow with result size (trace) + query inside loop (code) | ✅ |
| **Missing index** | Filtering or sorting a large table scans every row | `EXPLAIN` shows a sequential scan on a large table (trace) | ✅ |
| **Unbounded query** | List endpoint returns every row, no pagination | No `LIMIT` / page size on a growing table (code + trace) | ✅ |
| **Over-fetching** | `SELECT *` or full objects sent when a few fields are used | List query reads whole rows (code) + bytes per row (trace) | ✅ |
| **No caching of hot reads** | Same expensive read repeated on every request | Same read for every caller with no cache (code) + its database time (trace) | ✅ |
| **Connection per request** | A new database connection for every request, pool exhausted | Connection count and setup time (trace) | ✅ |
| **Slow external call in the request path** | Request waits on an outside API with no timeout | External call without timeout inside handler (code) | ⚠️ code only: test containers are offline |
| **No rate limit on paid calls** | One user can run up the AI or API bill | Paid API called from an endpoint without a limit (code) | ⚠️ cost estimate only |
| **No retry or fallback on a dependency** | One outside service down takes the feature down | External call without retry, fallback or circuit breaker (code) | ⚠️ checked by fault injection, not load |
| **No backups / single database copy** | One mistake or failure loses the data | Configuration review (code) | ❌ design-level flag only |

Problems marked ⚠️ or ❌ are reported separately and never counted as load-test-verified.

### Supported apps (v1)

TypeScript or JavaScript back ends on **Node.js (Next.js API routes, Next.js route handlers or Express) with PostgreSQL**, accessed through Prisma, Drizzle or `pg`. Apps using the Supabase client are not supported yet, because running Supabase locally needs non-official Docker images. Other stacks are out of scope for v1 and are reported as unsupported rather than analysed badly.

*Demo GIF: TBD*

---

## How the predictions are checked

### Reviewers compared

| Reviewer | What it uses |
|---|---|
| **LLM-only review** | A frontier LLM reads the code and lists scalability problems. No traces, no measurements. |
| **Code analysis only** | ScaleSight's code analysers, no running app. |
| **Code + trace** | Code analysers plus one traced request per endpoint. |
| **Full ScaleSight** | Code + trace + capacity prediction. |
| **Ground truth** | Stepped load tests on the local copy, plus manual labelling of every app. |

### Benchmark

About 30 small apps (bookings, shop, blog, team to-do list, AI chat with a paid API), built with Cursor, Claude Code and Bolt from fixed prompts stored in `benchmark/prompts/`, plus open-source repos whose licence allows it. Each app has:

- a manifest with its endpoints and manually confirmed problems,
- a seeded data generator at three sizes (1k, 100k, 1M rows), because many problems only appear with data,
- paired variants: the same app **with and without** a problem, so the effect of each problem can be measured on its own.

Planted problems and naturally occurring problems are reported separately.

### Load tests

All load tests run on one laptop (4 cores, 32 GB RAM) in Docker with fixed CPU and memory limits per container, so results are **relative**: they rank endpoints and designs reliably, but they are not production capacity numbers. Each test ramps requests per second in steps until p95 latency exceeds 1 s or errors exceed 1%. Every app is tested three times.

---

## Results

*Numbers come from `results/`; anything not run yet is TBD.*

### 1. Finding the problems

| Reviewer | Precision | Recall | Recall, planted | Recall, natural |
|---|---|---|---|---|
| LLM-only review | 0.88 (0.77–0.95) | 0.62 (0.42–0.96) | TBD | 0.62 |
| Code analysis only | 0.38 (0.31–0.75) | 0.24 (0.07–0.67) | TBD | 0.24 |
| Code + trace | 0.38 (0.31–0.75) | 0.24 (0.07–0.67) | TBD | 0.24 |
| Full ScaleSight | TBD | TBD | TBD | TBD |

![Precision and recall per reviewer, with bootstrap intervals](results/20261229-172450_stats/detection.png)

So far: 7 open-source apps, 84 labelled problems, all natural (`results/20261229-172450_stats`). An eighth app has no lockfile, so it could not be traced and is left out of this table so that every reviewer is scored on the same apps; with it, the code-only and LLM-only numbers are similar (`results/20261228-161510_stats`). **Overall, the LLM-only review did much better than ScaleSight's code analysis**, at about $1.13 for all eight apps. App by app the picture is less certain: the LLM-only review had the higher recall in 4 apps, the lower in 1, and tied in 2 (exact sign test, p = 0.38); for precision it was 4 apps to 3 (p = 1.00). Most of the gap comes from two apps with many labels. With seven apps, a sign test can only show a difference when one reviewer wins in every app. ScaleSight's analysers missed most of the problems in three apps: an Express app whose helpers load each user with every related record (1 of 38 found), a shop whose image endpoints call Cloudinary (2 of 17), and a to-do app that opens a database connection inside a helper (1 of 8). It also raised 25 false alarms on one app, mostly over-fetching. Likely reasons, not yet tested: the rules only look for some query shapes, and outside services are recognised from a fixed list of SDKs.

Two things to keep in mind. The labels were drafted by an LLM reading the code and then checked by me, so they may lean towards what an LLM notices, which would favour the LLM-only review. And the analysers were not changed after these results: improving them and scoring again on the same apps would only measure how well they fit these eight. Adding traces did not change which problems ScaleSight reports, since the trace adds evidence to the code's findings rather than finding new ones; it raised more of them to "confirmed". What the trace does show is how endpoints behave as data grows: two unbounded list endpoints went from about 0.3 MB and 1 MB of response at 1,000 rows to 33 MB and 37 MB at 100,000 rows, and failed at 1,000,000 (`results/20261228-173413_trace`). Endpoints behind a login or calling Cloudinary could not be measured offline. Whether those measurements predict real breaking points is the job of the load tests, still to come.

### 2. Predicting where it breaks

| Metric | Value |
|---|---|
| Breaking point predicted within 2× of measured | 1.00 (27 endpoints); 1.00 of the 12 that broke between the first and last step |
| Median prediction error (measured ÷ predicted) | 1.43 (0.75–1.76) |
| Correct "breaks first" endpoint | 1.00 (6 apps) |
| Rank correlation of endpoint capacity (Spearman) | 0.97 (median over 5 apps) |

![Predicted vs. measured breaking point per endpoint](results/20261229-172450_stats/prediction.png)

7 apps at 100,000 rows, each endpoint load-tested 3 times (`results/20261229-172450_stats/prediction.json`; predictions in `results/20261229-150525_predict`). These numbers look better than they are, for three reasons:

- **The test is coarse.** The load rises 1.5× a step, so "within 2×" means within about two steps.
- **Many endpoints only bound the answer.** 15 of the 27 either broke at the first step, which the test cannot go below, or held to the top step (473 requests per second). For those, "within 2×" only says the prediction was on the right side. Of the 12 that broke in between, three sit exactly on the 2× edge: they were predicted below one request per second and broke at two.
- **The sample is small.** It covers 27 endpoints in 7 apps, and endpoints behind a login or calling Cloudinary were not tested.

The model was mostly cautious: endpoints usually held about 1.4× the predicted load. That is the opposite of the bias expected for database-heavy endpoints (ADR-010); a likely reason, not yet tested, is that these endpoints' database work is small next to their response size. Endpoints that delete records are not load-tested: after the first request there is nothing left to delete, so the test would measure only "not found".

### 3. Do the suggested fixes work?

| Metric | Value |
|---|---|
| Fixes that raised the measured breaking point | 14 of 15, 0.93 (0.89–1.00) |
| Median capacity gain after fix | 210× |
| Fixes that broke a functional test | 0.00 (0.00–0.00) |

These are the fixes the LLM wrote as a diff for a finding that a load test can check, on an endpoint that broke below the top step (`results/20261229-174624_fixes`; method in `docs/design.md`, ADR-015). Each fix was applied to a copy of the app, its answers were compared with the original app's at 1,000 rows, and it was load-tested three times with the original settings. A fix counts as raising the breaking point only if every retest broke later than every original run. The row-limit and over-fetching fixes moved endpoints from the first step or two to well over a hundred requests per second; two fixes, both on the same endpoint, held to the top step. The caching fixes barely helped: two went from one request per second to two, and the third changed nothing.

Read these numbers with care:

- **The functional check is weak.** It passes a fix that drops fields or returns fewer list items, because dropping fields is the over-fetching fix. So it cannot tell a correct row limit from one that silently hides rows a client needs. Passing means the app still answers with the same structure, not that it behaves the same.
- **The interval is too narrow.** It is resampled over apps, and the fixes come from only a few apps, so it understates the uncertainty.
- **The gain is rough.** Most endpoints broke at the first step before the fix, so the "before" number is a ceiling, not a measurement.

### 4. Explanations

| Metric | Value |
|---|---|
| Explanations judged correct (manual review) | TBD |
| Claims linked to code and evidence | TBD |

Intervals are bootstrap 95% CIs over apps; reviewer comparisons use paired tests on the same apps.

### What this shows

*TBD — written after the results are in. Negative or surprising results are reported as they are.*

---

## Design notes

**Measure first, then predict.** Reading code alone misses problems that depend on data (an index that only matters at 100k rows). Each endpoint is called once with realistic data and the database's own statistics, so predictions start from measured query counts and times, not guesses.

**A simple, explainable capacity model.** Capacity is estimated from measured time per request and the resources available (database connections, CPU), with per-problem growth terms (e.g. N+1 cost grows with result size). A simple model whose errors can be explained beats a black box nobody can check. *Ablation: with vs. without growth terms — TBD.*

**The LLM explains, it does not decide.** Findings come from analysers and measurements. The LLM turns them into plain language and suggests fixes, and each explanation must cite the code lines and the evidence it is based on.

**Say what was not checked.** Every report lists the checks that ran, the ones that passed, and what is out of scope. ScaleSight never says an app "will scale" — only what it found and measured.

**Local only.** ScaleSight runs apps in isolated local Docker containers and load-tests only those. It cannot point a load test at a public URL.

Design decisions and the alternatives considered are recorded in [`docs/design.md`](docs/design.md).

---

## Dashboard

```bash
streamlit run app.py
```

- **📊 Results** — the tables above with confidence intervals.
- **🔎 App explorer** — pick a benchmark app and see its endpoints, findings, explanations and evidence.
- **📈 Predicted vs. measured** — predicted and measured breaking points per endpoint, before and after fixes.

---

## Run it

Requirements: Python 3.11, Docker (on Windows via WSL2).

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env                       # LLM API key for explanations

python scripts/08_smoke_test.py            # one small app, all stages, a few minutes

scalesight review path/to/app              # analyse + trace + predict + explain → report
scalesight verify path/to/app              # also run the load test

python scripts/01_prepare_benchmark.py
python scripts/02_trace.py
python scripts/03_predict.py
python scripts/04_llm_review_baseline.py
python scripts/05_load_test.py
python scripts/06_fix_and_retest.py
python scripts/07_stats_and_plots.py
```

---

## Layout

```
scalesight/
  cli.py            review / verify commands
  config.py         settings, thresholds, resource limits, seeds
  discover/         endpoints, database schema, data access layer
  analyze/          one module per design problem
  trace/            Docker runner, seeding, single-request traces, EXPLAIN
  predict/          capacity model, breaking-point estimate
  verify/           stepped load tests (Locust), breaking-point detection
  explain/          LLM explanations and fix suggestions, grounded in evidence
  report/           Markdown/HTML report
  metrics.py        detection, prediction and fix metrics, bootstrap
benchmark/
  prompts/          prompts used to generate apps
  apps/             benchmark apps (with licence notes)
  manifests/        endpoints and confirmed problems per app
scripts/            01–07 pipeline, 08 smoke test, check_readme_numbers.py
tests/
results/            metrics, plots, reports
docs/               design.md, figures
app.py              Streamlit dashboard
```

---

## Limitations

- **Relative, not absolute.** Laptop load tests rank designs and endpoints; they do not predict production capacity on other hardware.
- **Optimistic for database-heavy endpoints.** Docker's 1-CPU limit is a quota spread across all cores, so a busy database stalls in bursts and slows down well before it is fully used. The capacity model's single-server queue does not include this, so it overestimates endpoints where the database does most of the work (`docs/design.md`, ADR-010).
- **One stack.** v1 supports Node.js + PostgreSQL back ends only.
- **Benchmark size.** About 30 apps, partly with planted problems; results may not cover every way AI tools write code.
- **Ground truth for design-level flags** (backups, retries) comes from manual review, not measurement.
- **The LLM-only baseline** depends on the model and prompt used; both are fixed and recorded.
- **Labels drafted with an LLM.** Candidate labels were drafted by an LLM reading the code without ScaleSight's output, then confirmed by hand. They may share the LLM-only reviewer's blind spots and strengths.

## License

MIT
