# ScaleSight report: express_pg_js

Express with pg. Traced with 1,000, 100,000 rows per table.

This report lists design problems found in the code and measured in traces, and where each endpoint is predicted to slow down under load. It does not say whether the app will cope with real traffic.

## Findings, most serious first

| # | Problem | Endpoint | Confidence | Checked by | Predicted breaking point |
|---|---|---|---|---|---|
| 1 | Unbounded query | `GET /todos` | confirmed | code+trace | under 1 rps |
| 2 | No caching of a hot read | `GET /todos` | confirmed | code+trace | under 1 rps |
| 3 | Over-fetching | `GET /todos` | possible | code+trace | under 1 rps |
| 4 | Unbounded query | `GET /todos/user/{userId}` | possible | code+trace | 2092 rps |
| 5 | Over-fetching | `GET /todos/user/{userId}` | possible | code+trace | 2092 rps |
| 6 | No backups | `(whole app)` | possible | code (not load-tested) | - |

### 1. Unbounded query: `GET /todos`

**Confidence:** confirmed (code+trace).

**Code:** [routes/todos.js:9](../../../tests/fixtures/express_pg_js/routes/todos.js)

This endpoint loads every todo in the database with one query and sends them all back in a single response, with no limit on how many rows it returns. As the todos table grows, each request does more work and sends more data, so the endpoint gets slower and heavier with every todo added. The measured response grew from about 116 KB at 1,000 rows to about 12 MB at 100,000 rows, roughly 100 times larger. At 100,000 rows the app server itself was the bottleneck, meaning the slow part was the app building and sending the response. 
**Impact:** With 100,000 todos, this endpoint handled only about 3 requests per second (measured range 2 to 3) before it broke, so a handful of users opening the list at once would see slow loads or errors. Each page load would also download about 12 MB, which is slow on mobile connections and keeps growing as more todos are added. 
**Suggested fix** (not applied or tested):

```diff
--- a/routes/todos.js
+++ b/routes/todos.js
@@ -8,4 +8,6 @@
 router.get("/", async (req, res) => {
-  const { rows } = await db.query("SELECT * FROM todos ORDER BY created_at DESC");
+  const limit = Math.min(Math.max(parseInt(req.query.limit, 10) || 50, 1), 100);
+  const offset = Math.max(parseInt(req.query.offset, 10) || 0, 0);
+  const { rows } = await db.query("SELECT * FROM todos ORDER BY created_at DESC LIMIT $1 OFFSET $2", [limit, offset]);
   res.json(rows);
 });
```

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "table": "todos",
 "operation": "select",
 "filters": [],
 "trace": {
  "payload_bytes": {
   "1000": 115818,
   "100000": 12179632
  },
  "failed_at_sizes": []
 }
}
```

</details>

### 2. No caching of a hot read: `GET /todos`

**Confidence:** confirmed (code+trace).

**Code:** [routes/todos.js:9](../../../tests/fixtures/express_pg_js/routes/todos.js)

Every request to GET /todos runs a fresh database query that reads every todo, sorted newest first, and sends all of them back. Nothing keeps a cache (a saved copy of a recent result), so the same full read is repeated for each visitor, and each read gets bigger as the table grows. The measured database time rose from about 1 ms with 1,000 rows to about 103 ms with 100,000 rows, roughly a hundredfold increase for a hundredfold more data. At 100,000 rows the app server itself was the bottleneck, because it has to handle and send all those rows on every request. 
**Impact:** With 100,000 todos the endpoint broke at only about 3 requests per second (measured range 2 to 3), so a handful of people loading the list at once would see slow pages or errors. 
*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "reads": [
  "select todos"
 ],
 "trace": {
  "db_ms": {
   "1000": 0.97,
   "100000": 103.17
  }
 }
}
```

</details>

### 3. Over-fetching: `GET /todos`

**Confidence:** possible (code+trace).

**Code:** [routes/todos.js:9](../../../tests/fixtures/express_pg_js/routes/todos.js)

This endpoint asks the database for every todo in the table, newest first, and sends all of them back in one response. There is no limit on how many rows come back. As the table grows, each request has to load, convert to JSON (the text format sent to the browser) and send more data. This is called over-fetching: sending far more than one screen can show. In the measurements, the response was about 116 KB with 1,000 todos but about 12 MB with 100,000 todos, because every row came back each time. 
**Impact:** With 100,000 todos the app server became the bottleneck and stopped keeping up at about 3 requests per second. Users would see the todo list load slowly or fail once a handful of people open it at the same time. Each visitor would also download roughly 12 MB for the list at that size, which is especially slow on mobile connections. 
> **Warning: ungrounded.** These sentences cite no code line or evidence field that was given to the model, so treat them with care:
> - As the table grows, each request has to load, convert to JSON (the text format sent to the browser) and send more data. This is called over-fetching: sending far more than one screen can show.

**Suggested fix** (not applied or tested):

```diff
--- a/routes/todos.js
+++ b/routes/todos.js
@@ -8,4 +8,6 @@
 router.get("/", async (req, res) => {
-  const { rows } = await db.query("SELECT * FROM todos ORDER BY created_at DESC");
+  const limit = Math.min(Math.max(parseInt(req.query.limit, 10) || 50, 1), 100);
+  const offset = Math.max(parseInt(req.query.offset, 10) || 0, 0);
+  const { rows } = await db.query("SELECT * FROM todos ORDER BY created_at DESC LIMIT $1 OFFSET $2", [limit, offset]);
   res.json(rows);
 });
```

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "table": "todos",
 "columns": [
  "id",
  "user_id",
  "title",
  "done",
  "created_at",
  "priority"
 ],
 "operation": "select",
 "includes_relations": false,
 "trace": {
  "sizes": {
   "1000": {
    "payload_bytes": 115818,
    "rows": 1000,
    "bytes_per_row": 116
   },
   "100000": {
    "payload_bytes": 12179632,
    "rows": 100000,
    "bytes_per_row": 122
   }
  }
 }
}
```

</details>

### 4. Unbounded query: `GET /todos/user/{userId}`

**Confidence:** possible (code+trace).

**Code:** [controllers/todos.js:12](../../../tests/fixtures/express_pg_js/controllers/todos.js)

This endpoint fetches every todo belonging to one user, newest first, and sends them all back in one response, with no upper limit on how many rows it returns (an 'unbounded query'). As a user adds more todos, each request makes the database read, and the server send, more and more data, so the response gets slower and heavier over time. In the test, the response stayed at 110 bytes whether the table had 1,000 or 100,000 rows, likely because the tested user owned few todos, so the risk is real but has not yet shown up in measurements. 
**Impact:** With 100,000 rows in the table, the endpoint held up above 473 requests per second, and the predicted breaking point was about 2,092 requests per second, with the app server as the bottleneck. Users with many todos would see this page load more slowly as their list grows, because every request returns the whole list; the evidence has no number for when this happens. 
**Suggested fix** (not applied or tested):

```diff
--- a/controllers/todos.js
+++ b/controllers/todos.js
@@ -10,5 +10,7 @@
 exports.byUser = async (req, res) => {
-  const sql = `SELECT * FROM todos WHERE user_id = $1 ORDER BY created_at DESC`;
-  const { rows } = await db.query({ text: sql, values: [req.params.userId] });
+  const limit = Math.min(Math.max(parseInt(req.query.limit, 10) || 50, 1), 100);
+  const offset = Math.max(parseInt(req.query.offset, 10) || 0, 0);
+  const sql = `SELECT * FROM todos WHERE user_id = $1 ORDER BY created_at DESC LIMIT $2 OFFSET $3`;
+  const { rows } = await db.query({ text: sql, values: [req.params.userId, limit, offset] });
   res.json(rows);
 };
```

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "table": "todos",
 "operation": "select",
 "filters": [
  "user_id"
 ],
 "trace": {
  "payload_bytes": {
   "1000": 110,
   "100000": 110
  },
  "failed_at_sizes": []
 }
}
```

</details>

### 5. Over-fetching: `GET /todos/user/{userId}`

**Confidence:** possible (code+trace).

**Code:** [controllers/todos.js:12](../../../tests/fixtures/express_pg_js/controllers/todos.js)

This endpoint asks the database for every column of every todo belonging to one user (`SELECT *`, meaning "give me all columns") and sends the whole result straight back to the browser. The todos table has six columns, including `user_id`, which the caller already knows because it is in the URL. Sending columns the page may not use is called over-fetching. The query also has no `LIMIT` (a cap on how many rows come back), so each response grows with every todo a user adds. In the test, each user had only one todo, so the response stayed at 110 bytes whether the table held 1,000 or 100,000 rows. That is why this finding is marked only as possible. 
**Impact:** With 100,000 rows in the table, the endpoint kept up at above 473 requests per second in measurement, and the app server is predicted to become the bottleneck at about 2,092 requests per second. The evidence has no measurement for heavy users, but each todo adds about 110 bytes to the response. A user with many todos would therefore wait longer for a larger download and use more server memory. 
> **Warning: ungrounded.** These sentences cite no code line or evidence field that was given to the model, so treat them with care:
> - In the test, each user had only one todo, so the response stayed at 110 bytes whether the table held 1,000 or 100,000 rows. That is why this finding is marked only as possible.

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "table": "todos",
 "columns": [
  "id",
  "user_id",
  "title",
  "done",
  "created_at",
  "priority"
 ],
 "operation": "select",
 "includes_relations": false,
 "trace": {
  "sizes": {
   "1000": {
    "payload_bytes": 110,
    "rows": 1,
    "bytes_per_row": 110
   },
   "100000": {
    "payload_bytes": 110,
    "rows": 1,
    "bytes_per_row": 110
   }
  }
 }
}
```

</details>

### 6. No backups: `(whole app)`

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
| `GET /todos` | 100,000 | 0.0 | app | 3 (spread 2-3) | no |
| `GET /todos/user/{userId}` | 100,000 | 2091.9 | app | held above 473 | yes |
| `GET /todos/{id}` | 100,000 | 2595.5 | app | held above 473 | yes |
| `GET /health` | 100,000 | 3539.3 | proxy | held above 473 | yes |

## Endpoints

| Method | Path | Handler | Queries | Outside calls |
|---|---|---|---|---|
| GET | `/health` | routes/health.js:2 | 0 | 0 |
| GET | `/todos` | routes/todos.js:8 | 1 | 0 |
| GET | `/todos/{id}` | controllers/todos.js:5 | 1 | 0 |
| GET | `/todos/user/{userId}` | controllers/todos.js:10 | 1 | 0 |
| DELETE | `/todos/{id}` | routes/todos.js:14 | 1 | 0 |

## Not checked

- Not traced: DELETE /todos/{id}: changes data and the manifest gives no request for it
- The frontend, server actions and anything not reached from the endpoints listed above.
- How outside services behave: calls to them are checked in the code only, because the test containers run offline and outside services are not stubbed.
- Load: problems marked as checked by code only, or as a design flag, were not load-tested.
- Production capacity: breaking points come from a laptop with fixed container limits, so they compare endpoints and designs rather than predict real traffic, and they are optimistic for endpoints where the database does most of the work.
