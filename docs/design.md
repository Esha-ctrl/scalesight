# Design decisions

## ADR-001: Supabase client out of scope for v1

**Decision.** Apps that reach the database through the Supabase JS client are reported as unsupported in v1.

**Alternatives considered.** Run Supabase locally with its own Docker images (PostgREST, GoTrue, Kong and others); or point apps at a hosted Supabase project.

**Reason.** The Supabase client talks to Supabase's API services, not to Postgres directly. Running them locally needs non-official images, which the Docker rules exclude, and a hosted project would mean load-testing a public service. Every Supabase candidate checked during benchmark selection (Dec 2026) needed a hosted project.

**At 100× scale.** With many Supabase apps in scope, pin and review Supabase's self-hosting images and add them to the allowed image list.

## ADR-002: Next.js route handlers supported alongside API routes

**Decision.** Endpoints are discovered from both `pages/api` (API routes) and `app/**/route.ts` (route handlers, wherever they sit under `app/`). Server actions stay out of scope.

**Alternatives considered.** Support `pages/api` only.

**Reason.** Current AI tools generate App Router route handlers by default, so excluding them would mark much of the benchmark unsupported. Both are plain HTTP endpoints that a load test can call; server actions are not addressed by a stable URL.

**At 100× scale.** Add server actions if the benchmark shows many apps rely on them.

## ADR-003: Code-only findings are never "confirmed"

**Decision.** Analysers that read only code report `likely` or `possible`; `confirmed` is reserved for findings backed by a trace. Rules:
- N+1: `likely` when the handler also reads a list outside the loop (the loop most likely walks it), otherwise `possible`.
- Missing index: `likely` when a filter uses columns no index or primary key starts with; `possible` for a sort-only query on an unindexed column, only when the query returns its first N rows (a query returning every row reads the whole table with or without an index).
- Unbounded query: `likely` for a list read with no limit and no filter; `possible` when filtered by a non-unique column. Reads filtered on a full unique key are skipped.

**Alternatives considered.** A single confidence level for all code findings; or scoring by table size guessed from names.

**Reason.** Whether these patterns hurt depends on data size, which only the trace measures. Keeping code-only findings below `confirmed` lets the evaluation compare code-only and code + trace honestly.

**At 100× scale.** Learn the thresholds from labelled benchmark results instead of fixing them by hand.

## ADR-004: Prisma's engine download allowed inside image builds only

**Decision.** When an app's Docker image is built, `npm ci` may reach the npm registry and Prisma's engine server (`binaries.prisma.sh`). Nothing on the host reaches either, and the containers that run the app and database have no internet access.

**Alternatives considered.** Trace Prisma apps only with code analysis; vendor engine binaries by hand.

**Reason.** Prisma's own install step downloads its engines from that server, and most benchmark candidates use Prisma. Limiting the exception to the build keeps untrusted app code offline while it runs.

**At 100× scale.** Mirror the npm packages and engine binaries once into a local cache and build fully offline.

## ADR-005: The app's own tooling creates the tables

**Decision.** Before seeding, tables are created with the app's own schema tool: `prisma migrate deploy` (or `prisma db push` without migrations), `drizzle-kit push`, or its SQL migration files in order.

**Alternatives considered.** Generate `CREATE TABLE` statements from ScaleSight's discovered schema.

**Reason.** The trace should measure the app as it really is. If discovery misread an index, a schema generated from discovery would repeat the mistake instead of exposing it.

**At 100× scale.** Unchanged.

## ADR-006: A small proxy is the only way in

**Decision.** The app and database share an internal Docker network with no internet. A third container (official `node` image, a ten-line TCP forwarder written by ScaleSight) sits on that network and on an edge network, and publishes the only port, on `127.0.0.1`.

**Alternatives considered.** Publish the app's port directly; run the tracer and load generator inside the internal network.

**Reason.** Docker cannot publish a port from a container that is only on an internal network, and attaching the app to a normal network would give untrusted code internet access. The proxy adds a small, constant delay to every request, which does not change how endpoints rank.

**At 100× scale.** Run the load generator inside the internal network and drop the proxy.

## ADR-007: One untimed warm-up call before each traced call

**Decision.** Each endpoint is called once untimed, then once with statistics reset and timing on; only the second call is recorded.

**Alternatives considered.** Record the very first call; record the median of several.

**Reason.** The first call after start pays for route compilation, connection setup and cold caches, which say nothing about the design. One recorded call per data size keeps tracing cheap; repeated measurements belong to the load test.

**At 100× scale.** Unchanged.

## ADR-008: Every table gets the same number of rows

**Decision.** At each data size (1k, 100k, 1M) every table is seeded with that many rows. Values in key and unique columns follow the row number; foreign keys point at random existing parents unless they must be unique.

**Alternatives considered.** Per-table counts from the manifest; realistic ratios such as ten orders per user.

**Reason.** One number per size is simple to explain and makes growth comparable across apps. Uniform random parents give about one child per parent, so per-parent lists stay small; this understates problems that need long per-parent lists, a known limitation.

**At 100× scale.** Let manifests set per-table counts and skewed distributions.

## ADR-009: The load generator runs on the host, in its own process

**Decision.** Locust runs on the host in a child process and sends requests to the app through the run's one published port on `127.0.0.1`. Each simulated user sends one request per second, so the number of users is the offered rate. Steps go 1, 2, 3, 5, 8 … rps (×1.5, rounded up) up to 473; each step settles for 5 s and is then measured for 60 s. The endpoint breaks at the first step with p95 over 1 s or more than 1% errors. A step that sends under 80% of its target while latency is healthy is marked as limited by the generator, and the test ends without a breaking point.

**Alternatives considered.** A load-generator container on the run's networks; open-loop arrival rates.

**Reason.** The localhost guard in `verify/loadtest.py` can check every target before any request is sent, and no extra container needs network access to the app. Locust is single-process, so it uses about one core, close to the configured 1 CPU, but that is not enforced. It runs in a child process because it patches the standard library on import, which must not touch the process that drives Docker. One user per request per second is a closed model: once responses take over a second, users fall behind, which is also where the p95 limit is crossed.

**At 100× scale.** A load-generator container with enforced limits inside the run's internal network, and open-loop arrival rates.

## ADR-010: CPU per request is measured under load

**Decision.** After the one-at-a-time measurement, each endpoint is held at a steady rate for 20 s (after Locust's 5 s settle), and the capacity model uses the CPU per request from that hold. The rate is where the one-at-a-time numbers say the busiest container would be 40% busy, capped at 100 rps. Endpoints that would break under 2 rps are not held, because at that rate requests barely overlap. Each container's idle CPU, measured for 10 s just before, is subtracted. A hold with more than 1% errors is not used.

**Alternatives considered.** Keep the one-at-a-time measurement; fit a factor for how early a database saturates; give the database a pinned core instead of a CPU quota.

**Reason.** The first predicted-vs-measured comparison overestimated both database-bound endpoints about three times (221 vs. 62 rps and 178 vs. 62 rps). Holding them at a steady rate, with idle CPU subtracted, showed the database spending 6–8 ms of CPU per request against 4–5 ms one at a time: the app's ~9 pooled connections scan the same table at once, which a sequential measurement never sees. (A first experiment without the idle subtraction put it at 9–18 ms; background work after seeding inflated that.) Light endpoints went the other way: one at a time, each request opened a new connection, while Locust reuses them, so the proxy's cost per request fell from about 1 ms to 0.2 ms. A fitted factor would tune the model to the same apps it is tested on. The 40% rule was fixed before the new runs, from the model's own numbers, not from the load-test results.

**Known gap.** Docker's 1-CPU limit is a quota across all cores: with many database processes running at once the quota runs out early in each 100 ms period and the container stalls for the rest of it. In the same experiment p95 rose steeply from about 50% busy, which a single-server queue does not predict. This change does not model that, and after it the two database-bound endpoints are still predicted 2.0× and 2.6× too high (123 and 160 rps against 62).

**At 100× scale.** Measure at two or three rates and model how CPU per request grows with concurrency.

## ADR-011: Rules for the seven design analysers

**Decision.** Discovery follows each handler into the app's own functions, as it does for queries, and also records outside calls, database clients created and signs of caching. The analysers use these facts as follows.

- **Over-fetching** (possible): a list query reads whole rows (`findMany` without `select`, `db.select()` with no columns, `SELECT *`). A filter on a unique key means one row and is skipped. The trace adds bytes per row but never confirms, because which fields the client uses is not visible from the back end.
- **No caching** (possible): a GET endpoint with no path parameters runs a read with no filter, so every caller gets the same answer, and nothing on its path caches: no cache package, no object named `cache`, no `unstable_cache`, no `Cache-Control` header and no `revalidate` export. Confirmed when the trace shows at least 10 ms of database time per request at the largest size: at that cost one database CPU serves about 100 requests per second, within what the load tests reach.
- **Connection per request** (likely): `new Pool()`, `new Client()` or `new PrismaClient()` on the handler's path, unless the result is kept for reuse (`pool ??= new Pool()`, an assignment, `x || new PrismaClient()`). Confirmed when the traced call, which follows a warm-up call, opens a database connection.
- **Slow external call** (likely): `fetch`, axios, got, ky or a paid SDK call with no timeout or abort signal on the call or its client.
- **No rate limit** (likely; possible if a rate-limit package is installed): a paid API on the handler's path. Paid means a known SDK (OpenAI, Anthropic, Gemini, Mistral, Groq, Cohere, Replicate, the Vercel AI SDK, Twilio, SendGrid, Resend) or `fetch` to their API hosts.
- **No retry** (possible): an outside call with no retry (the SDK's own retries, a retry helper such as `p-retry`, a loop around a `try`, or `axios-retry` for axios) and no fallback (`try`/`catch` or `.catch()`).
- **No backups** (possible, whole app): no dump tool in scripts, compose files or CI, and no managed database host in an env template. Only templates such as `.env.example` are read, never `.env`.

**Alternatives considered.** Trace evidence for outside calls through stub services; checking how the frontend uses each field; scanning every request for repeated identical queries.

**Reason.** Running containers have no network and outside services are not stubbed, so the three outside-call problems are checked from the code only and are not counted as load-verified. The rules are simple on purpose: each one can be explained in a sentence and tested on a small example. Known gaps: any loop around a `try` counts as a retry, even a loop over items; a rate-limit package is not checked to cover the route; caching is judged by signs, not by whether the cache is ever hit.

**At 100× scale.** Follow calls into packages, recognise more SDKs from a maintained list, and stub outside services so the wait and the failure can be measured.

## ADR-012: LLM explanations are grounded, cached and use no temperature setting

**Decision.** Each finding is explained by one call to Claude Opus 5.5 (`claude-opus-5-5`, set in `.env` with the key), at effort `medium`, with a structured output: explanation sentences, impact sentences and a fix diff. Only the finding, its code lines (three lines either side) and its evidence are sent, with the endpoint's predicted and measured breaking point added when known. Secrets are redacted first: known key formats, credentials in connection strings, quoted values of names such as `apiKey` or `password`, and every value in the app's `.env` files. Every sentence must cite a code line or evidence field that was sent, where the finding's own problem, confidence and source count as evidence fields (they are sent beside it; agreed 2026-12-27 after the first run showed sentences citing them); any that does not, or cites one that was not, is listed as ungrounded and shown with a warning. Answers are cached on disk under `data/llm_cache/`, keyed by model, prompt and request. The cost is estimated with the free token-counting endpoint before anything is spent, and a run over $2 stops unless confirmed.

**Alternatives considered.** Temperature 0, as first planned; free-text answers checked afterwards; letting the API fall back to another model when a request is refused.

**Reason.** Current models reject a temperature setting, so the same request can be worded differently on a new call; caching every answer makes reruns return exactly the same text, which is what the evaluation needs. Building the explanation from cited sentences makes the grounding check exact rather than a guess about which parts of free text are claims. The model is fixed for the whole study and recorded with every explanation, so a refused request is reported as not explained rather than answered by a different model. The prompt version is part of every record; changing the prompt means a new version file.

**At 100× scale.** Use the Message Batches API at half the price, and cache the shared system prompt.

## ADR-013: Benchmark manifests, paired variants and the LLM-only baseline

**Decision.** Each benchmark app has a YAML manifest checked by a pydantic model: where it came from, the requests to send to endpoints that change data, and its labels (problem, endpoint, planted or natural, how it was confirmed). A paired variant is a manifest that names a base app and a patch; it is built once as a copy in `benchmark/variants`, so the original is never changed, and a patch that does not apply leaves no copy behind. Labels come from manual review only: candidates are drafted from reading the code against the written definitions, without running ScaleSight on that app, and the person confirms or rejects each; planted problems are labelled by their patch. Load tests check predictions but never change a label (agreed 2026-12-27). Labels are frozen by recording a hash of all of them; scoring refuses to run if the labels are not frozen or have changed since. Generated apps come from five fixed prompts that describe the product and the stack and nothing about performance; they ask for no login, so every endpoint can be called by the tracer, and spread the stacks over Next.js route handlers, Next.js API routes and Express with Prisma, Drizzle and `pg`. The LLM-only baseline gets the app's whole back-end code with numbered lines and secrets redacted, the same ten problem definitions the labels use, and the list of the app's endpoints, and must name each problem's endpoint from that list.

**Alternatives considered.** Labels kept in a spreadsheet; variants as full hand-made copies; letting the baseline name endpoints freely and matching them afterwards.

**Reason.** One file per app keeps the labels next to what is needed to run it, and the hash makes "frozen before results" checkable instead of a promise. Patches keep each variant's difference small and reviewable. Labelling from trace measurements would score ScaleSight partly against its own evidence, so measurements stay out of the labels. Giving the baseline the endpoint list means both reviewers are scored on the same names; it also gives the baseline the result of ScaleSight's discovery, which can only help it, so the comparison does not favour ScaleSight.

**At 100× scale.** Generate the variants' patches from templates per problem and stack, and have two people label each app independently, reporting their agreement.

## ADR-014: Running downloaded apps as they are

**Decision.** A downloaded app is installed only from its own lockfile. An app without one (`prisma_express`) is scored on detection but not traced. Yarn and pnpm apps install from the npm registry (`--registry https://registry.npmjs.org`, with Corepack fetching its package managers from the same place). Native modules that would download prebuilt binaries from GitHub, such as `bcrypt`, are compiled from source against the Node headers already in the image. When an app's own scripts depend on files left out of the image (`.env`, `.git`), the manifest's `run` section gives the plain command, plus any settings the app needs to start, using throwaway test values. Settings and run commands never change labels.

**Alternatives considered.** Generating a lockfile inside a container; leaving every yarn app out; allowing GitHub downloads during builds.

**Reason.** A generated lockfile would pick versions the authors never ran, so the traced app would not be the reviewed app. Pointing yarn at the npm registry keeps the one allowed package source. Building from source needs no new network access.

**At 100× scale.** Detect the common cases (husky `prepare` scripts, dotenv wrappers) automatically instead of writing them per app.

## ADR-015: Checking the suggested fixes

**Decision.** A suggested fix is retested only when a load test can show its effect: the finding is verifiable by load and its endpoint broke below the top step in the original load test. Each fix goes alone into its own copy (`benchmark/variants/<app>__fix_<n>`), so its effect is measured without the others. The diff is applied with `git apply`, with whitespace ignored when matching it to the file, because the LLM cannot see whitespace such as a missing newline at the end of a file; every other character must match. A fix that does not apply, or whose copy does not start, counts as a fix that did not work. The functional check sends every endpoint one request at 1,000 rows, to the original and to the copy. An answer passes if it has the same status and keeps the original's JSON structure. Fields may be dropped, because that is what a fix for over-fetching does, but none may be added, renamed or retyped, and a list that had items may not come back empty. A fix that passes is load-tested with the original test's size, steps and repeats. It counts as raising the breaking point only if every retest broke later than every original run, that is, beyond the run-to-run spread.

**Alternatives considered.** Applying all of an endpoint's fixes together; a stricter check requiring exactly the same structure; the check at 100,000 rows; letting the LLM fix diffs that do not apply.

**Reason.** Applying fixes together would hide which one helped. A check requiring the same structure would fail every over-fetching fix by definition. At 100,000 rows some original answers are 30–140 MB, too large to compare whole. Letting the LLM repair its own diffs would test a second attempt, not the fix the report shows.

**At 100× scale.** Run the app's own test suite as the functional check where it has one, and retest fixes in parallel on separate machines.
