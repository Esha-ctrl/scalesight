import csv
import io
import json
import tarfile
from pathlib import Path

import pytest

from scalesight import config
from scalesight.discover.stack import detect_stack
from scalesight.models import CodeRef, Endpoint
from scalesight.trace import docker_runner
from scalesight.trace.explain_plans import parse_plans
from scalesight.trace.seed import LiveColumn, LiveForeignKey, LiveTable, _parents_first, csv_chunks
from scalesight.trace.tracer import _fill_path

FIXTURES = Path(__file__).parent / "fixtures"


# Docker runner: labels, cleanup, image recipe


class FakeImage:
    def __init__(self, image_id, tags):
        self.id, self.tags = image_id, tags


class FakeImages:
    def __init__(self, images):
        self.images, self.queries, self.removed = images, [], []

    def list(self, **query):
        self.queries.append(query)
        return self.images

    def remove(self, image_id):
        self.removed.append(image_id)


def test_older_images_of_the_same_app_are_removed_and_the_new_one_kept():
    images = FakeImages(
        [FakeImage("old", ["scalesight/shop:aaa"]), FakeImage("new", ["scalesight/shop:bbb"])]
    )
    client = type("Client", (), {"images": images})()
    docker_runner.remove_older_images(client, "scalesight/shop:bbb")
    assert images.queries == [{"name": "scalesight/shop", "filters": {"label": f"{config.LABEL}=1"}}]
    assert images.removed == ["old"]


class FakeResource:
    def __init__(self, name):
        self.name, self.removed = name, None

    def remove(self, **options):
        self.removed = options


class FakeCollection:
    def __init__(self, items):
        self.items, self.filters = items, []

    def list(self, filters=None, **_):
        self.filters.append(filters)
        return self.items


class FakeClient:
    def __init__(self, containers, networks):
        self.containers, self.networks = FakeCollection(containers), FakeCollection(networks)


def test_teardown_selects_by_project_and_run_label_and_removes_only_those():
    ours = [FakeResource("shop-db"), FakeResource("shop-app")]
    network = FakeResource("shop-internal")
    client = FakeClient(ours, [network])
    docker_runner.teardown(client, "shop-20261226-120000")
    expected = {"label": [f"{config.LABEL}=1", f"{config.RUN_LABEL}=shop-20261226-120000"]}
    assert client.containers.filters == [expected] and client.networks.filters == [expected]
    assert all(r.removed == {"force": True, "v": True} for r in ours) and network.removed == {}


def test_every_resource_label_names_the_project_and_run():
    assert docker_runner.labels("x-1") == {config.LABEL: "1", config.RUN_LABEL: "x-1"}


def test_limits_come_from_config():
    assert docker_runner.limits("app") == {"nano_cpus": 1_000_000_000, "mem_limit": "2g"}


def test_run_spec_for_next_and_prisma():
    app_dir = FIXTURES / "shop_nextjs_prisma"
    spec = docker_runner.run_spec(app_dir, detect_stack(app_dir))
    assert spec.install == "npm ci"
    assert spec.build == "npx prisma generate && npx next build"
    assert spec.migrate == "npx prisma db push --accept-data-loss"
    assert spec.start.startswith("npx next start -p 3000")


def test_run_spec_for_express_drizzle_and_express_pg():
    drizzle_dir, pg_dir = FIXTURES / "express_drizzle", FIXTURES / "express_pg_js"
    drizzle = docker_runner.run_spec(drizzle_dir, detect_stack(drizzle_dir))
    assert (drizzle.migrate, drizzle.start, drizzle.build) == (
        "npx drizzle-kit push --force",
        "npm start",
        None,
    )
    pg = docker_runner.run_spec(pg_dir, detect_stack(pg_dir))
    assert (pg.start, pg.sql_files) == (
        "node server.js",
        ["migrations/001_init.sql", "migrations/002_links.sql"],
    )


def test_run_spec_needs_a_lockfile(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies": {"express": "4", "pg": "8"}}')
    with pytest.raises(ValueError, match="no lockfile"):
        docker_runner.run_spec(tmp_path, detect_stack(tmp_path))


def test_dockerfile_uses_the_pinned_image():
    spec = docker_runner.RunSpec(install="npm ci", build=None, start="npm start", migrate=None, sql_files=[])
    text = docker_runner.dockerfile(spec)
    assert text.startswith(f"FROM {config.NODE_IMAGE}\n")
    assert "RUN npm ci" in text and 'CMD ["sh", "-c", "npm start"]' in text


def test_yarn_installs_from_the_npm_registry_and_manifest_settings_reach_the_image(tmp_path):
    (tmp_path / "package.json").write_text('{"dependencies": {"express": "4", "pg": "8"}}')
    (tmp_path / "yarn.lock").write_text("")
    spec = docker_runner.run_spec(tmp_path, detect_stack(tmp_path), {"env": {"JWT_SECRET": "test only"}})
    assert spec.install.endswith("yarn install --frozen-lockfile --registry https://registry.npmjs.org")
    text = docker_runner.dockerfile(spec)
    assert "COREPACK_NPM_REGISTRY=https://registry.npmjs.org" in text
    assert 'ENV JWT_SECRET="test only"' in text


def test_build_context_skips_node_modules_and_adds_the_generated_dockerfile():
    app_dir = FIXTURES / "shop_nextjs_prisma"
    spec = docker_runner.RunSpec(install="npm ci", build=None, start="npm start", migrate=None, sql_files=[])
    with tarfile.open(fileobj=io.BytesIO(docker_runner.build_context(app_dir, spec))) as tar:
        names = tar.getnames()
    assert "Dockerfile" in names and "prisma/schema.prisma" in names
    assert not [n for n in names if "node_modules" in n]


# Seeding


def column(name, type_="integer", not_null=True):
    return LiveColumn(
        name=name, type=type_, not_null=not_null, has_default=False, generated=False, labels=None
    )


USERS = LiveTable(
    name="users",
    columns=[column("id"), column("email", "text")],
    unique_keys=[["id"], ["email"]],
    foreign_keys=[],
)
ORDERS = LiveTable(
    name="orders",
    columns=[column("id"), column("user_id"), column("note", "character varying(10)", not_null=False)],
    unique_keys=[["id"]],
    foreign_keys=[LiveForeignKey(columns=["user_id"], table="users", ref_columns=["id"])],
)
ITEMS = LiveTable(
    name="items",
    columns=[column("order_id"), column("sku", "text")],
    unique_keys=[["order_id", "sku"]],
    foreign_keys=[LiveForeignKey(columns=["order_id"], table="orders", ref_columns=["id"])],
)
TABLES = {t.name: t for t in (USERS, ORDERS, ITEMS)}


def rows_of(table, n=200):
    data = b"".join(csv_chunks(table, table.columns, n, TABLES)).decode()
    return list(csv.reader(io.StringIO(data)))


def test_parents_are_seeded_before_children():
    assert [t.name for t in _parents_first([ITEMS, ORDERS, USERS])] == ["users", "orders", "items"]


def test_unique_columns_hold_and_keys_follow_row_numbers():
    users = rows_of(USERS)
    assert [r[0] for r in users[:3]] == ["1", "2", "3"]
    assert len({r[1] for r in users}) == len(users)


def test_foreign_keys_point_at_existing_rows():
    user_ids = {r[0] for r in rows_of(USERS)}
    assert {r[1] for r in rows_of(ORDERS)} <= user_ids


def test_composite_unique_key_with_a_foreign_key_holds():
    items = rows_of(ITEMS)
    assert len({(r[0], r[1]) for r in items}) == len(items)


def test_text_respects_length_and_seeding_is_deterministic():
    orders = rows_of(ORDERS)
    assert all(len(r[2]) <= 10 for r in orders)
    assert orders == rows_of(ORDERS)


# Plans from auto_explain


def logged_plan(user, plan):
    body = "\n".join("\t" + line for line in json.dumps(plan, indent=2).splitlines())
    return f"{user}|LOG:  duration: 12.500 ms  plan:\n{body}\n"


def test_parse_plans_keeps_the_app_users_plans_and_flattens_nodes():
    plan = {
        "Query Text": 'SELECT * FROM "Order" WHERE "userId" = $1',
        "Plan": {
            "Node Type": "Sort",
            "Actual Rows": 3,
            "Shared Hit Blocks": 7,
            "Plans": [
                {
                    "Node Type": "Seq Scan",
                    "Relation Name": "Order",
                    "Filter": '("userId" = 1)',
                    "Actual Rows": 3,
                    "Actual Loops": 1,
                    "Rows Removed by Filter": 997,
                }
            ],
        },
    }
    log = (
        logged_plan("app", plan)
        + logged_plan("postgres", plan)
        + "app|LOG:  connection authorized: user=app\n"
    )
    (parsed,) = parse_plans(log, "app")
    assert (parsed.duration_ms, parsed.shared_hit_blocks) == (12.5, 7)
    assert [(n.node_type, n.relation, n.rows_removed_by_filter) for n in parsed.nodes] == [
        ("Sort", None, 0),
        ("Seq Scan", "Order", 997),
    ]


# Path parameters


class FakeRun:
    def psql(self, sql):
        return "alpha beta/gamma" if '"slug"' in sql else ""


def test_path_parameters_get_existing_values_and_are_url_encoded():
    posts = LiveTable(
        name="posts", columns=[column("id"), column("slug", "text")], unique_keys=[], foreign_keys=[]
    )
    endpoint = Endpoint(
        method="GET",
        path="/users/{userId}/posts/{slug}/{page}",
        handler=CodeRef(file="r.ts", start_line=1, end_line=2),
        queries=[],
    )
    assert _fill_path(endpoint, [posts], FakeRun()) == "/users/1/posts/alpha%20beta%2Fgamma/1"
