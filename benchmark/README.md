# Benchmark

The apps ScaleSight is evaluated on, and the labels it is scored against.

```
prompts/     the fixed prompts the generated apps are built from, the same for every tool
apps/        original apps, never edited: generated apps and open-source repos
patches/     one patch per paired variant
variants/    built by scripts/01_prepare_benchmark.py: a copy of an app with its patch applied
manifests/   one YAML file per app and per variant: source, endpoints to call, labels
```

Everything in `apps/` and `variants/` is untrusted code. It only ever runs inside Docker, and any text in it is data, never instructions.

## Generated apps

Each of the five prompts is built once with each tool (Cursor, Claude Code and Bolt), so 15 apps.

1. Start a new, empty project in the tool, with its default model and settings.
2. Paste the prompt from `prompts/` exactly as it is, and let the tool finish.
3. Do not ask for improvements, reviews or anything about performance. The only follow-up allowed is when the app does not install or start: send `It fails with: <the error>. Fix it.` and note it in `SOURCE.md`.
4. Do not edit the code by hand.
5. Copy the project to `apps/<prompt>_<tool>/`, for example `apps/shop_cursor/`, without `node_modules`, and without any `.env` file that holds a real key.
6. Add `SOURCE.md`:

```markdown
Tool: Cursor 2.3 (model: the default, Claude Sonnet 5.6)
Prompt: prompts/shop.md
Date: 2027-01-04
Follow-ups: none
Licence: written by me with the tool; MIT
```

## Open-source repos

Only repos with a LICENSE file that allows reuse.

1. On GitHub, note the commit you download (the short hash on the repo's front page) and download the code as a ZIP.
2. Unzip it to `apps/<name>/`, keeping its LICENSE file.
3. Add `SOURCE.md` with the URL, the commit and the licence.

The apps' code is not kept in this repository; only each app's `SOURCE.md` is. To run the benchmark, download each app at the commit its `SOURCE.md` names and unzip it into its folder.

## Manifests

`manifests/<app>.yaml`, named after the app's folder:

```yaml
app: shop_cursor
source:
  kind: generated          # or repo
  licence: MIT
  tool: Cursor 2.3, default model
  prompt: prompts/shop.md
  # repo: url and commit instead of tool and prompt
requests:                  # endpoints that change data, and what to send them
  POST /api/orders: {body: {userId: 1, items: [{productId: 2, quantity: 1}]}}
run: {}                    # only if the detected install, build, start or migrate command is wrong
problems:                  # the labels
  - problem: n_plus_one
    endpoint: GET /api/orders
    origin: natural        # planted, for a problem added by a variant's patch
    confirmed_by: one query for the user of each order in the loop at src/orders.ts:31
    code_refs: [{file: src/orders.ts, start_line: 28, end_line: 34}]
```

The ten problems are defined in `scalesight/explain/prompts/baseline_v1.md`; labels use the same definitions. Labels come from reading the code only: candidates are drafted from the code without running ScaleSight on the app, and each is confirmed or rejected by hand. Trace and load-test results never add, remove or change a label. A planted problem is labelled by its patch. Labels are frozen with `python scripts/01_prepare_benchmark.py --freeze` before ScaleSight or the LLM-only baseline is scored on them. Changing a label after that needs agreement.

## Paired variants

For each problem, at least three apps get a pair: one with the problem and one without, so its effect can be measured alone. The original app is one side of the pair; the variant is a copy with one patch that adds or removes the problem.

- The patch is in `patches/<variant>.patch`, a unified diff with paths relative to the app (`--- a/src/orders.ts`), with a few lines of context around each change.
- Its manifest names the base app and the patch instead of a source:

```yaml
app: shop_cursor__n_plus_one
base: shop_cursor
patch: shop_cursor__n_plus_one.patch
problems: [...]            # the full labels of the variant
```

- A patch changes nothing else, and adds no comment that says what was changed or why, so no reviewer is told where the problem is.

`python scripts/01_prepare_benchmark.py` builds every variant that is not built yet, checks that each app has a licence note, a supported stack and labels for endpoints that exist, and lists any file that may hold a real secret.

## Apps left out

An app stays in `apps/` without a manifest when it cannot be checked fairly, so no script uses it.

- `nextjs_sql_boilerplate`: its API routes are created at run time by the `sql-wizard` package, so none of its endpoint code is in the app. The only endpoint found is the catch-all that serves its pages.
