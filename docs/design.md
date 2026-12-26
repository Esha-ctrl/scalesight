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
