# ScaleSight report: express_drizzle

Express with Drizzle, pg. Traced with 1,000, 100,000 rows per table.

This report lists design problems found in the code and measured in traces, and where each endpoint is predicted to slow down under load. It does not say whether the app will cope with real traffic.

## Findings, most serious first

| # | Problem | Endpoint | Confidence | Checked by | Predicted breaking point |
|---|---|---|---|---|---|
| 1 | Unbounded query | `GET /api/v1/users` | confirmed | code+trace | under 1 rps |
| 2 | No caching of a hot read | `GET /api/v1/users` | confirmed | code+trace | under 1 rps |
| 3 | Missing index | `GET /api/v1/users/{id}/posts` | confirmed | code+trace | 123 rps |
| 4 | Over-fetching | `GET /api/v1/users` | possible | code+trace | under 1 rps |
| 5 | Unbounded query | `GET /api/v1/users/{id}/posts` | possible | code+trace | 123 rps |
| 6 | Over-fetching | `GET /api/v1/users/{id}/posts` | possible | code+trace | 123 rps |
| 7 | Over-fetching | `GET /api/v1/posts` | possible | code+trace | 1389 rps |
| 8 | No caching of a hot read | `GET /api/v1/posts` | possible | code+trace | 1389 rps |
| 9 | No backups | `(whole app)` | possible | code (not load-tested) | - |

### 1. Unbounded query: `GET /api/v1/users`

**Confidence:** confirmed (code+trace).

**Code:** [src/controllers/users.ts:6](../../../tests/fixtures/express_drizzle/src/controllers/users.ts)

This endpoint loads every row of the users table in one query and sends all of them back in a single response, with no limit (a cap on how many rows are returned) and no paging (splitting results into smaller pages). As more users sign up, each request has to read, convert and send more data, so it gets slower and heavier with no upper bound. The measured response grew from about 117 KB with 1,000 users to about 12 MB with 100,000 users. With 100,000 rows per table, the app server itself was the bottleneck and could handle only about 2 requests per second before breaking. 
**Impact:** At around 100,000 users, every call to the users list downloads roughly 12 MB, so pages that show it will load slowly, especially on mobile connections. At that size, the endpoint started failing at about 2 requests per second (the predicted limit was 0.7), so just a few people opening the list at the same time could make it time out or stop responding. 
**Suggested fix** (not applied or tested):

```diff
--- a/src/controllers/users.ts
+++ b/src/controllers/users.ts
@@ -5,3 +5,5 @@
-export const list = async (_req: any, res: any) => {
-  res.json(await db.select().from(users));
+export const list = async (req: any, res: any) => {
+  const limit = Math.min(Math.max(Number(req.query?.limit) || 50, 1), 100);
+  const offset = Math.max(Number(req.query?.offset) || 0, 0);
+  res.json(await db.select().from(users).limit(limit).offset(offset));
 };
```

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "table": "users",
 "operation": "select",
 "filters": [],
 "trace": {
  "payload_bytes": {
   "1000": 116875,
   "100000": 11949054
  },
  "failed_at_sizes": []
 }
}
```

</details>

### 2. No caching of a hot read: `GET /api/v1/users`

**Confidence:** confirmed (code+trace).

**Code:** [src/controllers/users.ts:6](../../../tests/fixtures/express_drizzle/src/controllers/users.ts)

The users list endpoint loads every row of the users table from the database and sends it back on every single request, with no cache (a saved copy reused for a short time) in between. Because the same full query runs on each request, the work grows with both the number of users and the amount of traffic. The measured database time for this query rose from 0.64 ms with 1,000 rows to 28.96 ms with 100,000 rows. The test found the app server, not the database, to be the bottleneck, which means turning all those rows into a response is costly too. 
**Impact:** With 100,000 rows per table, this endpoint stopped keeping up at about 2 requests per second in testing (predicted 0.7), so a handful of people opening the users page at once would see it slow down or fail. 
**Suggested fix** (not applied or tested):

```diff
--- a/src/controllers/users.ts
+++ b/src/controllers/users.ts
@@ -3,7 +3,13 @@
 import { posts, users } from "../db/schema";
 
+let usersCache: { data: unknown; expires: number } | null = null;
+const USERS_CACHE_TTL_MS = 30_000;
+
 export const list = async (_req: any, res: any) => {
-  res.json(await db.select().from(users));
+  if (!usersCache || usersCache.expires < Date.now()) {
+    usersCache = { data: await db.select().from(users), expires: Date.now() + USERS_CACHE_TTL_MS };
+  }
+  res.json(usersCache.data);
 };
 
 export async function show(req: any, res: any) {
```

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "reads": [
  "select users"
 ],
 "trace": {
  "db_ms": {
   "1000": 0.64,
   "100000": 28.96
  }
 }
}
```

</details>

### 3. Missing index: `GET /api/v1/users/{id}/posts`

**Confidence:** confirmed (code+trace).

**Code:** [src/controllers/users.ts:14-18](../../../tests/fixtures/express_drizzle/src/controllers/users.ts)

This endpoint fetches all posts by one author: it asks the database for every post whose author_id matches the user in the URL, then sorts them by creation date. The posts table has no index (a lookup structure, like a book's index) on author_id, only on id, slug and created_at, so the database has to read the whole table to find one author's posts. The trace confirms this full-table read (a 'sequential scan'): with 100,000 posts it checked every row and threw away 99,998 of them to return just 2. The wasted work grows with the table: at 1,000 posts it discarded 1,000 rows, and at 100,000 posts it discarded 99,998. 
**Impact:** With 100,000 posts, the database became the bottleneck and this endpoint broke at about 62 requests per second, so above that load users opening an author's posts would see slow pages or errors. Because each request reads the whole posts table, that limit will keep dropping as more posts are added. 
*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "table": "posts",
 "columns": [
  "author_id"
 ],
 "used_for": "filter",
 "operation": "select",
 "existing_keys": [
  [
   "id"
  ],
  [
   "slug"
  ],
  [
   "created_at"
  ]
 ],
 "trace": {
  "scans": {
   "1000": {
    "seq_scan": true,
    "index_scan": false,
    "rows_removed_by_filter": 1000.0
   },
   "100000": {
    "seq_scan": true,
    "index_scan": false,
    "rows_removed_by_filter": 99998.0
   }
  }
 }
}
```

</details>

### 4. Over-fetching: `GET /api/v1/users`

**Confidence:** possible (code+trace).

**Code:** [src/controllers/users.ts:6](../../../tests/fixtures/express_drizzle/src/controllers/users.ts)

This endpoint loads every row of the users table and sends all of it back in a single response, with no limit and no paging (returning results a page at a time). Because nothing caps the result, the response grows with every new user, so the server spends more time and memory building and sending it as the app grows. The trace shows the response growing from about 117 KB at 1,000 users to about 12 MB at 100,000 users, at roughly 117 to 119 bytes per user. 
**Impact:** With 100,000 users, this endpoint stopped keeping up at about 2 requests per second in testing (the prediction was 0.7), with the app server as the bottleneck, so even light traffic can make it slow or time out. Each visitor who loads this list would also download about 12 MB, which is slow on mobile connections. 
**Suggested fix** (not applied or tested):

```diff
--- a/src/controllers/users.ts
+++ b/src/controllers/users.ts
@@ -5,3 +5,5 @@
-export const list = async (_req: any, res: any) => {
-  res.json(await db.select().from(users));
+export const list = async (req: any, res: any) => {
+  const limit = Math.min(Math.max(Number(req.query?.limit) || 50, 1), 100);
+  const offset = Math.max(Number(req.query?.offset) || 0, 0);
+  res.json(await db.select().from(users).orderBy(users.id).limit(limit).offset(offset));
 };
```

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "table": "users",
 "columns": [
  "id",
  "email",
  "display_name"
 ],
 "operation": "select",
 "includes_relations": false,
 "trace": {
  "sizes": {
   "1000": {
    "payload_bytes": 116875,
    "rows": 1000,
    "bytes_per_row": 117
   },
   "100000": {
    "payload_bytes": 11949054,
    "rows": 100000,
    "bytes_per_row": 119
   }
  }
 }
}
```

</details>

### 5. Unbounded query: `GET /api/v1/users/{id}/posts`

**Confidence:** possible (code+trace).

**Code:** [src/controllers/users.ts:14-18](../../../tests/fixtures/express_drizzle/src/controllers/users.ts)

This endpoint loads every post written by one user from the posts table, sorted by creation date, and sends all of them back in a single response. There is no limit on how many rows come back, which makes this an 'unbounded query'. The more posts a user writes, the more work the database does and the bigger the response gets. In testing, the response grew from 2 bytes with 1,000 rows in the table to 349 bytes with 100,000 rows. The database was the bottleneck, meaning the part that ran out of capacity first. 
**Impact:** With 100,000 rows per table, this endpoint started failing at about 62 requests per second in measurement, below the predicted 123.3. Past that point, users loading someone's posts would see slow or failed pages. Users with many posts get ever larger responses, because every one of their posts is returned at once. 
**Suggested fix** (not applied or tested):

```diff
--- a/src/controllers/users.ts
+++ b/src/controllers/users.ts
@@ -13,8 +13,12 @@
 export async function postsOf(req: any, res: any) {
+  const limit = Math.min(Math.max(Number(req.query.limit) || 50, 1), 100);
+  const offset = Math.max(Number(req.query.offset) || 0, 0);
   const rows = await db
     .select()
     .from(posts)
     .where(eq(posts.authorId, Number(req.params.id)))
-    .orderBy(posts.createdAt);
+    .orderBy(posts.createdAt)
+    .limit(limit)
+    .offset(offset);
   res.json(rows);
 }
```

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "table": "posts",
 "operation": "select",
 "filters": [
  "author_id"
 ],
 "trace": {
  "payload_bytes": {
   "1000": 2,
   "100000": 349
  },
  "failed_at_sizes": []
 }
}
```

</details>

### 6. Over-fetching: `GET /api/v1/users/{id}/posts`

**Confidence:** possible (code+trace).

**Code:** [src/controllers/users.ts:14-18](../../../tests/fixtures/express_drizzle/src/controllers/users.ts)

This endpoint loads every column of each post written by one user, including the full post body, and sends all of it back as JSON. This is called over-fetching: pulling more data than the page needs. There is also no limit on how many posts come back, so a user with many long posts makes the database read and the server send ever larger responses. In the test with 100,000 rows per table, each returned post averaged 174 bytes and the response was 349 bytes for 2 posts. The test users had few posts, which is why this finding is only marked possible. 
**Impact:** With 100,000 rows per table, this endpoint started failing at about 62 requests per second, and the database was the part that ran out of room first. Because every post body is sent each time, response size grows with each post a user writes and with the length of each post. Users with many or long posts would see this list load more slowly. 
> **Warning: ungrounded.** These sentences cite no code line or evidence field that was given to the model, so treat them with care:
> - In the test with 100,000 rows per table, each returned post averaged 174 bytes and the response was 349 bytes for 2 posts. The test users had few posts, which is why this finding is only marked possible.

**Suggested fix** (not applied or tested):

```diff
--- a/src/controllers/users.ts
+++ b/src/controllers/users.ts
@@ -13,8 +13,13 @@
 export async function postsOf(req: any, res: any) {
   const rows = await db
-    .select()
+    .select({
+      id: posts.id,
+      authorId: posts.authorId,
+      slug: posts.slug,
+      createdAt: posts.createdAt,
+    })
     .from(posts)
     .where(eq(posts.authorId, Number(req.params.id)))
     .orderBy(posts.createdAt);
   res.json(rows);
 }
```

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "table": "posts",
 "columns": [
  "id",
  "author_id",
  "slug",
  "body",
  "created_at"
 ],
 "operation": "select",
 "includes_relations": false,
 "trace": {
  "sizes": {
   "1000": {
    "payload_bytes": 2,
    "rows": 0,
    "bytes_per_row": null
   },
   "100000": {
    "payload_bytes": 349,
    "rows": 2,
    "bytes_per_row": 174
   }
  }
 }
}
```

</details>

### 7. Over-fetching: `GET /api/v1/posts`

**Confidence:** possible (code+trace).

**Code:** [src/routes/posts.ts:9](../../../tests/fixtures/express_drizzle/src/routes/posts.ts)

The post list endpoint asks the database for every column of each post, including the full `body`, even though a list usually only needs titles or slugs. This is called over-fetching, which means pulling more data than the page uses, so each response carries extra bytes the app must read, convert to JSON and send. The `.limit(20)` caps the list at 20 rows, so the measured response stayed about 3.2 KB, roughly 160 bytes per row, at both 1,000 and 100,000 posts. Because each post's `body` is included, responses will grow as authors write longer posts, even though the number of rows stays the same. 
**Impact:** At 100,000 posts, this endpoint held above 473 requests per second in testing and is predicted to slow down around 1,389 requests per second, with the app server, not the database, as the limit. Sending the full body of every post makes each request heavier for the app, which can bring that slowdown point closer as posts get longer. 
**Suggested fix** (not applied or tested):

```diff
--- a/src/routes/posts.ts
+++ b/src/routes/posts.ts
@@ -8,3 +8,13 @@
 postsRouter.get("/", async (_req, res) => {
-  res.json(await db.select().from(posts).limit(20));
+  res.json(
+    await db
+      .select({
+        id: posts.id,
+        authorId: posts.author_id,
+        slug: posts.slug,
+        createdAt: posts.created_at,
+      })
+      .from(posts)
+      .limit(20)
+  );
 });
```

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "table": "posts",
 "columns": [
  "id",
  "author_id",
  "slug",
  "body",
  "created_at"
 ],
 "operation": "select",
 "includes_relations": false,
 "trace": {
  "sizes": {
   "1000": {
    "payload_bytes": 3171,
    "rows": 20,
    "bytes_per_row": 159
   },
   "100000": {
    "payload_bytes": 3270,
    "rows": 20,
    "bytes_per_row": 164
   }
  }
 }
}
```

</details>

### 8. No caching of a hot read: `GET /api/v1/posts`

**Confidence:** possible (code+trace).

**Code:** [src/routes/posts.ts:9](../../../tests/fixtures/express_drizzle/src/routes/posts.ts)

Every time someone opens the posts list, this code asks the database for the first 20 posts again, even though the answer is usually the same for everyone. There is no cache (a short-term saved copy of a recent answer), so each visitor costs a fresh database query plus the work of turning the result into JSON. The query itself is very fast, about 0.03 ms with 1,000 rows and 0.02 ms with 100,000 rows, so the limit comes from repeated per-request work in the app server, which the test named as the bottleneck. 
**Impact:** The test held up above 473 requests per second, and the app is predicted to stop keeping up at about 1,389 requests per second with 100,000 rows per table, after which users would see the posts page slow down or fail. 
**Suggested fix** (not applied or tested):

```diff
--- a/src/routes/posts.ts
+++ b/src/routes/posts.ts
@@ -6,5 +6,10 @@
 export const postsRouter = express.Router();
 
+let postsCache: { data: unknown; expires: number } | null = null;
+
 postsRouter.get("/", async (_req, res) => {
-  res.json(await db.select().from(posts).limit(20));
+  if (!postsCache || postsCache.expires < Date.now()) {
+    postsCache = { data: await db.select().from(posts).limit(20), expires: Date.now() + 30_000 };
+  }
+  res.json(postsCache.data);
 });
```

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "reads": [
  "select posts"
 ],
 "trace": {
  "db_ms": {
   "1000": 0.03,
   "100000": 0.02
  }
 }
}
```

</details>

### 9. No backups: `(whole app)`

**Confidence:** possible (code). Checked from the code only, not by a load test.

We searched the project for any sign that the database gets backed up, meaning a saved copy of your data you could restore if something went wrong. We looked for dump tools (programs that export the whole database to a file) in your scripts, compose files and CI setup, and for a managed database host that might make backups for you, and found none of these in the code. This is marked as possible rather than certain, because backups could be set up outside the code we can see, for example in a hosting dashboard. 
**Impact:** If the database server fails, a bad migration runs, or data is deleted by mistake, there may be no copy to restore from, and the risk grows as more users and records accumulate; the evidence gives no number for when this would happen, because it can happen at any time. 
*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "looked_for": "dump tools in scripts, compose files and CI; a managed database host"
}
```

</details>

## Predicted and measured breaking points

The breaking point is the request rate at which 95% of responses are no longer under 1 second, or more than 1% fail.

| Endpoint | Rows | Predicted (rps) | Bottleneck | Measured (rps) | Within 2x |
|---|---|---|---|---|---|
| `GET /api/v1/users` | 100,000 | 0.7 | app | 2 (spread 2-2) | yes |
| `GET /api/v1/users/{id}/posts` | 100,000 | 123.3 | db | 62 (spread 62-62) | yes |
| `GET /api/v1/posts/{slug}` | 100,000 | 1219.8 | app | held above 473 | yes |
| `GET /api/v1/posts` | 100,000 | 1388.9 | app | held above 473 | yes |
| `GET /healthz` | 100,000 | 3759.0 | proxy | held above 473 | yes |

## Endpoints

| Method | Path | Handler | Queries | Outside calls |
|---|---|---|---|---|
| GET | `/healthz` | src/index.ts:10 | 0 | 0 |
| GET | `/api/v1/posts` | src/routes/posts.ts:8 | 1 | 0 |
| GET | `/api/v1/posts/{slug}` | src/routes/posts.ts:12 | 1 | 0 |
| GET | `/api/v1/users` | src/controllers/users.ts:5 | 1 | 0 |
| GET | `/api/v1/users/{id}` | src/controllers/users.ts:9 | 2 | 0 |
| POST | `/api/v1/users/{id}/posts` | src/controllers/users.ts:22 | 2 | 0 |
| GET | `/api/v1/users/{id}/posts` | src/controllers/users.ts:13 | 1 | 0 |

## Not checked

- Not traced: POST /api/v1/users/{id}/posts: changes data and the manifest gives no request for it
- The frontend, server actions and anything not reached from the endpoints listed above.
- How outside services behave: calls to them are checked in the code only, because the test containers run offline and outside services are not stubbed.
- Load: problems marked as checked by code only, or as a design flag, were not load-tested.
- Production capacity: breaking points come from a laptop with fixed container limits, so they compare endpoints and designs rather than predict real traffic, and they are optimistic for endpoints where the database does most of the work.
