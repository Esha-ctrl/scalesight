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
- Missing index: `likely` when a filter uses columns no index or primary key starts with; `possible` for a sort-only query on an unindexed column.
- Unbounded query: `likely` for a list read with no limit and no filter; `possible` when filtered by a non-unique column. Reads filtered on a full unique key are skipped.

**Alternatives considered.** A single confidence level for all code findings; or scoring by table size guessed from names.

**Reason.** Whether these patterns hurt depends on data size, which only the trace measures. Keeping code-only findings below `confirmed` lets the evaluation compare code-only and code + trace honestly.

**At 100× scale.** Learn the thresholds from labelled benchmark results instead of fixing them by hand.
