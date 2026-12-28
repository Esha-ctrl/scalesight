import json
from pathlib import Path

import pytest

from scalesight.discover import discover

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(scope="module")
def shop():
    return discover(FIXTURES / "shop_nextjs_prisma")


@pytest.fixture(scope="module")
def edge():
    return discover(FIXTURES / "edge_cases")


@pytest.fixture(scope="module")
def blog():
    return discover(FIXTURES / "express_drizzle")


@pytest.fixture(scope="module")
def todos():
    return discover(FIXTURES / "express_pg_js")


def endpoint(app_map, method, path):
    (found,) = [e for e in app_map.endpoints if (e.method, e.path) == (method, path)]
    return found


def queries(app_map, method, path):
    return [(q.model, q.operation, q.args) for q in endpoint(app_map, method, path).queries]


def table(app_map, model):
    (found,) = [t for t in app_map.database.tables if t.model == model]
    return found


def test_shop_endpoints(shop):
    assert sorted((e.method, e.path) for e in shop.endpoints) == [
        ("DELETE", "/api/products/{id}"),
        ("GET", "/api/orders"),
        ("GET", "/api/products"),
        ("GET", "/api/products/{id}"),
        ("GET", "/api/users/{id}/orders"),
        ("POST", "/api/orders"),
        ("POST", "/api/products"),
    ]


def test_shop_queries_follow_method_branches(shop):
    assert queries(shop, "GET", "/api/products") == [("Product", "findMany", ["orderBy"])]
    assert queries(shop, "POST", "/api/products") == [("Product", "create", ["data"])]
    assert queries(shop, "DELETE", "/api/products/{id}") == [("Product", "delete", ["where"])]


def test_shop_query_inside_loop_is_found(shop):
    assert queries(shop, "GET", "/api/orders") == [
        ("Order", "findMany", ["orderBy", "take"]),
        ("User", "findUnique", ["where"]),
    ]
    assert endpoint(shop, "GET", "/api/orders").queries[1].code_ref.start_line == 15


def test_shop_handler_location(shop):
    handler = endpoint(shop, "GET", "/api/users/{id}/orders").handler
    assert (handler.file, handler.start_line, handler.end_line) == (
        "app/api/users/[id]/orders/route.ts",
        4,
        12,
    )


def test_shop_schema_keeps_missing_foreign_key_index_visible(shop):
    order = table(shop, "Order")
    assert order.foreign_keys[0].columns == ["userId"]
    assert order.indexes == []
    assert [(i.columns, i.unique) for i in table(shop, "OrderItem").indexes] == [
        (["orderId"], False),
        (["orderId", "productId"], True),
    ]


def test_shop_schema_uses_database_names(shop):
    products = table(shop, "Product")
    assert products.name == "products"
    assert [(c.field, c.name) for c in products.columns if c.field == "priceCents"] == [
        ("priceCents", "price_cents")
    ]
    assert [c.nullable for c in products.columns if c.field == "description"] == [True]


def test_route_groups_catch_all_and_src_folder(edge):
    paths = {e.path for e in edge.endpoints}
    assert {"/reports", "/api/files/{path*}", "/api/health"} <= paths


def test_handler_without_method_check_is_any(edge):
    assert endpoint(edge, "ANY", "/api/health").queries == []


def test_method_guard_and_wrapped_default_export(edge):
    assert queries(edge, "GET", "/api/files/{path*}") == [("Account", "findFirst", ["where"])]


def test_switch_fall_through_and_shared_code(edge):
    shared = ("Invoice", "count", [])
    listing = ("Invoice", "findMany", ["take"])
    assert queries(edge, "GET", "/api/methods") == [shared, listing]
    assert queries(edge, "HEAD", "/api/methods") == [shared, listing]
    assert queries(edge, "PUT", "/api/methods") == [shared, ("Invoice", "updateMany", ["data"])]


def test_export_alias_and_raw_sql(edge):
    for method in ("GET", "POST"):
        assert queries(edge, method, "/api/auth") == [("Account", "$executeRaw", [])]


def test_helper_imported_through_path_alias(edge):
    (query,) = endpoint(edge, "GET", "/reports").queries
    assert (query.model, query.operation, query.code_ref.file) == ("Invoice", "findMany", "src/lib/db.ts")


def test_composite_keys_maps_and_index_options(edge):
    account, invoice = table(edge, "Account"), table(edge, "Invoice")
    assert account.name == "accounts"
    assert account.primary_key == ["account_slug", "region"]
    assert [(c.name, c.type) for c in account.columns] == [
        ("account_slug", "String"),
        ("region", "String"),
        ("plan", "Plan"),
        ("tags", "String[]"),
    ]
    assert [(i.columns, i.unique) for i in invoice.indexes] == [(["paid", "region"], False)]
    (fk,) = invoice.foreign_keys
    assert (fk.columns, fk.references_table, fk.references_columns) == (
        ["accountSlug", "region"],
        "accounts",
        ["account_slug", "region"],
    )


def test_stack_detection(shop, blog, todos):
    assert (shop.stack.frameworks, shop.stack.data_access, shop.stack.supported) == (
        ["Next.js"],
        ["Prisma"],
        True,
    )
    assert (blog.stack.frameworks, blog.stack.data_access) == (["Express"], ["Drizzle", "pg"])
    assert (todos.stack.data_access, todos.stack.unsupported) == (["pg"], [])


def test_unsupported_app_is_not_analysed():
    app_map = discover(FIXTURES / "unsupported_mongoose")
    assert app_map.stack.supported is False
    assert app_map.stack.unsupported == [
        "MongoDB (mongoose)",
        "no Prisma, Drizzle or pg database access found",
    ]
    assert app_map.endpoints == [] and app_map.database.tables == []


def test_express_mounted_routers_and_route_chains(blog):
    assert sorted((e.method, e.path) for e in blog.endpoints) == [
        ("GET", "/api/v1/posts"),
        ("GET", "/api/v1/posts/{slug}"),
        ("GET", "/api/v1/users"),
        ("GET", "/api/v1/users/{id}"),
        ("GET", "/api/v1/users/{id}/posts"),
        ("GET", "/healthz"),
        ("POST", "/api/v1/users/{id}/posts"),
    ]


def test_express_controller_handler_and_middleware_queries(blog):
    shown = endpoint(blog, "GET", "/api/v1/users/{id}").handler
    assert (shown.file, shown.start_line) == ("src/controllers/users.ts", 9)
    assert queries(blog, "GET", "/api/v1/users/{id}") == [
        ("users", "findFirst", ["where"]),
        ("sessions", "select", ["from", "where"]),
    ]


def test_drizzle_builder_and_relational_queries(blog):
    assert queries(blog, "GET", "/api/v1/users/{id}/posts") == [
        ("posts", "select", ["from", "where", "orderBy"])
    ]
    assert queries(blog, "GET", "/api/v1/posts") == [("posts", "select", ["from", "limit"])]
    assert queries(blog, "POST", "/api/v1/users/{id}/posts")[0] == (
        "posts",
        "insert",
        ["values", "returning"],
    )
    assert {q.library for e in blog.endpoints for q in e.queries} == {"drizzle"}


def test_drizzle_schema(blog):
    posts, tags = table(blog, "posts"), table(blog, "tags")
    assert [(i.columns, i.unique) for i in posts.indexes] == [(["slug"], True), (["created_at"], False)]
    (fk,) = posts.foreign_keys
    assert (fk.columns, fk.references_table, fk.references_columns) == (["author_id"], "users", ["id"])
    assert [c.nullable for c in table(blog, "users").columns] == [False, False, True]
    assert (tags.name, tags.primary_key) == ("post_tags", ["post_id", "tag"])


def test_commonjs_routes_and_app_passed_as_parameter(todos):
    assert sorted((e.method, e.path) for e in todos.endpoints) == [
        ("DELETE", "/todos/{id}"),
        ("GET", "/health"),
        ("GET", "/todos"),
        ("GET", "/todos/user/{userId}"),
        ("GET", "/todos/{id}"),
    ]


def test_pg_sql_from_literals_constants_and_query_objects(todos):
    def sql(path):
        return [(q.library, q.operation, q.sql) for q in endpoint(todos, "GET", path).queries]

    assert sql("/todos") == [("pg", "select", "SELECT * FROM todos ORDER BY created_at DESC")]
    assert sql("/todos/{id}") == [("pg", "select", "SELECT * FROM todos WHERE id = $1")]
    assert sql("/todos/user/{userId}") == [
        ("pg", "select", "SELECT * FROM todos WHERE user_id = $1 ORDER BY created_at DESC")
    ]


def test_sql_migrations_schema(todos):
    assert [t.name for t in todos.database.tables] == ["users", "todos", "Audit"]
    items = table(todos, "todos")
    assert [(c.name, c.type, c.nullable) for c in items.columns] == [
        ("id", "bigserial", False),
        ("user_id", "integer", True),
        ("title", "text", False),
        ("done", "boolean", True),
        ("created_at", "timestamp with time zone", True),
        ("priority", "smallint", False),
    ]
    assert [(i.columns, i.unique) for i in items.indexes] == [
        (["user_id", "title"], True),
        (["created_at"], False),
    ]
    (fk,) = items.foreign_keys
    assert (fk.columns, fk.references_table, fk.references_columns) == (["user_id"], "users", ["id"])
    assert table(todos, "Audit").primary_key == ["id"]


def test_loops_through_helpers_and_iteration_callbacks(edge):
    loops = [
        (q.operation, q.filters, q.loop and q.loop.start_line)
        for q in endpoint(edge, "ANY", "/api/loops").queries
    ]
    assert loops == [
        ("findFirst", ["slug"], 12),  # in loadAccount, called inside invoices.map(...) on line 12
        ("findMany", [], None),
        ("findMany", ["paid"], None),  # the loop's iterable runs once
    ]


def pg_express_app(tmp_path: Path, server: str) -> Path:
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"express": "4.0.0", "pg": "8.0.0"}}))
    (tmp_path / "server.js").write_text(server)
    return tmp_path


def test_express_created_by_calling_require_directly(tmp_path):
    app = pg_express_app(
        tmp_path,
        "var app = require('express')();\napp.get('/todos', function (req, res) { res.json([]); });\n"
        "app.get('/todos/:id([0-9]+)', function (req, res) { res.json({}); });\n",
    )
    found = [(e.method, e.path) for e in discover(app).endpoints]
    assert found == [("GET", "/todos"), ("GET", "/todos/{id}")]


def test_an_app_with_no_endpoints_in_its_own_code_is_unsupported(tmp_path):
    app = pg_express_app(
        tmp_path, "const wizard = require('sql-wizard');\nwizard.routes(require('express')());\n"
    )
    stack = discover(app).stack
    assert not stack.supported and "no endpoints found" in stack.unsupported[-1]


def test_tsconfig_path_aliases_and_wildcard_middleware(tmp_path):
    app = tmp_path
    (app / "package.json").write_text(json.dumps({"dependencies": {"express": "4.0.0", "pg": "8.0.0"}}))
    (app / "tsconfig.json").write_text(
        '{\n  // comments are allowed in tsconfig\n  "compilerOptions": {\n'
        '    "baseUrl": ".",\n    "paths": { "@routes/*": ["src/routes/*"], "@src/*": ["src/*"], },\n  }\n}\n'
    )
    (app / "src" / "routes").mkdir(parents=True)
    (app / "src" / "routes" / "items.ts").write_text(
        'import express from "express"\nconst router = express.Router()\n'
        'router.get("/:id", (req, res) => res.json({}))\nexport default router\n'
    )
    (app / "src" / "app.ts").write_text(
        'import express from "express"\nimport items from "@routes/items"\nconst app = express()\n'
        'app.post("/*", (req, res, next) => next())\napp.use("/items", items)\n'
    )
    assert [(e.method, e.path) for e in discover(app).endpoints] == [("GET", "/items/{id}")]


def test_a_final_else_after_method_tests_is_the_get_branch(tmp_path):
    (tmp_path / "package.json").write_text(json.dumps({"dependencies": {"next": "13.0.0", "pg": "8.0.0"}}))
    (tmp_path / "pages" / "api").mkdir(parents=True)
    (tmp_path / "pages" / "api" / "items.ts").write_text(
        'import { Pool } from "pg"\nconst pool = new Pool()\n'
        "export default async function handler(req, res) {\n"
        '  if (req.method == "POST") {\n    await pool.query("INSERT INTO items DEFAULT VALUES")\n'
        '  } else {\n    res.json(await pool.query("SELECT id FROM items"))\n  }\n}\n'
    )
    endpoints = {e.method: e for e in discover(tmp_path).endpoints}
    assert set(endpoints) == {"POST", "GET"}
    assert [q.operation for q in endpoints["GET"].queries] != [q.operation for q in endpoints["POST"].queries]
