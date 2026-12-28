"""Build an app's image and run it with its database on a private Docker network.

Layout of one run:
    db     postgres, internal network only
    app    the app, internal network only (no internet)
    proxy  node, internal network + an edge network; the only port published, on 127.0.0.1
Every container and network carries LABEL=1 and the run id, and teardown removes only those.
"""

import hashlib
import io
import json
import tarfile
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime
from pathlib import Path

import docker
from docker.models.containers import Container
from pydantic import BaseModel

from scalesight import config
from scalesight.models import Stack

EXCLUDED_DIRS = {"node_modules", ".git", ".next", "dist", "build", ".turbo"}
PROXY_PORT = 8080
# Forwards the published port to the app; runs as trusted code in the proxy container.
PROXY_JS = (
    f'const net=require("net");net.createServer(c=>{{const u=net.connect({config.APP_PORT},"app");'
    'c.pipe(u).pipe(c);const end=()=>{c.destroy();u.destroy()};c.on("error",end);u.on("error",end)})'
    f".listen({PROXY_PORT})"
)
LOG_PREFIX = "%u|"  # each server log line starts with the user, so the app's lines can be picked out
STATS_DATABASE = "postgres"  # statistics cover every database; read them from here
NPM_REGISTRY = (
    "https://registry.npmjs.org"  # the only package source allowed in builds, with Prisma's engines
)
DATABASE_URL = f"postgresql://{config.DB_USER}:{config.DB_PASSWORD}@db:5432/{config.DB_NAME}"


class RunSpec(BaseModel):
    install: str
    build: str | None
    start: str
    migrate: str | None  # shell command run in the app image against the database
    sql_files: list[str]  # migration files ScaleSight applies itself, relative to the app
    env: dict[str, str] = {}  # extra settings the app needs to start; test-only values, never real secrets


def run_spec(app_dir: Path, stack: Stack, overrides: dict | None = None) -> RunSpec:
    """Install, build, start and migrate commands from the app's files; a manifest may override any."""
    package = json.loads((app_dir / "package.json").read_text(encoding="utf-8"))
    scripts = package.get("scripts", {})
    if (app_dir / "package-lock.json").is_file():
        install = "npm ci"
    elif (app_dir / "pnpm-lock.yaml").is_file():
        install = f"corepack enable && pnpm install --frozen-lockfile --registry {NPM_REGISTRY}"
    elif (app_dir / "yarn.lock").is_file():
        # Yarn swaps its own registry host in the lockfile for the one given here.
        install = f"corepack enable && yarn install --frozen-lockfile --registry {NPM_REGISTRY}"
    else:
        raise ValueError(
            f"{app_dir.name}: no lockfile; dependencies are installed only from the app's own lockfile"
        )
    build, migrate, sql_files = [], None, []
    if "Prisma" in stack.data_access:
        build.append("npx prisma generate")
        has_migrations = any(app_dir.glob("**/prisma/migrations/*/migration.sql"))
        migrate = "npx prisma migrate deploy" if has_migrations else "npx prisma db push --accept-data-loss"
    elif "Drizzle" in stack.data_access:
        migrate = "npx drizzle-kit push --force"
    else:
        sql_files = sorted(
            p.relative_to(app_dir).as_posix()
            for p in app_dir.glob("**/*.sql")
            if "node_modules" not in p.parts
        )
    if "Next.js" in stack.frameworks:
        build.append("npx next build")
        start = f"npx next start -p {config.APP_PORT} -H 0.0.0.0"
    else:
        if "build" in scripts:
            build.append("npm run build")
        start = "npm start" if "start" in scripts else f"node {package.get('main', 'index.js')}"
    spec = RunSpec(
        install=install, build=" && ".join(build) or None, start=start, migrate=migrate, sql_files=sql_files
    )
    return spec.model_copy(update=overrides or {})


def dockerfile(spec: RunSpec) -> str:
    lines = [
        f"FROM {config.NODE_IMAGE}",
        "WORKDIR /app",
        "COPY . .",
        "ENV NEXT_TELEMETRY_DISABLED=1 CHECKPOINT_DISABLE=1 PRISMA_HIDE_UPDATE_MESSAGE=1",
        f"ENV DATABASE_URL={DATABASE_URL} COREPACK_NPM_REGISTRY={NPM_REGISTRY}",
        *(f"ENV {name}={json.dumps(value)}" for name, value in spec.env.items()),
        # The libpq variables too: `new Pool()` with no arguments reads only these.
        f"ENV PGHOST=db PGUSER={config.DB_USER} PGPASSWORD={config.DB_PASSWORD} PGDATABASE={config.DB_NAME}",
        f"RUN {spec.install}",
        *([f"RUN {spec.build}"] if spec.build else []),
        f"ENV NODE_ENV=production PORT={config.APP_PORT} HOSTNAME=0.0.0.0",
        f'CMD ["sh", "-c", {json.dumps(spec.start)}]',
    ]
    return "\n".join(lines) + "\n"


def build_context(app_dir: Path, spec: RunSpec) -> bytes:
    """The app's files plus a generated Dockerfile, as a tar; the app folder itself is not changed.

    `.env` files stay out, so an app's real secrets never end up in an image.
    """
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        for path in sorted(app_dir.rglob("*")):
            relative = path.relative_to(app_dir)
            if (
                path.is_symlink()
                or not path.is_file()
                or EXCLUDED_DIRS & set(relative.parts)
                or relative.name == "Dockerfile"
                or relative.name.startswith(".env")
            ):
                continue
            tar.add(path, arcname=relative.as_posix(), recursive=False)
        data = dockerfile(spec).encode()
        info = tarfile.TarInfo("Dockerfile")
        info.size = len(data)
        tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def labels(run_id: str) -> dict[str, str]:
    return {config.LABEL: "1", config.RUN_LABEL: run_id}


def limits(role: str) -> dict:
    cpus, memory = config.LIMITS[role]
    return {"nano_cpus": int(cpus * 1e9), "mem_limit": memory}


def remove_older_images(client: docker.DockerClient, tag: str) -> None:
    """Remove this app's earlier ScaleSight images once a new one is built (the person agreed,
    2026-12-26). Only images labelled scalesight=1 in the same repository; never the new one."""
    repository = tag.rsplit(":", 1)[0]
    for image in client.images.list(name=repository, filters={"label": f"{config.LABEL}=1"}):
        if tag not in image.tags:
            client.images.remove(image.id)


def teardown(client: docker.DockerClient, run_id: str) -> None:
    """Remove this run's containers and networks, found by both labels; nothing else is touched.

    `v=True` also removes a container's unnamed volumes (the Postgres image creates one for its
    data); named volumes are never removed.
    """
    selector = {"label": [f"{config.LABEL}=1", f"{config.RUN_LABEL}={run_id}"]}
    for container in client.containers.list(all=True, filters=selector):
        container.remove(force=True, v=True)
    for network in client.networks.list(filters=selector):
        network.remove()


class Run:
    """One app with its database. Use as a context manager so teardown always happens."""

    def __init__(self, app_dir: Path, spec: RunSpec, explain: bool = False):
        self.app_dir, self.spec, self.explain = app_dir.resolve(), spec, explain
        self.client = docker.from_env()
        self.run_id = f"{app_dir.name}-{datetime.now():%Y%m%d-%H%M%S}"
        self.labels = labels(self.run_id)
        self.db: Container | None = None
        self.app: Container | None = None
        self.proxy: Container | None = None
        self.base_url = ""
        self.port = 0  # the one port published on 127.0.0.1

    def __enter__(self) -> "Run":
        try:
            self.start()
        except BaseException:
            teardown(self.client, self.run_id)
            raise
        return self

    def __exit__(self, *_) -> None:
        teardown(self.client, self.run_id)

    def image(self) -> str:
        """Build the app image, or reuse it when the app and spec are unchanged."""
        context = build_context(self.app_dir, self.spec)
        tag = f"scalesight/{self.app_dir.name.lower()}:{hashlib.sha256(context).hexdigest()[:12]}"
        if self.client.images.list(name=tag):
            return tag
        print(f"building {tag} (npm install inside Docker; may take several minutes)", flush=True)
        stream = self.client.api.build(
            fileobj=io.BytesIO(context),
            custom_context=True,
            tag=tag,
            labels={config.LABEL: "1"},
            rm=True,
            forcerm=True,
            decode=True,
            timeout=config.BUILD_TIMEOUT_S,
        )
        recent: deque[str] = deque(maxlen=40)
        for chunk in stream:
            if "error" in chunk:
                tail = "\n".join(recent).encode("ascii", "replace").decode()
                raise RuntimeError(f"image build failed: {chunk['error']}\n{tail}")
            line = chunk.get("stream", "").rstrip()
            recent.extend(line.splitlines())
            if line.startswith("Step "):
                print(f"  {line[:150]}", flush=True)
        remove_older_images(self.client, tag)
        return tag

    def start(self) -> None:
        tag = self.image()
        internal = self.client.networks.create(f"{self.run_id}-internal", internal=True, labels=self.labels)
        edge = self.client.networks.create(f"{self.run_id}-edge", labels=self.labels)
        settings = ["shared_preload_libraries=pg_stat_statements" + (",auto_explain" if self.explain else "")]
        settings += ["pg_stat_statements.track=all", "max_connections=200", "log_connections=on"]
        settings += [f"log_line_prefix={LOG_PREFIX}"]
        if self.explain:
            settings += [
                "auto_explain.log_min_duration=0",
                "auto_explain.log_analyze=on",
                "auto_explain.log_buffers=on",
                "auto_explain.log_format=json",
            ]
        self.db = self.client.containers.run(
            config.POSTGRES_IMAGE,
            command=["postgres", *(arg for s in settings for arg in ("-c", s))],
            name=f"{self.run_id}-db",
            environment={"POSTGRES_PASSWORD": config.DB_PASSWORD},
            network=internal.name,
            labels=self.labels,
            detach=True,
            **limits("db"),
        )
        internal.disconnect(self.db)
        internal.connect(self.db, aliases=["db"])
        self._wait_for_db()
        self.psql(f"CREATE ROLE {config.DB_USER} LOGIN PASSWORD '{config.DB_PASSWORD}'", database="postgres")
        self.psql(f"CREATE DATABASE {config.DB_NAME} OWNER {config.DB_USER}", database="postgres")
        # Kept in the admin database: the app's own schema tooling (drizzle-kit push, for one) tries to
        # drop objects it does not know, so the app's database holds nothing of ScaleSight's.
        self.psql("CREATE EXTENSION pg_stat_statements", database=STATS_DATABASE)
        self._migrate(tag, internal.name)
        app = self.client.containers.run(
            tag,
            name=f"{self.run_id}-app",
            network=internal.name,
            labels=self.labels,
            detach=True,
            restart_policy={"Name": "on-failure"},  # e.g. after the memory limit kills it
            **limits("app"),
        )
        internal.disconnect(app)
        internal.connect(app, aliases=["app"])
        proxy = self.proxy = self.client.containers.run(
            config.NODE_IMAGE,
            command=["node", "-e", PROXY_JS],
            name=f"{self.run_id}-proxy",
            network=edge.name,
            ports={f"{PROXY_PORT}/tcp": ("127.0.0.1", None)},
            labels=self.labels,
            detach=True,
            **limits("proxy"),
        )
        internal.connect(proxy)
        proxy.reload()
        host_port = proxy.attrs["NetworkSettings"]["Ports"][f"{PROXY_PORT}/tcp"][0]["HostPort"]
        self.port = int(host_port)
        self.base_url = f"http://127.0.0.1:{self.port}"
        self.app = app
        self.wait_for_app()

    def cpu_ns(self) -> dict[str, int]:
        """CPU time each container has used so far, in nanoseconds."""
        return {
            role: container.stats(stream=False, one_shot=True)["cpu_stats"]["cpu_usage"]["total_usage"]
            for role, container in (("app", self.app), ("db", self.db), ("proxy", self.proxy))
        }

    def app_restarts(self) -> int:
        """How often Docker has restarted the app so far (it restarts after a crash or a memory kill)."""
        self.app.reload()
        return self.app.attrs["RestartCount"]

    def psql(self, sql: str, database: str = config.DB_NAME, user: str = config.DB_ADMIN) -> str:
        """Run SQL in the database container and return its unaligned output."""
        command = [
            "psql",
            "-X",
            "-q",
            "-A",
            "-t",
            "-v",
            "ON_ERROR_STOP=1",
            "-U",
            user,
            "-d",
            database,
            "-c",
            sql,
        ]
        code, output = self.db.exec_run(command)
        if code != 0:
            raise RuntimeError(f"psql failed: {output.decode(errors='replace').strip()}")
        return output.decode().strip()

    def put_file(self, name: str, data: bytes) -> str:
        """Copy a file into the database container's /tmp; returns its path there."""
        buffer = io.BytesIO()
        with tarfile.open(fileobj=buffer, mode="w") as tar:
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o644
            tar.addfile(info, io.BytesIO(data))
        self.db.put_archive("/tmp", buffer.getvalue())
        return f"/tmp/{name}"

    def db_logs(self, since: float) -> str:
        return self.db.logs(stdout=False, stderr=True, since=int(since)).decode(errors="replace")

    def _wait_for_db(self) -> None:
        deadline = time.monotonic() + config.READY_TIMEOUT_S
        # The image starts a temporary server for init first; the real one is up once a query
        # succeeds over TCP, which the init server does not listen on.
        probe = ["psql", "-h", "127.0.0.1", "-U", config.DB_ADMIN, "-c", "SELECT 1"]
        while self.db.exec_run(probe, environment={"PGPASSWORD": config.DB_PASSWORD})[0] != 0:
            if time.monotonic() > deadline:
                raise TimeoutError("database did not start")
            time.sleep(1)

    def _migrate(self, tag: str, network: str) -> None:
        for name in self.spec.sql_files:
            path = self.put_file(Path(name).name, (self.app_dir / name).read_bytes())
            code, output = self.db.exec_run(
                [
                    "psql",
                    "-X",
                    "-q",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-U",
                    config.DB_USER,
                    "-d",
                    config.DB_NAME,
                    "-f",
                    path,
                ]
            )
            if code != 0:
                raise RuntimeError(f"{name} failed: {output.decode(errors='replace').strip()}")
        if self.spec.migrate:
            print(f"creating tables: {self.spec.migrate}", flush=True)
            container = self.client.containers.run(
                tag,
                command=["sh", "-c", self.spec.migrate],
                name=f"{self.run_id}-migrate",
                network=network,
                labels=self.labels,
                detach=True,
                **limits("app"),
            )
            result = container.wait(timeout=config.READY_TIMEOUT_S)
            output = container.logs().decode(errors="replace").encode("ascii", "replace").decode()[-3000:]
            if result["StatusCode"] != 0:
                raise RuntimeError(f"migration failed:\n{output}")
            print("\n".join(f"  {line}" for line in output.strip().splitlines()[-15:]), flush=True)

    def wait_for_app(self) -> None:
        app = self.app
        deadline = time.monotonic() + config.READY_TIMEOUT_S
        while time.monotonic() < deadline:
            app.reload()
            if app.status == "exited":
                raise RuntimeError(f"app exited:\n{app.logs().decode(errors='replace')[-3000:]}")
            try:
                urllib.request.urlopen(self.base_url + "/", timeout=5)
                return
            except urllib.error.HTTPError:
                return  # any HTTP answer means the app is serving
            except (urllib.error.URLError, ConnectionError, TimeoutError):
                time.sleep(1)
        raise TimeoutError("app did not start")
