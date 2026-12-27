"""Which frameworks and database libraries an app uses, and whether v1 supports it."""

import json
import re
from pathlib import Path

from scalesight.discover.syntax import SOURCE_SUFFIXES, app_files
from scalesight.models import Stack

FRAMEWORKS = {"next": "Next.js", "express": "Express"}
DATA_ACCESS = {"@prisma/client": "Prisma", "prisma": "Prisma", "drizzle-orm": "Drizzle", "pg": "pg"}
NOT_SUPPORTED = {
    "@supabase/supabase-js": "Supabase client",
    "mongoose": "MongoDB (mongoose)",
    "mongodb": "MongoDB",
    "mysql": "MySQL",
    "mysql2": "MySQL",
    "sqlite3": "SQLite",
    "better-sqlite3": "SQLite",
    "sequelize": "Sequelize",
    "typeorm": "TypeORM",
    "knex": "Knex",
    "@mikro-orm/core": "MikroORM",
    "postgres": "postgres.js",
    "fastify": "Fastify",
    "@nestjs/core": "NestJS",
    "koa": "Koa",
    "hono": "Hono",
}
BACKUP_FILES = (".yml", ".yaml", ".sh", "Dockerfile", ".tf")
BACKUP_WORDS = re.compile(r"pg_dump(?:all)?|pg_basebackup|pgbackrest|wal-g|barman|\bbackups?\b", re.I)
ENV_TEMPLATES = (".env.example", ".env.sample", ".env.template")
MANAGED_HOSTS = {
    "neon.tech": "Neon",
    "supabase.co": "Supabase",
    "supabase.com": "Supabase",
    "rds.amazonaws.com": "Amazon RDS",
    "render.com": "Render",
    "railway.app": "Railway",
    "rlwy.net": "Railway",
    "aivencloud.com": "Aiven",
    "ondigitalocean.com": "DigitalOcean",
    "azure.com": "Azure",
    "cloudsql": "Google Cloud SQL",
    "prisma.io": "Prisma Postgres",
}
PRISMA_PROVIDER = re.compile(r'datasource\s+\w+\s*\{[^}]*provider\s*=\s*"(\w+)"', re.S)
DRIZZLE_OTHER_DIALECT = re.compile(r"""from\s+["']drizzle-orm/(mysql|sqlite|singlestore|gel)-core["']""")


def manifests(app_dir: Path) -> list[dict]:
    """Every package.json in the app, parsed."""
    files = (p for p in app_files(app_dir, ("package.json",)) if p.name == "package.json")
    return [json.loads(p.read_text(encoding="utf-8")) for p in files]


def package_dependencies(app_dir: Path) -> set[str]:
    return {
        name
        for m in manifests(app_dir)
        for key in ("dependencies", "devDependencies")
        for name in m.get(key, {})
    }


def backup_hints(app_dir: Path) -> list[str]:
    """Signs of database backups (dump tools in scripts, compose files or CI) or of a managed database,
    whose provider keeps backups. Only templates such as .env.example are read, never .env itself."""
    hints = []
    for file in app_files(app_dir, BACKUP_FILES):
        if match := BACKUP_WORDS.search(file.read_text(encoding="utf-8", errors="replace")):
            hints.append(f"{file.relative_to(app_dir).as_posix()}: {match[0]}")
    for manifest in manifests(app_dir):
        for name, script in manifest.get("scripts", {}).items():
            if match := BACKUP_WORDS.search(script):
                hints.append(f"package.json script {name}: {match[0]}")
    for template in (app_dir / name for name in ENV_TEMPLATES):
        if template.is_file():
            text = template.read_text(encoding="utf-8", errors="replace")
            hints += [
                f"{template.name}: managed database ({p})"
                for host, p in MANAGED_HOSTS.items()
                if host in text
            ]
    return hints


def detect_stack(app_dir: Path) -> Stack:
    """Frameworks and data libraries from package.json, plus anything v1 cannot check."""
    dependencies = package_dependencies(app_dir)
    frameworks = sorted({FRAMEWORKS[d] for d in dependencies & FRAMEWORKS.keys()})
    data_access = sorted({DATA_ACCESS[d] for d in dependencies & DATA_ACCESS.keys()})
    unsupported = sorted({NOT_SUPPORTED[d] for d in dependencies & NOT_SUPPORTED.keys()})
    for schema in app_files(app_dir, (".prisma",)):
        provider = PRISMA_PROVIDER.search(schema.read_text(encoding="utf-8"))
        if provider and provider[1] != "postgresql":
            unsupported.append(f"Prisma with {provider[1]}")
    if "Drizzle" in data_access:
        for source in app_files(app_dir, SOURCE_SUFFIXES):
            if dialect := DRIZZLE_OTHER_DIALECT.search(source.read_text(encoding="utf-8", errors="replace")):
                unsupported.append(f"Drizzle with {dialect[1]}")
                break
    if not frameworks:
        unsupported.append("no Next.js or Express back end found")
    if not data_access:
        unsupported.append("no Prisma, Drizzle or pg database access found")
    return Stack(
        frameworks=frameworks,
        data_access=data_access,
        unsupported=unsupported,
        supported=bool(frameworks and data_access),
    )
