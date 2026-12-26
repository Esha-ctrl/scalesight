"""Seeded test data: every table gets the same number of rows, generated from the live schema.

Values in key and unique columns come from the row number alone, so foreign keys can point at
existing rows and unique constraints hold; other values come from a seeded random generator.
"""

import csv
import io
import json
import random
import re
import uuid
import zlib
from collections.abc import Iterator
from datetime import datetime, timedelta

from pydantic import BaseModel
from tqdm import tqdm

from scalesight import config

WORDS = "alpha beta gamma delta order item user post note blue green fast quiet local".split()
EPOCH = datetime(2025, 1, 1)
CHUNK_ROWS = 100_000

INTROSPECT = r"""
SELECT coalesce(json_agg(t ORDER BY t.name), '[]') FROM (
  SELECT c.relname AS name,
    (SELECT json_agg(json_build_object(
        'name', a.attname, 'type', format_type(a.atttypid, a.atttypmod), 'not_null', a.attnotnull,
        'has_default', a.atthasdef OR a.attidentity <> '', 'generated', a.attgenerated <> '',
        'labels', (SELECT json_agg(e.enumlabel ORDER BY e.enumsortorder)
                   FROM pg_enum e WHERE e.enumtypid = a.atttypid)
      ) ORDER BY a.attnum)
     FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped) AS columns,
    (SELECT coalesce(json_agg((
        SELECT json_agg(a.attname ORDER BY k.n)
        FROM unnest(i.indkey) WITH ORDINALITY k(attnum, n)
        JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum = k.attnum)), '[]')
     FROM pg_index i WHERE i.indrelid = c.oid AND i.indisunique) AS unique_keys,
    (SELECT coalesce(json_agg(json_build_object(
        'columns', (SELECT json_agg(a.attname ORDER BY k.n)
                    FROM unnest(f.conkey) WITH ORDINALITY k(attnum, n)
                    JOIN pg_attribute a ON a.attrelid = f.conrelid AND a.attnum = k.attnum),
        'table', r.relname,
        'ref_columns', (SELECT json_agg(a.attname ORDER BY k.n)
                        FROM unnest(f.confkey) WITH ORDINALITY k(attnum, n)
                        JOIN pg_attribute a ON a.attrelid = f.confrelid AND a.attnum = k.attnum))), '[]')
     FROM pg_constraint f JOIN pg_class r ON r.oid = f.confrelid
     WHERE f.conrelid = c.oid AND f.contype = 'f') AS foreign_keys
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname = 'public' AND c.relkind IN ('r', 'p')
    AND c.relname NOT LIKE '\_prisma%' AND c.relname NOT LIKE '\_\_drizzle%'
) t
"""


class LiveColumn(BaseModel):
    name: str
    type: str
    not_null: bool
    has_default: bool
    generated: bool
    labels: list[str] | None


class LiveForeignKey(BaseModel):
    columns: list[str]
    table: str
    ref_columns: list[str]


class LiveTable(BaseModel):
    name: str
    columns: list[LiveColumn]
    unique_keys: list[list[str]]
    foreign_keys: list[LiveForeignKey]


def introspect(run) -> list[LiveTable]:
    """The tables as they exist in the database, created by the app's own tooling."""
    return [LiveTable(**t) for t in json.loads(run.psql(INTROSPECT))]


def seed(run, rows: int) -> list[LiveTable]:
    """Empty every table, then load `rows` rows into each, parents before children."""
    tables = _parents_first(introspect(run))
    if tables:
        run.psql("TRUNCATE " + ", ".join(_quote(t.name) for t in tables) + " RESTART IDENTITY CASCADE")
    by_name = {t.name: t for t in tables}
    for table in tqdm(tables, desc=f"seeding {rows:,} rows per table", unit="table"):
        columns = [c for c in table.columns if not c.generated and _fillable(c)]
        names = ", ".join(_quote(c.name) for c in columns)
        for chunk in csv_chunks(table, columns, rows, by_name):
            path = run.put_file(f"{table.name}.csv", chunk)
            run.psql(f"COPY {_quote(table.name)} ({names}) FROM '{path}' WITH (FORMAT csv, NULL '\\N')")
        for column in columns:
            sequence = f"pg_get_serial_sequence('{_quote(table.name)}', '{column.name}')"
            run.psql(f"SELECT setval(s, {rows}) FROM {sequence} s WHERE s IS NOT NULL")
    run.psql("ANALYZE")
    return tables


def csv_chunks(
    table: LiveTable, columns: list[LiveColumn], rows: int, tables: dict[str, LiveTable]
) -> Iterator[bytes]:
    """The table's rows as CSV, CHUNK_ROWS rows at a time so memory stays small at any size."""
    rng = random.Random(config.SEED + zlib.crc32(table.name.encode()))
    unique_columns = {c for key in table.unique_keys for c in key}
    references = {c: (fk, i) for fk in table.foreign_keys for i, c in enumerate(fk.columns)}
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    for row in range(rows):
        parents: dict[str, int] = {}  # one parent row per foreign key, shared by its columns
        values = []
        for column in columns:
            if column.name in references:
                fk, position = references[column.name]
                if fk.table not in tables or fk.table == table.name:
                    values.append("\\N" if not column.not_null else value(column, row, unique=True))
                    continue
                key = ",".join(fk.columns)
                if key not in parents:
                    # A unique foreign key (one-to-one, or part of a unique key) needs distinct parents.
                    parents[key] = row % rows if set(fk.columns) & unique_columns else rng.randrange(rows)
                parent = tables[fk.table]
                ref = next(c for c in parent.columns if c.name == fk.ref_columns[position])
                values.append(value(ref, parents[key], unique=True))
            else:
                values.append(value(column, row, column.name in unique_columns, rng))
        writer.writerow(values)
        if (row + 1) % CHUNK_ROWS == 0 or row + 1 == rows:
            yield buffer.getvalue().encode()
            buffer.seek(0)
            buffer.truncate()


def value(column: LiveColumn, row: int, unique: bool, rng: random.Random | None = None) -> str:
    """CSV text for one cell. Unique values depend on the row number only; others use `rng`."""
    kind = column.type.lower()
    pick = (lambda n: row % n) if unique or rng is None else rng.randrange
    if column.labels:
        return column.labels[pick(len(column.labels))]
    if kind in ("integer", "bigint", "smallint", "serial", "bigserial"):
        return str(row + 1 if unique else pick(30_000 if kind == "smallint" else 1_000_000))
    if kind.startswith(("numeric", "double", "real", "money")):
        return f"{row + 1 if unique else pick(100_000) / 100:.2f}"
    if kind == "boolean":
        return "t" if pick(2) else "f"
    if kind == "uuid":
        return str(uuid.UUID(int=zlib.crc32(column.name.encode()) << 64 | row))
    if kind.startswith(("timestamp", "date")):
        moment = EPOCH + timedelta(seconds=row * 31 if unique else pick(365 * 86_400))
        return moment.date().isoformat() if kind == "date" else moment.isoformat()
    if kind.startswith(("json", "jsonb")):
        return "{}"
    if kind.endswith("[]"):
        return "{}"
    if kind.startswith(("text", "character", "varchar", "citext")):
        length = int(match[1]) if (match := re.search(r"\((\d+)\)", kind)) else 200
        if unique:
            return f"{column.name}-{row}"[:length]
        words = " ".join(WORDS[pick(len(WORDS))] for _ in range(3 + pick(20)))
        return words[:length]
    if not column.not_null:
        return "\\N"
    raise ValueError(f"no generator for column {column.name} of type {column.type}")


def _fillable(column: LiveColumn) -> bool:
    """Columns of unknown types are left to their default or NULL rather than guessed."""
    try:
        value(column, 0, unique=True)
        return True
    except ValueError:
        if column.has_default or not column.not_null:
            return False
        raise


def _parents_first(tables: list[LiveTable]) -> list[LiveTable]:
    by_name, ordered, visiting = {t.name: t for t in tables}, [], set()

    def visit(table: LiveTable) -> None:
        if table in ordered or table.name in visiting:
            return
        visiting.add(table.name)
        for fk in table.foreign_keys:
            if fk.table in by_name and fk.table != table.name:
                visit(by_name[fk.table])
        ordered.append(table)

    for table in tables:
        visit(table)
    return ordered


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'
