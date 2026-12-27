"""Map handlers to the queries they can run (Prisma, Drizzle, pg) and the other calls the design analysers
check, following calls into the app's files."""

import re
from pathlib import Path
from typing import NamedTuple

from tree_sitter import Node

from scalesight.discover.calls import cache_sign, client_creation, external_call, guards
from scalesight.discover.syntax import (
    FUNCTION_TYPES,
    LOOP_TYPES,
    Span,
    call_arguments,
    code_ref,
    member_call,
    module_exports,
    object_members,
    resolve_callee,
    span,
    string_value,
    text,
    unquote,
    walk,
)
from scalesight.models import ClientCreation, CodeRef, ExternalCall, QueryCall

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
PRISMA_READS = {"findUnique", "findUniqueOrThrow", "findFirst", "findFirstOrThrow", "findMany"}
PRISMA_RAW = {"$queryRaw", "$queryRawUnsafe", "$executeRaw", "$executeRawUnsafe"}
DRIZZLE_STARTS = {"select", "selectDistinct", "selectDistinctOn", "insert", "update", "delete"}
DRIZZLE_TABLE_METHODS = {"from", "insert", "update", "delete"}
SQL_START = re.compile(r"\s*\(?\s*(select|insert|update|delete|with)\b", re.I)
SQL_TABLE = re.compile(r'\b(?:from|into|update)\s+((?:"[^"]+"|\w+)(?:\.(?:"[^"]+"|\w+))?)', re.I)
SQL_JOIN = re.compile(r"\bjoin\b", re.I)
SQL_STAR = re.compile(r"\bselect\s+(?:distinct\s+)?(?:\w+\.)?\*", re.I)
SQL_WHERE = re.compile(
    r"\bwhere\b(.*?)(?:\border\s+by\b|\bgroup\s+by\b|\blimit\b|\breturning\b|\boffset\b|$)", re.I | re.S
)
SQL_ORDER = re.compile(r"\border\s+by\b(.*?)(?:\blimit\b|\boffset\b|\bfetch\b|$)", re.I | re.S)
SQL_COMPARED = re.compile(
    r'((?:"[^"]+"|[a-z_]\w*)(?:\.(?:"[^"]+"|[a-z_]\w*))?)\s*'
    r"(?:=|<>|!=|<=|>=|<|>|\bin\b|\blike\b|\bilike\b|\bis\b|\bbetween\b)",
    re.I,
)
ITERATION_METHODS = {"map", "forEach", "flatMap", "filter", "reduce", "some", "every", "find", "findIndex"}


class HandlerFacts(NamedTuple):
    queries: list[QueryCall]
    external_calls: list[ExternalCall]
    clients: list[ClientCreation]
    caching: list[str]


def handler_facts(
    handler: Node,
    path: Path,
    app_dir: Path,
    accessors: dict[str, str],
    skip: frozenset[Span] = frozenset(),
) -> HandlerFacts:
    """Queries, outside calls, database clients made and caching in `handler` (outside `skip`) and in the
    app functions it calls; lists in file and line order.

    `accessors` maps client accessors to Table.model, e.g. {"orderItem": "OrderItem", "users": "users"}.
    """
    models = set(accessors.values())
    facts = HandlerFacts([], [], [], [])
    if "revalidate" in module_exports(path):  # Next.js caches the route's response
        facts.caching.append("revalidate")
    # (function, file, spans to skip, loop it runs in, (fallback, retry) its callers give it)
    pending: list[tuple[Node, Path, frozenset[Span], CodeRef | None, tuple[bool, bool]]]
    pending, seen = [(handler, path, skip, None, (False, False))], set()
    while pending:
        node, file_path, node_skip, outer_loop, outer_guards = pending.pop()
        key = (file_path, span(node), outer_loop is None, outer_guards)
        if key in seen:
            continue
        seen.add(key)
        file = file_path.relative_to(app_dir).as_posix()
        for call in walk(node, node_skip):
            if sign := cache_sign(call, file_path, app_dir):
                facts.caching.append(sign)
            if call.type == "new_expression" and (client := client_creation(call, file_path, app_dir, file)):
                facts.clients.append(client)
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
                facts.queries.append(query)
            local = guards(call, node, file_path, app_dir)
            call_guards = (local[0] or outer_guards[0], local[1] or outer_guards[1])
            if not query and (external := external_call(call, file_path, app_dir, file)):
                external.fallback, external.retry = call_guards[0], external.retry or call_guards[1]
                external.loop = loop
                facts.external_calls.append(external)
            callee = resolve_callee(call.child_by_field_name("function"), file_path, app_dir)
            if callee and callee[0].type in (*FUNCTION_TYPES, "call_expression"):
                pending.append((*callee, frozenset(), loop, call_guards))
            for argument in call_arguments(call):
                callback = resolve_callee(argument, file_path, app_dir)
                if callback and callback[0].type in FUNCTION_TYPES:
                    pending.append((*callback, frozenset(), loop, call_guards))
    for found in (facts.queries, facts.external_calls, facts.clients):
        found.sort(key=lambda f: (f.code_ref.file, f.code_ref.start_line))
    return HandlerFacts(
        facts.queries, facts.external_calls, facts.clients, list(dict.fromkeys(facts.caching))
    )


def _enclosing_loop(node: Node, root: Node) -> Node | None:
    """Innermost loop body or iteration callback (`items.map(async (i) => ...)`) holding `node`,
    looking no further out than `root`."""
    child, current = node, node.parent
    while current is not None and span(child) != span(root):
        if current.type in LOOP_TYPES and current.child_by_field_name("body") == child:
            return current
        if child.type in FUNCTION_TYPES and current.type == "arguments":
            iteration = current.parent
            member = member_call(iteration) if iteration.type == "call_expression" else None
            if member and member[0] in ITERATION_METHODS:
                return iteration
        child, current = current, current.parent
    return None


def _prisma(call: Node, accessors: dict[str, str], file: str) -> QueryCall | None:
    """`prisma.user.findMany(...)`, `prisma.$queryRaw`...``; also Drizzle's `db.query.users.findMany(...)`."""
    if (member := member_call(call)) is None:
        return None
    operation, receiver = member
    if operation in PRISMA_RAW:
        arguments = call.child_by_field_name("arguments")
        raw = arguments if arguments.type == "template_string" else (call_arguments(call) or [None])[0]
        sql = unquote(raw) if raw is not None and raw.type in ("string", "template_string") else None
        return _sql_query("prisma", operation, sql, call, file)
    if operation not in PRISMA_OPERATIONS or receiver.type != "member_expression":
        return None
    model = accessors.get(text(receiver.child_by_field_name("property")))
    if model is None:
        return None
    owner = receiver.child_by_field_name("object")
    relational = owner.type == "member_expression" and text(owner.child_by_field_name("property")) == "query"
    options = object_members(call_arguments(call)[0]) if call_arguments(call) else {}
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
        picks_columns=("columns" if relational else "select") in options
        if operation in PRISMA_READS
        else None,
        code_ref=code_ref(call, file),
    )


def _prisma_where_fields(where: Node | None) -> list[str]:
    """Fields a Prisma `where` filters on, looking inside AND / OR / NOT."""
    if where is None:
        return []
    fields = []
    for key, value in object_members(where).items():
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
    return [key for part in parts for key in object_members(part)]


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
    while node.type == "call_expression" and (member := member_call(node)):
        method, receiver = member
        methods.append(method)
        arguments = call_arguments(node)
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
        picks_columns=bool(clauses[methods[0]].named_children) if methods[0].startswith("select") else None,
        code_ref=code_ref(call, file),
    )


def _pg(call: Node, file: str, path: Path, app_dir: Path) -> QueryCall | None:
    """`pool.query("SELECT ...")` or `client.query({ text: "SELECT ..." })` with SQL the code spells out."""
    member, arguments = member_call(call), call_arguments(call)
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
    sql = string_value(statement, path, app_dir) if statement is not None else None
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
        picks_columns=not SQL_STAR.search(sql) if sql and operation in ("select", "with") else None,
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
