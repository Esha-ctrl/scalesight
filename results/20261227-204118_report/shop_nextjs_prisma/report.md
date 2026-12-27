# ScaleSight report: shop_nextjs_prisma

Next.js with Prisma. Traced with 1,000, 100,000 rows per table.

This report lists design problems found in the code and measured in traces, and where each endpoint is predicted to slow down under load. It does not say whether the app will cope with real traffic.

## Findings, most serious first

| # | Problem | Endpoint | Confidence | Checked by | Predicted breaking point |
|---|---|---|---|---|---|
| 1 | Unbounded query | `GET /api/products` | confirmed | code+trace | under 1 rps |
| 2 | No caching of a hot read | `GET /api/products` | confirmed | code+trace | under 1 rps |
| 3 | N+1 queries | `GET /api/orders` | confirmed | code+trace | 34 rps |
| 4 | Missing index | `GET /api/orders` | confirmed | code+trace | 34 rps |
| 5 | Missing index | `GET /api/users/{id}/orders` | confirmed | code+trace | 160 rps |
| 6 | Over-fetching | `GET /api/products` | possible | code+trace | under 1 rps |
| 7 | Over-fetching | `GET /api/orders` | possible | code+trace | 34 rps |
| 8 | No caching of a hot read | `GET /api/orders` | possible | code+trace | 34 rps |
| 9 | Over-fetching | `GET /api/users/{id}/orders` | possible | code+trace | 160 rps |
| 10 | No backups | `(whole app)` | possible | code (not load-tested) | - |

### 1. Unbounded query: `GET /api/products`

**Confidence:** confirmed (code+trace).

**Code:** [pages/api/products/index.ts:7-9](../../../tests/fixtures/shop_nextjs_prisma/pages/api/products/index.ts)

This endpoint loads every product in the database with one query and sends all of them back in a single response, with no limit on how many rows it returns. This is called an unbounded query. As the products table grows, each request reads, converts and ships more data, so the work per request grows with the size of the table. The measurements show the response growing from about 311 KB at 1,000 products to about 31.6 MB at 100,000 products. 
**Impact:** With 100,000 products, the app server could only handle about 1 request per second to this endpoint before breaking. Users opening the product list would wait for a roughly 31.6 MB download, and a handful of visitors at the same time could make it fail. 
**Suggested fix** (not applied or tested):

```diff
--- a/pages/api/products/index.ts
+++ b/pages/api/products/index.ts
@@ -5,6 +5,10 @@
   if (req.method === "GET") {
     // Planted problem: unbounded list, no take/skip.
+    const take = Math.min(Math.max(parseInt(String(req.query.limit ?? "50"), 10) || 50, 1), 100);
+    const skip = Math.max(parseInt(String(req.query.offset ?? "0"), 10) || 0, 0);
     const products = await prisma.product.findMany({
       orderBy: { createdAt: "desc" },
+      take,
+      skip,
     });
     return res.status(200).json(products);
   }
```

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "table": "products",
 "operation": "findMany",
 "filters": [],
 "trace": {
  "payload_bytes": {
   "1000": 311550,
   "100000": 31636801
  },
  "failed_at_sizes": []
 }
}
```

</details>

### 2. No caching of a hot read: `GET /api/products`

**Confidence:** confirmed (code+trace).

**Code:** [pages/api/products/index.ts:7-9](../../../tests/fixtures/shop_nextjs_prisma/pages/api/products/index.ts)

This endpoint loads every product from the database, newest first, and sends the whole list back on each request, with no limit on how many rows it reads. Nothing stores the result for reuse (no cache, meaning a saved copy of a recent answer), so every visitor makes the database and server redo the full query. The measurements show database time growing with the data: about 0.97 ms at 1,000 products and about 95.1 ms at 100,000 products. 
**Impact:** With 100,000 products, this endpoint broke at about 1 request per second in testing, and the app server was the bottleneck, so the product list would stall or fail once more than one visitor at a time opens it. 
**Suggested fix** (not applied or tested):

```diff
--- a/pages/api/products/index.ts
+++ b/pages/api/products/index.ts
@@ -7,4 +7,5 @@
     const products = await prisma.product.findMany({
       orderBy: { createdAt: "desc" },
     });
+    res.setHeader("Cache-Control", "public, s-maxage=60, stale-while-revalidate=300");
     return res.status(200).json(products);
```

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "reads": [
  "findMany Product"
 ],
 "trace": {
  "db_ms": {
   "1000": 0.97,
   "100000": 95.1
  }
 }
}
```

</details>

### 3. N+1 queries: `GET /api/orders`

**Confidence:** confirmed (code+trace).

**Code:** [app/api/orders/route.ts:14-17](../../../tests/fixtures/shop_nextjs_prisma/app/api/orders/route.ts), [app/api/orders/route.ts:15](../../../tests/fixtures/shop_nextjs_prisma/app/api/orders/route.ts)

For each order in the list, the code runs a separate database lookup to fetch that order's user, one query at a time inside a loop. This pattern is called an N+1 problem: one query to load the list, then one more query per item, so a single page load turns into many round trips to the database. The trace measured 50 database calls on the User table for every single request, at both 1,000 and 100,000 rows. Because every request carries that many queries, the database becomes the bottleneck as more people use the page at the same time. 
**Impact:** With 100,000 rows per table, this endpoint stopped keeping up at about 41 requests per second in load testing (predicted around 34.5), so beyond that users would see the orders page slow down sharply or time out. The limit comes from the database being flooded with 50 small queries per request, so more simultaneous visitors push it over the edge quickly. 
**Suggested fix** (not applied or tested):

```diff
--- a/app/api/orders/route.ts
+++ b/app/api/orders/route.ts
@@ -12,7 +12,6 @@
   // Planted problem: N+1, one user query per order.
-  const result: Array<(typeof orders)[number] & { userName?: string }> = [];
-  for (const order of orders) {
-    const user = await prisma.user.findUnique({ where: { id: order.userId } });
-    result.push({ ...order, userName: user?.name });
-  }
+  const userIds = [...new Set(orders.map((order) => order.userId))];
+  const users = await prisma.user.findMany({ where: { id: { in: userIds } }, select: { id: true, name: true } });
+  const nameById = new Map(users.map((user) => [user.id, user.name]));
+  const result = orders.map((order) => ({ ...order, userName: nameById.get(order.userId) }));
   return NextResponse.json(result);
```

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "table": "User",
 "operation": "findUnique",
 "list_query_in_handler": true,
 "trace": {
  "calls_per_request": {
   "1000": 50,
   "100000": 50
  }
 }
}
```

</details>

### 4. Missing index: `GET /api/orders`

**Confidence:** confirmed (code+trace).

**Code:** [app/api/orders/route.ts:7-10](../../../tests/fixtures/shop_nextjs_prisma/app/api/orders/route.ts)

This endpoint asks the database for the 50 newest orders by sorting every order on its creation time (createdAt) and keeping the first 50. The Order table has no index on createdAt, only on id. An index is a pre-sorted lookup list that lets the database jump straight to the newest rows. Without that index, the trace shows a sequential scan (reading every row in the table) at both 1,000 and 100,000 orders. The work therefore grows with the total number of orders, even though only 50 are returned. 
**Impact:** With 100,000 orders, this endpoint stopped keeping up at about 41 requests per second in testing (about 34.5 was predicted), and the database was the limiting part. Beyond that load, users opening the orders list would see slow responses or failures, and the limit drops further as more orders are added. 
*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "table": "Order",
 "columns": [
  "createdAt"
 ],
 "used_for": "sort",
 "operation": "findMany",
 "existing_keys": [
  [
   "id"
  ]
 ],
 "trace": {
  "scans": {
   "1000": {
    "seq_scan": true,
    "index_scan": false,
    "rows_removed_by_filter": 0.0
   },
   "100000": {
    "seq_scan": true,
    "index_scan": false,
    "rows_removed_by_filter": 0.0
   }
  }
 }
}
```

</details>

### 5. Missing index: `GET /api/users/{id}/orders`

**Confidence:** confirmed (code+trace).

**Code:** [app/api/users/[id]/orders/route.ts:6-10](../../../tests/fixtures/shop_nextjs_prisma/app/api/users/[id]/orders/route.ts)

This endpoint looks up a user's 20 most recent orders by filtering the Order table on userId. The table has no index (a lookup structure, like a book's index) on userId, only on id, so the database has to read every row to find the matching ones. The database trace confirms this full-table read (a 'sequential scan'). It discarded 998 rows at 1,000 rows and 99,999 rows at 100,000 rows to return the matches. The work per request therefore grows in step with the total number of orders, not with how many orders one user has. 
**Impact:** With 100,000 rows in the table, the database became the bottleneck and this endpoint started failing at about 62 requests per second in testing (spread 62-93). Users would see slow or failed order lists beyond that load. Each request scans the whole table, so that limit will keep dropping as more orders are added. 
*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "table": "Order",
 "columns": [
  "userId"
 ],
 "used_for": "filter",
 "operation": "findMany",
 "existing_keys": [
  [
   "id"
  ]
 ],
 "trace": {
  "scans": {
   "1000": {
    "seq_scan": true,
    "index_scan": false,
    "rows_removed_by_filter": 998.0
   },
   "100000": {
    "seq_scan": true,
    "index_scan": false,
    "rows_removed_by_filter": 99999.0
   }
  }
 }
}
```

</details>

### 6. Over-fetching: `GET /api/products`

**Confidence:** possible (code+trace).

**Code:** [pages/api/products/index.ts:7-9](../../../tests/fixtures/shop_nextjs_prisma/pages/api/products/index.ts)

This endpoint loads every product in the database in one go and sends them all back in a single response, because the query has no limit (no `take`) and no paging (no `skip`). As the products table grows, each request reads, converts to JSON and sends more rows, so the response gets bigger and slower with every product added. The trace shows the response growing from about 312 KB with 1,000 products to about 31.6 MB with 100,000 products, at roughly 316 bytes per product. 
**Impact:** With 100,000 products, every visit to this list downloads about 31.6 MB, and in testing the app server stopped keeping up at about 1 request per second, so users would see a very slow or failing product list once the catalog reaches that size. 
**Suggested fix** (not applied or tested):

```diff
--- a/pages/api/products/index.ts
+++ b/pages/api/products/index.ts
@@ -5,7 +5,11 @@
   if (req.method === "GET") {
     // Planted problem: unbounded list, no take/skip.
+    const take = Math.min(Math.max(Number(req.query.limit) || 50, 1), 100);
+    const page = Math.max(Number(req.query.page) || 1, 1);
     const products = await prisma.product.findMany({
       orderBy: { createdAt: "desc" },
+      take,
+      skip: (page - 1) * take,
     });
     return res.status(200).json(products);
   }
```

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "table": "products",
 "columns": [
  "id",
  "name",
  "description",
  "price_cents",
  "category",
  "createdAt"
 ],
 "operation": "findMany",
 "includes_relations": false,
 "trace": {
  "sizes": {
   "1000": {
    "payload_bytes": 311550,
    "rows": 1000,
    "bytes_per_row": 312
   },
   "100000": {
    "payload_bytes": 31636801,
    "rows": 100000,
    "bytes_per_row": 316
   }
  }
 }
}
```

</details>

### 7. Over-fetching: `GET /api/orders`

**Confidence:** possible (code+trace).

**Code:** [app/api/orders/route.ts:7-10](../../../tests/fixtures/shop_nextjs_prisma/app/api/orders/route.ts)

This endpoint loads the 50 newest orders from the Order table with `findMany` but does not say which fields it needs, so the database returns every column of every row. This is called over-fetching: sending more data than the page uses, which adds work for the database and the network on every request. The trace shows the response stays about the same size as data grows, about 8.5 KB at 1,000 rows and 8.4 KB at 100,000 rows, because the query is capped at 50 rows. This finding is rated only 'possible', and the snippet does not show which order fields the rest of the handler actually uses. 
**Impact:** With 100,000 rows per table, this endpoint started failing at about 41 requests per second in testing, against a predicted limit of 34.5. The database was the bottleneck. Past that traffic, users loading the orders list would see slow responses or errors. 
> **Warning: ungrounded.** These sentences cite no code line or evidence field that was given to the model, so treat them with care:
> - This finding is rated only 'possible', and the snippet does not show which order fields the rest of the handler actually uses.

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "table": "Order",
 "columns": [
  "id",
  "userId",
  "totalCents",
  "createdAt"
 ],
 "operation": "findMany",
 "includes_relations": false,
 "trace": {
  "sizes": {
   "1000": {
    "payload_bytes": 8545,
    "rows": 50,
    "bytes_per_row": 171
   },
   "100000": {
    "payload_bytes": 8412,
    "rows": 50,
    "bytes_per_row": 168
   }
  }
 }
}
```

</details>

### 8. No caching of a hot read: `GET /api/orders`

**Confidence:** possible (code+trace).

**Code:** [app/api/orders/route.ts:7-10](../../../tests/fixtures/shop_nextjs_prisma/app/api/orders/route.ts)

Every request to this endpoint asks the database for the 50 newest orders, sorted by creation date, and nothing stores (caches) that answer for reuse, so identical work repeats on every visit. As the orders table grows, that query gets slower: database time went from 0.68 ms at 1,000 rows to 9.51 ms at 100,000 rows. The database is the part that runs out of room first, and this finding is rated only as possible, so it is worth confirming under your real traffic. 
**Impact:** With 100,000 rows per table, the endpoint stopped keeping up at about 41 requests per second in testing (predicted around 34.5). Beyond that, users would see the orders list load slowly or fail. 
**Suggested fix** (not applied or tested):

```diff
--- a/app/api/orders/route.ts
+++ b/app/api/orders/route.ts
@@ -4,3 +4,5 @@
 type OrderLine = { productId: number; priceCents: number; quantity: number };
 
+export const revalidate = 30;
+
 export async function GET() {
```

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "reads": [
  "findMany Order"
 ],
 "trace": {
  "db_ms": {
   "1000": 0.68,
   "100000": 9.51
  }
 }
}
```

</details>

### 9. Over-fetching: `GET /api/users/{id}/orders`

**Confidence:** possible (code+trace).

**Code:** [app/api/users/[id]/orders/route.ts:6-10](../../../tests/fixtures/shop_nextjs_prisma/app/api/users/[id]/orders/route.ts)

This endpoint loads up to 20 of a user's most recent orders and sends every column of each order row back to the browser, because the query has no `select` (a list of only the fields you need). Today the Order table has only four columns (id, userId, totalCents, createdAt), and userId is the same as the id already in the URL, so part of each row is repeated data. Without a `select`, any column added to Order later is sent automatically, so responses can get bigger without anyone noticing. The measured responses are small for now: about 83 bytes per row, with 2 rows at 1,000 rows of data and 1 row at 100,000. 
**Impact:** With 100,000 rows per table, the database was the bottleneck, and this endpoint began failing at about 62 requests per second in measurement (range 62-93), well below the predicted 159.7. Above that traffic, users would see their order list load slowly or fail, and the measurements do not show that trimming the columns alone would raise that limit. 
**Suggested fix** (not applied or tested):

```diff
--- a/app/api/users/[id]/orders/route.ts
+++ b/app/api/users/[id]/orders/route.ts
@@ -6,5 +6,6 @@
   const orders = await prisma.order.findMany({
     where: { userId: Number(id) },
     orderBy: { createdAt: "desc" },
     take: 20,
+    select: { id: true, totalCents: true, createdAt: true },
   });
```

*Explained by claude-opus-5-5, prompt explain_v1.*

<details><summary>Evidence</summary>

```json
{
 "table": "Order",
 "columns": [
  "id",
  "userId",
  "totalCents",
  "createdAt"
 ],
 "operation": "findMany",
 "includes_relations": false,
 "trace": {
  "sizes": {
   "1000": {
    "payload_bytes": 163,
    "rows": 2,
    "bytes_per_row": 82
   },
   "100000": {
    "payload_bytes": 83,
    "rows": 1,
    "bytes_per_row": 83
   }
  }
 }
}
```

</details>

### 10. No backups: `(whole app)`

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
| `GET /api/products` | 100,000 | 0.0 | app | 1 (spread 1-1) | yes |
| `GET /api/orders` | 100,000 | 34.5 | db | 41 (spread 41-41) | yes |
| `GET /api/users/{id}/orders` | 100,000 | 159.7 | db | 62 (spread 62-93) | no |
| `GET /api/products/{id}` | 100,000 | 753.8 | app | held above 473 | yes |

## Endpoints

| Method | Path | Handler | Queries | Outside calls |
|---|---|---|---|---|
| GET | `/api/orders` | app/api/orders/route.ts:6 | 2 | 0 |
| POST | `/api/orders` | app/api/orders/route.ts:21 | 1 | 0 |
| GET | `/api/users/{id}/orders` | app/api/users/[id]/orders/route.ts:4 | 1 | 0 |
| GET | `/api/products/{id}` | pages/api/products/[id].ts:4 | 1 | 0 |
| DELETE | `/api/products/{id}` | pages/api/products/[id].ts:4 | 1 | 0 |
| GET | `/api/products` | pages/api/products/index.ts:4 | 1 | 0 |
| POST | `/api/products` | pages/api/products/index.ts:4 | 1 | 0 |

## Not checked

- Not traced: POST /api/orders: changes data and the manifest gives no request for it
- Not traced: DELETE /api/products/{id}: changes data and the manifest gives no request for it
- Not traced: POST /api/products: changes data and the manifest gives no request for it
- The frontend, server actions and anything not reached from the endpoints listed above.
- How outside services behave: calls to them are checked in the code only, because the test containers run offline and outside services are not stubbed.
- Load: problems marked as checked by code only, or as a design flag, were not load-tested.
- Production capacity: breaking points come from a laptop with fixed container limits, so they compare endpoints and designs rather than predict real traffic, and they are optimistic for endpoints where the database does most of the work.
