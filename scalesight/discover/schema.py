"""Database schema from Prisma schema files, Drizzle pgTable definitions, or SQL migrations."""

import re
from pathlib import Path

from tree_sitter import Node

from scalesight.discover.syntax import (
    SOURCE_SUFFIXES,
    app_files,
    declarations,
    declarators,
    parse,
    text,
    unquote,
    walk,
)
from scalesight.models import Column, ForeignKey, Index, Schema, Table


def load_schema(app_dir: Path) -> Schema:
    """The app's tables. SQL files are read only when there is no Prisma or Drizzle schema,
    because those ORMs also write migrations that describe the same tables."""
    app_dir = app_dir.resolve()
    tables = _prisma_tables(app_files(app_dir, (".prisma",))) + _drizzle_tables(
        app_files(app_dir, SOURCE_SUFFIXES)
    )
    return Schema(tables=tables or _sql_tables(app_files(app_dir, (".sql",))))


def accessors(schema: Schema) -> dict[str, str]:
    """Client accessor -> Table.model: Prisma lower-cases the first letter ("orderItem"), Drizzle keeps it."""
    return {t.model[0].lower() + t.model[1:]: t.model for t in schema.tables}


# Prisma

PRISMA_COMMENT = re.compile(r'("(?:[^"\\]|\\.)*")|//.*')  # keeps "//" inside strings, e.g. URLs
PRISMA_BLOCK = re.compile(r"^\s*(model|enum|type|view)\s+(\w+)\s*\{(.*?)^\s*\}", re.M | re.S)
PRISMA_FIELD = re.compile(r"^\s*(\w+)\s+(\w+)(\[\]|)(\?|)(.*)$")
PRISMA_BLOCK_KEY = re.compile(r"@@(id|unique|index)\(\s*(?:fields:\s*)?\[([^\]]*)\]")


def _prisma_tables(files: list[Path]) -> list[Table]:
    source = "\n".join(PRISMA_COMMENT.sub(lambda m: m[1] or "", f.read_text(encoding="utf-8")) for f in files)
    bodies = {name: body for kind, name, body in PRISMA_BLOCK.findall(source) if kind == "model"}
    tables = {name: _prisma_mapped(body, "@@map") or name for name, body in bodies.items()}
    columns = {
        model: {
            f: _prisma_mapped(attrs, "@map") or f
            for f, type_, *_, attrs in _prisma_fields(body)
            if type_ not in bodies
        }
        for model, body in bodies.items()
    }
    return [_prisma_table(model, body, tables, columns) for model, body in bodies.items()]


def _prisma_table(model: str, body: str, tables: dict[str, str], columns: dict[str, dict[str, str]]) -> Table:
    db = columns[model]
    table = Table(name=tables[model], model=model, columns=[], primary_key=[], indexes=[], foreign_keys=[])
    for field, type_, is_list, optional, attrs in _prisma_fields(body):
        if type_ in tables:
            fields, references = _prisma_list(attrs, "fields"), _prisma_list(attrs, "references")
            if fields:
                table.foreign_keys.append(
                    ForeignKey(
                        columns=[db[f] for f in fields],
                        references_table=tables[type_],
                        references_columns=[columns[type_][f] for f in references],
                    )
                )
            continue
        table.columns.append(
            Column(field=field, name=db[field], type=type_ + is_list, nullable=bool(optional))
        )
        if re.search(r"@id\b", attrs):
            table.primary_key.append(db[field])
        if re.search(r"@unique\b", attrs):
            table.indexes.append(Index(columns=[db[field]], unique=True))
    for kind, names in PRISMA_BLOCK_KEY.findall(body):
        key = [db[f] for f in _prisma_names(names)]
        if kind == "id":
            table.primary_key = key
        else:
            table.indexes.append(Index(columns=key, unique=kind == "unique"))
    return table


def _prisma_fields(body: str) -> list[tuple[str, ...]]:
    return [m.groups() for line in body.splitlines() if (m := PRISMA_FIELD.match(line))]


def _prisma_mapped(source: str, attribute: str) -> str | None:
    match = re.search(attribute + r'\(\s*(?:name:\s*)?"([^"]+)"', source)
    return match[1] if match else None


def _prisma_list(attrs: str, key: str) -> list[str]:
    match = re.search(key + r":\s*\[([^\]]*)\]", attrs)
    return _prisma_names(match[1]) if match else []


def _prisma_names(listed: str) -> list[str]:
    """Field names from a Prisma list such as `a, b(sort: Desc)`."""
    return [n.strip() for n in re.sub(r"\([^)]*\)", "", listed).split(",") if n.strip()]


# Drizzle

DRIZZLE_INDEXES = {"index": False, "uniqueIndex": True, "unique": True}


def _drizzle_tables(files: list[Path]) -> list[Table]:
    definitions = {}  # table variable -> pgTable(...) arguments
    for path in files:
        for declaration in declarations(parse(path)):
            for target, value in declarators(declaration):
                if (
                    value is not None
                    and value.type == "call_expression"
                    and text(value.child_by_field_name("function")) == "pgTable"
                ):
                    definitions[text(target)] = value.child_by_field_name("arguments").named_children
    columns = {
        model: {f: _drizzle_column(f, v)[0].name for f, v in _drizzle_column_nodes(arguments)}
        for model, arguments in definitions.items()
    }
    names = {model: unquote(arguments[0]) for model, arguments in definitions.items()}
    return [_drizzle_table(model, arguments, names, columns) for model, arguments in definitions.items()]


def _drizzle_column_nodes(arguments: list[Node]) -> list[tuple[str, Node]]:
    if len(arguments) < 2 or arguments[1].type != "object":
        return []
    return [
        (text(p.child_by_field_name("key")), p.child_by_field_name("value"))
        for p in arguments[1].named_children
        if p.type == "pair"
    ]


def _chain(node: Node) -> tuple[Node, dict[str, Node]]:
    """Root call and method calls of `integer("x").notNull().references(...)`: (root, {method: call})."""
    methods = {}
    while node.type == "call_expression" and node.child_by_field_name("function").type == "member_expression":
        methods[text(node.child_by_field_name("function").child_by_field_name("property"))] = node
        node = node.child_by_field_name("function").child_by_field_name("object")
    return node, methods


def _drizzle_column(field: str, node: Node) -> tuple[Column, dict[str, Node]]:
    root, methods = _chain(node)
    arguments = root.child_by_field_name("arguments").named_children if root.type == "call_expression" else []
    name = unquote(arguments[0]) if arguments and arguments[0].type == "string" else field
    kind = text(root.child_by_field_name("function")) if root.type == "call_expression" else text(root)
    nullable = not ({"notNull", "primaryKey"} & methods.keys())
    return Column(field=field, name=name, type=kind, nullable=nullable), methods


def _drizzle_table(
    model: str, arguments: list[Node], names: dict[str, str], columns: dict[str, dict[str, str]]
) -> Table:
    db = columns[model]
    table = Table(name=names[model], model=model, columns=[], primary_key=[], indexes=[], foreign_keys=[])
    for field, node in _drizzle_column_nodes(arguments):
        column, methods = _drizzle_column(field, node)
        table.columns.append(column)
        if "primaryKey" in methods:
            table.primary_key.append(column.name)
        if "unique" in methods:
            table.indexes.append(Index(columns=[column.name], unique=True))
        if "references" in methods:
            target = _referenced(methods["references"], names, columns)
            if target:
                table.foreign_keys.append(
                    ForeignKey(
                        columns=[column.name], references_table=target[0], references_columns=[target[1]]
                    )
                )
    for call in walk(arguments[2]) if len(arguments) > 2 else []:
        if call.type != "call_expression":
            continue
        function = call.child_by_field_name("function")
        listed = [db[_field(m)] for m in walk(call.child_by_field_name("arguments")) if _field(m) in db]
        if function.type == "member_expression" and text(function.child_by_field_name("property")) == "on":
            root = _chain(function.child_by_field_name("object"))[0]
            kind = text(root.child_by_field_name("function")) if root.type == "call_expression" else ""
            if kind in DRIZZLE_INDEXES:
                table.indexes.append(Index(columns=listed, unique=DRIZZLE_INDEXES[kind]))
        elif text(function) == "primaryKey":
            table.primary_key = listed
    return table


def _field(node: Node) -> str | None:
    """`t.userId` -> "userId"."""
    return text(node.child_by_field_name("property")) if node.type == "member_expression" else None


def _referenced(
    call: Node, names: dict[str, str], columns: dict[str, dict[str, str]]
) -> tuple[str, str] | None:
    """`.references(() => users.id)` -> ("users", "id") as database names."""
    for node in walk(call.child_by_field_name("arguments")):
        if node.type == "member_expression":
            owner, field = text(node.child_by_field_name("object")), _field(node)
            if owner in names and field in columns[owner]:
                return names[owner], columns[owner][field]
    return None


# SQL migrations

SQL_COMMENTS = re.compile(r"--[^\n]*|/\*.*?\*/|\$(\w*)\$.*?\$\1\$", re.S)
SQL_NAME = r'((?:"[^"]+"|\w+)(?:\.(?:"[^"]+"|\w+))?)'
CREATE_TABLE = re.compile(
    rf"create\s+(?:unlogged\s+)?table\s+(?:if\s+not\s+exists\s+)?{SQL_NAME}\s*\((.*)\)", re.I | re.S
)
CREATE_INDEX = re.compile(
    rf"create\s+(unique\s+)?index\s+(?:concurrently\s+)?(?:if\s+not\s+exists\s+)?(?:{SQL_NAME}\s+)?on\s+(?:only\s+)?{SQL_NAME}"
    r"\s*(?:using\s+\w+\s*)?\((.*)\)",
    re.I | re.S,
)
ALTER_TABLE = re.compile(rf"alter\s+table\s+(?:if\s+exists\s+)?(?:only\s+)?{SQL_NAME}\s+(.*)", re.I | re.S)
CONSTRAINT = re.compile(
    r"(?:constraint\s+\S+\s+)?(primary\s+key|unique|foreign\s+key)\s*\(([^)]*)\)(.*)", re.I | re.S
)
REFERENCES = re.compile(rf"references\s+{SQL_NAME}\s*(?:\(([^)]*)\))?", re.I)
TYPE_END = re.compile(
    r"\s(?:not|null|primary|unique|references|default|check|constraint|generated|collate)\b", re.I
)


def _sql_tables(files: list[Path]) -> list[Table]:
    tables: dict[str, Table] = {}
    source = SQL_COMMENTS.sub(" ", "\n".join(f.read_text(encoding="utf-8") for f in files))
    for statement in source.split(";"):
        if match := CREATE_TABLE.search(statement):
            table = tables[_sql_name(match[1])] = Table(
                name=_sql_name(match[1]),
                model=_sql_name(match[1]),
                columns=[],
                primary_key=[],
                indexes=[],
                foreign_keys=[],
            )
            for item in _top_level_split(match[2]):
                _sql_table_item(table, item)
        elif (match := CREATE_INDEX.search(statement)) and _sql_name(match[3]) in tables:
            columns = [_sql_name(c.split()[0]) for c in _top_level_split(match[4]) if c.split()]
            tables[_sql_name(match[3])].indexes.append(Index(columns=columns, unique=bool(match[1])))
        elif (match := ALTER_TABLE.search(statement)) and _sql_name(match[1]) in tables:
            for action in _top_level_split(match[2]):
                action = re.sub(
                    r"^add\s+(?:column\s+(?:if\s+not\s+exists\s+)?)?", "", action.strip(), flags=re.I
                )
                _sql_table_item(tables[_sql_name(match[1])], action)
    for table in tables.values():
        for key in table.foreign_keys:
            if not key.references_columns and key.references_table in tables:
                key.references_columns = tables[key.references_table].primary_key
    return list(tables.values())


def _sql_table_item(table: Table, item: str) -> None:
    """Apply one column definition or table constraint from CREATE TABLE or ALTER TABLE ... ADD."""
    item = item.strip()
    if match := CONSTRAINT.match(item):
        kind, columns = match[1].lower().split()[0], [_sql_name(c) for c in match[2].split(",")]
        if kind == "primary":
            table.primary_key = columns
        elif kind == "unique":
            table.indexes.append(Index(columns=columns, unique=True))
        elif reference := REFERENCES.search(match[3]):
            table.foreign_keys.append(_sql_foreign_key(columns, reference))
        return
    words = item.split(None, 1)
    if len(words) < 2 or words[0].lower() in ("check", "exclude", "drop", "alter", "rename", "constraint"):
        return
    name, rest = _sql_name(words[0]), words[1]
    type_end = TYPE_END.search(" " + rest)
    table.columns.append(
        Column(
            field=name,
            name=name,
            type=(rest[: type_end.start()] if type_end else rest).strip().lower(),
            nullable=not re.search(r"\bnot\s+null\b|\bprimary\s+key\b", rest, re.I),
        )
    )
    if re.search(r"\bprimary\s+key\b", rest, re.I):
        table.primary_key = [name]
    if re.search(r"\bunique\b", rest, re.I):
        table.indexes.append(Index(columns=[name], unique=True))
    if reference := REFERENCES.search(rest):
        table.foreign_keys.append(_sql_foreign_key([name], reference))


def _sql_foreign_key(columns: list[str], reference: re.Match) -> ForeignKey:
    # Without a column list the key points at the referenced primary key; _sql_tables fills that in.
    referenced = [_sql_name(c) for c in reference[2].split(",")] if reference[2] else []
    return ForeignKey(
        columns=columns, references_table=_sql_name(reference[1]), references_columns=referenced
    )


def _sql_name(name: str) -> str:
    """Unquoted name without a `public.` schema prefix."""
    name = name.strip()
    if name.lower().startswith(("public.", '"public".')):
        name = name.split(".", 1)[1]
    return name.strip('"')


def _top_level_split(body: str) -> list[str]:
    """Split on commas that are not inside parentheses."""
    parts, depth, start = [], 0, 0
    for i, char in enumerate(body):
        depth += {"(": 1, ")": -1}.get(char, 0)
        if char == "," and depth == 0:
            parts.append(body[start:i])
            start = i + 1
    return [p for p in [*parts, body[start:]] if p.strip()]
