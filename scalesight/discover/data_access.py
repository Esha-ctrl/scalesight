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
from scalesight.models import QueryCall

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
    pending = [(handler, path, skip)]
    while pending:
        node, file_path, node_skip = pending.pop()
        if (file_path, span(node)) in seen:
            continue
        seen.add((file_path, span(node)))
        file = file_path.relative_to(app_dir).as_posix()
        for call in walk(node, node_skip):
            if call.type != "call_expression":
                continue
            query = (
                _prisma(call, accessors, file)
                or _drizzle(call, models, file)
                or _pg(call, file, file_path, app_dir)
            )
            if query:
                queries.append(query)
            callee = resolve_callee(call.child_by_field_name("function"), file_path, app_dir)
            if callee and callee[0].type in (*FUNCTION_TYPES, "call_expression"):
                pending.append((*callee, frozenset()))
            for argument in _arguments(call):
                callback = resolve_callee(argument, file_path, app_dir)
                if callback and callback[0].type in FUNCTION_TYPES:
                    pending.append((*callback, frozenset()))
    return sorted(queries, key=lambda q: (q.code_ref.file, q.code_ref.start_line))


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
        return QueryCall(
            library="prisma", model=None, operation=operation, args=[], sql=sql, code_ref=code_ref(call, file)
        )
    if operation not in PRISMA_OPERATIONS or receiver.type != "member_expression":
        return None
    model = accessors.get(text(receiver.child_by_field_name("property")))
    if model is None:
        return None
    owner = receiver.child_by_field_name("object")
    relational = owner.type == "member_expression" and text(owner.child_by_field_name("property")) == "query"
    return QueryCall(
        library="drizzle" if relational else "prisma",
        model=model,
        operation=operation,
        args=_argument_keys(call),
        code_ref=code_ref(call, file),
    )


def _argument_keys(call: Node) -> list[str]:
    arguments = _arguments(call)
    if not arguments or arguments[0].type != "object":
        return []
    keys = []
    for prop in arguments[0].named_children:
        if prop.type == "pair":
            keys.append(text(prop.child_by_field_name("key")))
        elif prop.type == "shorthand_property_identifier":
            keys.append(text(prop))
    return keys


def _drizzle(call: Node, models: set[str], file: str) -> QueryCall | None:
    """The outermost call of a builder chain such as `db.select().from(users).where(...).limit(10)`."""
    parent = call.parent
    if parent.type == "member_expression" and parent.parent.type == "call_expression":
        return None  # an inner link of a longer chain
    methods, table = [], None
    node = call
    while node.type == "call_expression" and (member := _member(node)):
        method, receiver = member
        methods.append(method)
        arguments = _arguments(node)
        if method in DRIZZLE_TABLE_METHODS and arguments and arguments[0].type == "identifier":
            table = text(arguments[0])
        node = receiver
    methods.reverse()
    if not methods or methods[0] not in DRIZZLE_STARTS or table not in models:
        return None
    return QueryCall(
        library="drizzle", model=table, operation=methods[0], args=methods[1:], code_ref=code_ref(call, file)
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
    sql = statement is not None and _string_value(statement, path, app_dir)
    if not sql or not (start := SQL_START.match(sql)):
        return None
    return QueryCall(
        library="pg", model=None, operation=start[1].lower(), args=[], sql=sql, code_ref=code_ref(call, file)
    )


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
