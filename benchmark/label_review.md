# Label review, first 8 apps

Candidates drafted by reading each app's code against the ten definitions in `scalesight/explain/prompts/baseline_v1.md`, without running ScaleSight on the apps. Each line gives the code that shows the problem. Mark any line you reject; everything not rejected becomes a label. A few candidates depended on a rule (R1–R6) that applies across apps; the rules were decided on 2026-12-28 and are listed at the end. The manifests in `manifests/` hold every candidate below, 92 labels in all, and are not frozen until this sheet is confirmed.

## Clear candidates

### prisma_express (Express + Prisma)
1. unbounded_query, `GET /users`: `prisma.user.findMany()` with no limit (src/index.ts:95).
2. unbounded_query, `GET /user/{id}/drafts`: drafts of an author with no limit (src/index.ts:102-107).
3. unbounded_query, `GET /feed`: `take: Number(take) || undefined`, so no limit unless the caller sends one (src/index.ts:139).
4. missing_index, `GET /user/{id}/drafts`: filters on `Post.authorId` and `published`, neither indexed (src/index.ts:103-106; prisma/schema.prisma:17-27).
5. missing_index, `GET /feed`: filters on `published`, sorts on `updatedAt`, neither indexed; the optional search is `contains` (src/index.ts:134-143).
6. over_fetching, `GET /feed`: whole posts plus the whole author with `include: { author: true }` (src/index.ts:133-138).
7. no_backup, `(whole app)`.

### todo_backend_ts (Express + pg)
8–13. connection_per_request on `GET /`, `GET /{id}`, `POST /`, `PATCH /{id}`, `DELETE /`, `DELETE /{id}`: every query creates `new Client(...)` and never closes it (src/backend.ts:11-32).
14. unbounded_query, `GET /`: `SELECT * FROM todos` with no limit (src/backend.ts:36).
15. no_backup, `(whole app)`.

### demotivator_api (Express + Drizzle)
16. no_backup, `(whole app)`. Its list endpoint is paginated with a capped limit and sorted by the primary key. Under R6 it also has a no_cache label on `GET /quotes`, for the uncached `count(*)` on every request (src/models/quotesModel.ts:65-79).

### next_prisma_pg (Next.js pages API + Prisma)
17. unbounded_query, `ANY /api/post/draft`: every draft, no limit (src/utils/post/backend/index.ts:36-40).
18. unbounded_query, `ANY /api/post/published`: every published post, no limit (src/utils/post/backend/index.ts:45-49).
19. no_backup, `(whole app)`.

### prisma_next_ts (Next.js pages API + Prisma)
20. unbounded_query, `GET /api/v1/users`: `prisma.user.findMany()` with no limit (src/controllers/users/list.ts:11).
21. no_backup, `(whole app)`.

### prisma_pg_nextjs (Next.js pages API + Prisma)
22–26. unbounded_query on `GET /api/brand`, `GET /api/category`, `GET /api/product`, `GET /api/sell`, `GET /api/user`: `findMany({})` with no limit (pages/api/<name>/index.ts).
27. over_fetching, `PUT /api/brand/{id}`: loads the brand with all its products only to read its id (pages/api/brand/[id].ts:31-39, 87-94).
28. over_fetching, `PUT /api/category/{id}`: same for categories (pages/api/category/[id].ts:32-40, 87-94).
29. over_fetching, `POST /api/login`: loads every session of the user, then uses only id, password, name and emailVerified (pages/api/login/index.ts:26-40).
30. missing_index, `POST /api/login`: those sessions are looked up by `Session.userId`, which has no index (db/migrations/20230401190950_/migration.sql:88-97).
31. no_backup, `(whole app)`.

### nxapi_shop (Next.js route handlers + Prisma)
32–35. missing_index on `GET /api/products`, `GET /api/products/{id}`, `PATCH /api/products/{id}`, `DELETE /api/products/{id}`: product images are loaded or deleted by `product_images.productId`, which has no index (prisma/schema.prisma:46-47).
36. missing_index, `GET /api/products/all/{term}`: case-insensitive `contains` on title and slug, which no index can serve (src/app/api/products/all/[term]/route.js:12-29).
37. unbounded_query, `GET /api/products/all/{term}`: every match, no limit (same lines).
38–42. slow_external_call on the five `/api/files/product…` endpoints: Cloudinary calls (and a `fetch` of the image) with no timeout.
43–47. no_retry on the same five endpoints: one Cloudinary call, no retry and no fallback.
48. no_backup, `(whole app)`.

### realworld_express_prisma (Express + Prisma)
49. missing_index, `GET /api/articles`: filters on `authorUsername`, sorts on `updatedAt`, neither indexed (src/utils/db/article/articleListPrisma.ts:10-24).
50. missing_index, `GET /api/articles/{slug}/comments`: `Comment.articleSlug` has no index (src/utils/db/comment/commentsGetPrisma.ts:5-12).
51. missing_index, `GET /api/profiles/{username}`: the profile loads the user's articles by `Article.authorUsername`, which has no index (src/utils/db/user/userGetPrisma.ts:5-13).
52. unbounded_query, `GET /api/tags`: every tag, no limit (src/controllers/tagsController/getTags.ts:13).
53. unbounded_query, `GET /api/articles/{slug}/comments`: every comment of the article, no limit.
54. over_fetching on 16 endpoints (every endpoint that loads the current or target user, plus login): the user is loaded with all follows, followers, authored articles (with bodies) and favourites, and most of it is never used (src/utils/db/user/userGetPrisma.ts:5-13, userGetEmailPrisma.ts:5-13).
55. over_fetching on 7 endpoints that return articles or comments: every follower of each author is loaded as a whole user row, to work out one `following` flag (e.g. articleListPrisma.ts:20, articleGetPrisma.ts:7).
56. no_backup, `(whole app)`.

## Rules (decided 2026-12-28)

Kept: R2, R3 and R6. Left out: R1, R4 and R5. Under R3, every related list loaded with no limit is also an unbounded_query label, which adds one to each endpoint in 54 and 55.


- **R1. An index on a yes/no column.** `published` is filtered with no index (next_prisma_pg draft and published lists). With only two values, the database may scan the table even with an index. Candidates: missing_index on `ANY /api/post/draft` and `ANY /api/post/published`.
- **R2. Deletes slowed by unindexed foreign keys.** Deleting a row makes the database find the rows that point to it; without an index on that column it scans the table. It is not a query in the code. Candidates: missing_index on `DELETE /api/user/{id}` and `DELETE /api/login/{id}` (prisma_pg_nextjs), `DELETE /api/articles/{slug}` (realworld).
- **R3. A related list loaded with no limit.** For example, a brand with all its products: as unbounded_query, as over_fetching, or both. Candidates: `GET /api/brand/{id}` and `GET /api/category/{id}` (prisma_pg_nextjs); the relation loads in 54 and 55 (realworld).
- **R4. A query per item of the request, not of an earlier result.** One tag upsert per tag sent (`POST /api/articles`, realworld). The definition says "each item of an earlier result", so this does not fit as written.
- **R5. Pagination with no upper limit.** `?limit=1000000` returns everything (`GET /api/products` in nxapi_shop, `GET /api/articles` in realworld). Not labelled so far.
- **R6. Counting the whole table on every list request.** `GET /quotes` (demotivator_api) runs `count(*)` over the table for every request, uncached: no_cache or not.

## Left out on purpose

- Server-rendered pages that query the database (`/users`, `/batches` in prisma_next_ts): pages are not API endpoints, so out of scope for v1.
- `DELETE /` in todo_backend_ts returns every deleted row: deleting everything is what it is for.
- Over-fetching on narrow tables, where nearly every column is used.
- Cloudinary as no_rate_limit: it is billed by storage, not per call like an AI, SMS or email API.

## Endpoints that cannot be traced or load-tested

Not a labelling question, but it affects what can be measured later:
- **Login needed:** most of realworld's writes and its feed, and nxapi_shop's product writes. Login support is not part of ScaleSight, so these are checked from the code only.
- **Outside service:** nxapi_shop's five Cloudinary endpoints (containers are offline).
- **Running the apps:** prisma_express has no lockfile; demotivator_api and prisma_pg_nextjs have only `yarn.lock`; realworld needs `bcrypt`, which downloads a prebuilt binary from GitHub when installed. These need a decision before the apps can be traced.
