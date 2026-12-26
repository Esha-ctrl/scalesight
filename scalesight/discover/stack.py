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
PRISMA_PROVIDER = re.compile(r'datasource\s+\w+\s*\{[^}]*provider\s*=\s*"(\w+)"', re.S)
DRIZZLE_OTHER_DIALECT = re.compile(r"""from\s+["']drizzle-orm/(mysql|sqlite|singlestore|gel)-core["']""")


def detect_stack(app_dir: Path) -> Stack:
    """Frameworks and data libraries from package.json, plus anything v1 cannot check."""
    dependencies: set[str] = set()
    for manifest in (p for p in app_files(app_dir, ("package.json",)) if p.name == "package.json"):
        data = json.loads(manifest.read_text(encoding="utf-8"))
        dependencies |= set(data.get("dependencies", {})) | set(data.get("devDependencies", {}))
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
