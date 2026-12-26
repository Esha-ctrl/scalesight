"""Map handlers to the queries they can run (Prisma, Drizzle, pg), following calls into the app's files."""

import re
from pathlib import Path

from tree_sitter import Node

from scalesight.discover.syntax import (
    FUNCTION_TYPES,
    Span,
    code_ref,
    declarators,
    resolve,
    resolve_callee,
    span,
    text,
    unquote,
    walk,
)
from scalesight.models import CodeRef, QueryCall

PRISMA_OPERATIONS = {
    "findUnique",
    "findUniqueOrThrow",
    "findFirst",
    "findFirstOrThrow",
    "findMany",
    "create",
    "createMany",
    "createManyAndReturn",
    "update",
    "updateMany",
    "upsert",
    "delete",
    "deleteMany",
    "count",
    "aggregate",
    "groupBy",
}
PRISMA_RAW = {"$queryRaw", "$queryRawUnsafe", "$executeRaw", "$executeRawUnsafe"}
DRIZZLE_STARTS = {"select", "selectDistinct", "selectDistinctOn", "insert", "update", "delete"}
DRIZZLE_TABLE_METHODS = {"from", "insert", "update", "delete"}
SQL_START = re.compile(r"\s*\(?\s*(select|insert|update|delete|with)\b", re.I)
SQL_TABLE = re.compile(r'\b(?:from|into|update)\s+((?:"[^"]+"|\w+)(?:\.(?:"[^"]+"|\w+))?)', re.I)
SQL_JOIN = re.compile(r"\bjoin\b", re.I)
SQL_WHERE = re.compile(
    r"\bwhere\b(.*?)(?:\border\s+by\b|\bgroup\s+by\b|\blimit\b|\breturning\b|\boffset\b|$)", re.I | re.S
)
SQL_ORDER = re.compile(r"\border\s+by\b(.*?)(?:\blimit\b|\boffset\b|\bfetch\b|$)", re.I | re.S)
SQL_COMPARED = re.compile(
    r'((?:"[^"]+"|[a-z_]\w*)(?:\.(?:"[^"]+"|[a-z_]\w*))?)\s*'
    r"(?:=|<>|!=|<=|>=|<|>|\bin\b|\blike\b|\bilike\b|\bis\b|\bbetween\b)",
    re.I,
)
LOOP_TYPES = {"for_statement", "for_in_statement", "while_statement", "do_statement"}
ITERATION_METHODS = {"map", "forEach", "flatMap", "filter", "reduce", "some", "every", "find", "findIndex"}


def handler_queries(
    handler: Node,
    path: Path,
    app_dir: Path,
    accessors: dict[str, str],
    skip: frozenset[Span] = frozenset(),
) -> list[QueryCall]:
    """Queries in `handler` (outside `skip`) and in the app functions it calls, in file and line order.

    `accessors` maps client accessors to Table.model, e.g. {"orderItem": "OrderItem", "users": "users"}.
    """
    models = set(accessors.values())
    queries, seen = [], set()
    pending: list[tuple[Node, Path, frozenset[Span], CodeRef | None]] = [(handler, path, skip, None)]
    while pending:
        node, file_path, node_skip, outer_loop = pending.pop()
        if (file_path, span(node), outer_loop is None) in seen:
            continue
        seen.add((file_path, span(node), outer_loop is None))
        file = file_path.relative_to(app_dir).as_posix()
        for call in walk(node, node_skip):
            if call.type != "call_expression":
                continue
            loop_node = _enclosing_loop(call, node)
            loop = code_ref(loop_node, file) if loop_node else outer_loop
            query = (
                _prisma(call, accessors, file)
                or _drizzle(call, models, file)
                or _pg(call, file, file_path, app_dir)
            )
            if query:
                query.loop = loop
                queries.append(query)
            callee = resolve_callee(call.child_by_field_name("function"), file_path, app_dir)
            if callee and callee[0].type in (*FUNCTION_TYPES, "call_expression"):
                pending.append((*callee, frozenset(), loop))
            for argument in _arguments(call):
                callback = resolve_callee(argument, file_path, app_dir)
                if callback and callback[0].type in FUNCTION_TYPES:
                    pending.append((*callback, frozenset(), loop))
    return sorted(queries, key=lambda q: (q.code_ref.file, q.code_ref.start_line))


def _enclosing_loop(node: Node, root: Node) -> Node | None:
    """Innermost loop body or iteration callback (`items.map(async (i) => ...)`) holding `node`,
    looking no further out than `root`."""
    child, current = node, node.parent
    while current is not None and span(child) != span(root):
        if current.type in LOOP_TYPES and current.child_by_field_name("body") == child:
            return current
        if child.type in FUNCTION_TYPES and current.type == "arguments":
            iteration = current.parent
            member = _member(iteration) if iteration.type == "call_expression" else None
            if member and member[0] in ITERATION_METHODS:
                return iteration
        child, current = current, current.parent
    return None


def _arguments(call: Node) -> list[Node]:
    arguments = call.child_by_field_name("arguments")
    return [a for a in arguments.named_children if a.type != "comment"] if arguments else []


def _member(call: Node) -> tuple[str, Node] | None:
    """(method name, receiver) when the call is `receiver.method(...)`."""
    function = call.child_by_field_name("function")
    if function.type != "member_expression":
        return None
    return text(function.child_by_field_name("property")), function.child_by_field_name("object")


def _prisma(call: Node, accessors: dict[str, str], file: str) -> QueryCall | None:
    """`prisma.user.findMany(...)`, `prisma.$queryRaw`...``; also Drizzle's `db.query.users.findMany(...)`."""
    if (member := _member(call)) is None:
        return None
    operation, receiver = member
    if operation in PRISMA_RAW:
        arguments = call.child_by_field_name("arguments")
        raw = arguments if arguments.type == "template_string" else (_arguments(call) or [None])[0]
        sql = unquote(raw) if raw is not None and raw.type in ("string", "template_string") else None
        return _sql_query("prisma", operation, sql, call, file)
    if operation not in PRISMA_OPERATIONS or receiver.type != "member_expression":
        return None
    model = accessors.get(text(receiver.child_by_field_name("property")))
    if model is None:
        return None
    owner = receiver.child_by_field_name("object")
    relational = owner.type == "member_expression" and text(owner.child_by_field_name("property")) == "query"
    options = _object_members(_arguments(call)[0]) if _arguments(call) else {}
    if relational:
        filters, sorts = (_member_fields(options.get(k), {model}) for k in ("where", "orderBy"))
    else:
        filters, sorts = (
            _prisma_where_fields(options.get("where")),
            _prisma_order_fields(options.get("orderBy")),
        )
    return QueryCall(
        library="drizzle" if relational else "prisma",
        model=model,
        operation=operation,
        args=list(options),
        filters=filters,
        sorts=sorts,
        code_ref=code_ref(call, file),
    )


def _object_members(node: Node) -> dict[str, Node]:
    """Key -> value of an object literal; a shorthand property is its own value."""
    if node.type != "object":
        return {}
    members = {}
    for prop in node.named_children:
        if prop.type == "pair":
            members[unquote(prop.child_by_field_name("key"))] = prop.child_by_field_name("value")
        elif prop.type == "shorthand_property_identifier":
            members[text(prop)] = prop
    return members


def _prisma_where_fields(where: Node | None) -> list[str]:
    """Fields a Prisma `where` filters on, looking inside AND / OR / NOT."""
    if where is None:
        return []
    fields = []
    for key, value in _object_members(where).items():
        if key in ("AND", "OR", "NOT"):
            for part in value.named_children if value.type == "array" else [value]:
                fields += _prisma_where_fields(part)
        else:
            fields.append(key)
    return fields


def _prisma_order_fields(order: Node | None) -> list[str]:
    if order is None:
        return []
    parts = order.named_children if order.type == "array" else [order]
    return [key for part in parts for key in _object_members(part)]


def _member_fields(node: Node | None, owners: set[str]) -> list[str]:
    """Fields read as `owner.field` under `node`, e.g. `eq(posts.authorId, id)` -> ["authorId"].

    Callback parameters count as owners, as in Drizzle's `where: (posts, { eq }) => eq(posts.id, 1)`.
    """
    if node is None:
        return []
    for function in walk(node):
        parameters = function.child_by_field_name("parameters") if function.type == "arrow_function" else None
        if parameters is not None and parameters.named_children:
            owners = owners | {text(parameters.named_children[0])}
    return [
        text(member.child_by_field_name("property"))
        for member in walk(node)
        if member.type == "member_expression" and text(member.child_by_field_name("object")) in owners
    ]


def _drizzle(call: Node, models: set[str], file: str) -> QueryCall | None:
    """The outermost call of a builder chain such as `db.select().from(users).where(...).limit(10)`."""
    parent = call.parent
    if parent.type == "member_expression" and parent.parent.type == "call_expression":
        return None  # an inner link of a longer chain
    methods, table, clauses = [], None, {}
    node = call
    while node.type == "call_expression" and (member := _member(node)):
        method, receiver = member
        methods.append(method)
        arguments = _arguments(node)
        if method in DRIZZLE_TABLE_METHODS and arguments and arguments[0].type == "identifier":
            table = text(arguments[0])
        clauses.setdefault(method, node.child_by_field_name("arguments"))
        node = receiver
    methods.reverse()
    if not methods or methods[0] not in DRIZZLE_STARTS or table not in models:
        return None
    return QueryCall(
        library="drizzle",
        model=table,
        operation=methods[0],
        args=methods[1:],
        filters=_member_fields(clauses.get("where"), {table}),
        sorts=_member_fields(clauses.get("orderBy"), {table}),
        code_ref=code_ref(call, file),
    )


def _pg(call: Node, file: str, path: Path, app_dir: Path) -> QueryCall | None:
    """`pool.query("SELECT ...")` or `client.query({ text: "SELECT ..." })` with SQL the code spells out."""
    member, arguments = _member(call), _arguments(call)
    if member is None or member[0] != "query" or not arguments:
        return None
    statement = arguments[0]
    if statement.type == "object":
        statement = next(
            (
                p.child_by_field_name("value")
                for p in statement.named_children
                if p.type == "pair" and text(p.child_by_field_name("key")) == "text"
            ),
            None,
        )
    sql = _string_value(statement, path, app_dir) if statement is not None else None
    if not sql or not (start := SQL_START.match(sql)):
        return None
    return _sql_query("pg", start[1].lower(), sql, call, file)


def _sql_query(library: str, operation: str, sql: str | None, call: Node, file: str) -> QueryCall:
    table, filters, sorts = sql_shape(sql) if sql else (None, [], [])
    return QueryCall(
        library=library,
        model=table,
        operation=operation,
        args=[],
        filters=filters,
        sorts=sorts,
        sql=sql,
        code_ref=code_ref(call, file),
    )


def sql_shape(sql: str) -> tuple[str | None, list[str], list[str]]:
    """(table, filtered columns, sort columns) of a statement on one table; nothing if it joins."""
    if SQL_JOIN.search(sql) or not (match := SQL_TABLE.search(sql)):
        return None, [], []
    where, order = SQL_WHERE.search(sql), SQL_ORDER.search(sql)
    filters = [_sql_identifier(c) for c in SQL_COMPARED.findall(where[1])] if where else []
    sorts = (
        [_sql_identifier(part.split()[0]) for part in order[1].split(",") if part.split()] if order else []
    )
    return _sql_identifier(match[1]), filters, sorts


def _sql_identifier(name: str) -> str:
    """`t."userId"` -> `userId`."""
    return name.rsplit(".", 1)[-1].strip('"')


def _string_value(node: Node, path: Path, app_dir: Path) -> str | None:
    """A string literal, or a constant holding one declared in an enclosing scope or imported."""
    if node.type in ("string", "template_string"):
        return unquote(node)
    if node.type != "identifier":
        return None
    name, scope = text(node), node.parent
    while scope is not None:
        for child in scope.named_children:
            for target, value in declarators(child):
                if text(target) == name and value is not None and value.type in ("string", "template_string"):
                    return unquote(value)
        scope = scope.parent
    found = resolve(name, path, app_dir)
    return unquote(found[0]) if found and found[0].type in ("string", "template_string") else None
