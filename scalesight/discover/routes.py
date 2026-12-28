"""Find HTTP endpoints: Next.js API routes (pages/api), route handlers (app/**/route.*) and Express."""

import re
from pathlib import Path

from tree_sitter import Node

from scalesight.discover.data_access import handler_facts
from scalesight.discover.syntax import (
    FUNCTION_TYPES,
    SOURCE_SUFFIXES,
    Found,
    Span,
    app_files,
    code_ref,
    export_of,
    imported_from_package,
    module_exports,
    module_file,
    parse,
    resolve,
    resolve_callee,
    span,
    text,
    unquote,
    walk,
)
from scalesight.models import Endpoint

HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
NEXT_DYNAMIC_SEGMENT = re.compile(r"\[\[?(\.\.\.)?(\w+)\]?\]")
EXPRESS_VERBS = {"get", "post", "put", "patch", "delete", "head", "options", "all"}
EXPRESS_FACTORIES = {"express", "Router", "express.Router"}
WILDCARD_ONLY = re.compile(r"/?(\*\w*|\{\*\w+\}|\(\.\*\))")  # "*", "/*", Express 5 "/*splat", "/{*splat}"
# Names that usually hold an app or router passed in as a parameter, e.g. `export default (app) => {...}`.
EXPRESS_PARAMETER = re.compile(r"(?i)(app|router|server|api)$")
MAX_MOUNT_DEPTH = 10

# (method, nodes whose code runs for the request, the handler shown to people, spans of other methods)
Handler = tuple[str, list[Found], Found, frozenset[Span]]


def find_endpoints(app_dir: Path, accessors: dict[str, str]) -> list[Endpoint]:
    """All endpoints of the app, each with the queries its handler can run."""
    app_dir = app_dir.resolve()
    files = app_files(app_dir, SOURCE_SUFFIXES)
    routes = _next_routes(files, app_dir) + _express_routes(files, app_dir)
    endpoints = []
    for url, (method, nodes, shown, skip) in routes:
        facts = [handler_facts(node, path, app_dir, accessors, skip) for node, path in nodes]
        endpoints.append(
            Endpoint(
                method=method,
                path=url,
                handler=code_ref(shown[0], shown[1].relative_to(app_dir).as_posix()),
                queries=_in_order(f.queries for f in facts),
                external_calls=_in_order(f.external_calls for f in facts),
                clients=_in_order(f.clients for f in facts),
                caching=list(dict.fromkeys(sign for f in facts for sign in f.caching)),
            )
        )
    return endpoints


def _in_order(lists):
    return sorted(
        (item for found in lists for item in found), key=lambda f: (f.code_ref.file, f.code_ref.start_line)
    )


# Next.js


def _next_routes(files: list[Path], app_dir: Path) -> list[tuple[str, Handler]]:
    routes = []
    for path in files:
        parts = path.relative_to(app_dir).parts
        parts = parts[1:] if parts[0] == "src" else parts
        if parts[:2] == ("pages", "api"):
            url = _next_url(parts[1:-1] + (() if path.stem == "index" else (path.stem,)))
            routes += [(url, h) for h in _pages_handlers(path, app_dir)]
        elif parts[0] == "app" and path.stem == "route":
            routes += [(_next_url(parts[1:-1]), h) for h in _route_handlers(path, app_dir)]
    return routes


def _next_url(segments: tuple[str, ...]) -> str:
    kept = []
    for segment in segments:
        if segment.startswith(("(", "@")):  # route groups and parallel-route slots
            continue
        match = NEXT_DYNAMIC_SEGMENT.fullmatch(segment)
        kept.append(f"{{{match[2]}{'*' if match[1] else ''}}}" if match else segment)
    return "/" + "/".join(kept)


def _route_handlers(path: Path, app_dir: Path) -> list[Handler]:
    handlers = []
    for name, node in module_exports(path).items():
        if name in HTTP_METHODS:
            found = export_of(path, name, app_dir) or (node, path)
            handlers.append((name, [found], found, frozenset()))
    return handlers


def _pages_handlers(path: Path, app_dir: Path) -> list[Handler]:
    found = export_of(path, "default", app_dir)
    if found is None:
        return []
    found = _unwrap(found, app_dir)
    branches = _method_branches(found[0])
    if not branches:
        return [("ANY", [found], found, frozenset())]
    spans = {method: {span(n) for n in nodes} for method, nodes in branches.items()}
    every_span = set().union(*spans.values())
    return [(method, [found], found, frozenset(every_span - own)) for method, own in spans.items()]


def _unwrap(found: Found, app_dir: Path) -> Found:
    """For a wrapper call such as withAuth(handler), the wrapped function; otherwise `found`."""
    node, path = found
    if node.type == "call_expression":
        for argument in node.child_by_field_name("arguments").named_children:
            inner = (
                (argument, path)
                if argument.type in FUNCTION_TYPES
                else resolve_callee(argument, path, app_dir)
            )
            if inner is not None and inner[0].type in FUNCTION_TYPES:
                return inner
    return found


def _method_branches(handler: Node) -> dict[str, list[Node]]:
    """Method -> code that runs only for it, from `req.method` if-tests and switch cases.

    A guard such as `if (req.method !== "POST") return` gives POST with no branch: the rest
    of the handler is its code. A final plain `else` after method tests runs for every other
    method, which in practice is GET, so it is GET's code unless GET is tested itself.
    """
    branches: dict[str, list[Node]] = {}
    fallbacks = []
    for node in walk(handler):
        if node.type == "if_statement":
            method, operator = _method_test(node.child_by_field_name("condition"))
            if method:
                branches.setdefault(method, [])
                if operator in ("===", "=="):
                    branches[method].append(node.child_by_field_name("consequence"))
                    alternative = node.child_by_field_name("alternative")
                    if alternative is not None and alternative.named_children[0].type != "if_statement":
                        fallbacks.append(alternative.named_children[0])
        elif node.type == "switch_statement" and _is_method(node.child_by_field_name("value")):
            pending = []
            for case in node.child_by_field_name("body").named_children:
                if case.type == "switch_default":
                    pending = []
                elif case.type == "switch_case":
                    value = case.child_by_field_name("value")
                    if value.type == "string":
                        pending.append(unquote(value).upper())
                    if case.child_by_field_name("body") is not None:
                        for method in pending:
                            branches.setdefault(method, []).append(case)
                        pending = []
    if fallbacks and "GET" not in branches:
        branches["GET"] = fallbacks
    return branches


def _method_test(condition: Node) -> tuple[str | None, str | None]:
    while condition.type == "parenthesized_expression":
        condition = condition.named_children[0]
    if condition.type != "binary_expression":
        return None, None
    operator = text(condition.child_by_field_name("operator"))
    left, right = condition.child_by_field_name("left"), condition.child_by_field_name("right")
    for a, b in ((left, right), (right, left)):
        if operator in ("===", "==", "!==", "!=") and _is_method(a) and b.type == "string":
            return unquote(b).upper(), operator
    return None, None


def _is_method(node: Node) -> bool:
    while node.type == "parenthesized_expression":
        node = node.named_children[0]
    return node.type == "member_expression" and text(node.child_by_field_name("property")) == "method"


# Express

ExpressKey = tuple[Path, Span | str]  # where an app or router object is created (or the parameter name)


def _express_routes(files: list[Path], app_dir: Path) -> list[tuple[str, Handler]]:
    registrations: list[tuple[ExpressKey, str, str, list[Found]]] = []
    mounts: list[tuple[ExpressKey, str, ExpressKey]] = []
    for path in files:
        for call in walk(parse(path)):
            function = call.child_by_field_name("function") if call.type == "call_expression" else None
            if function is None or function.type != "member_expression":
                continue
            verb, target = (
                text(function.child_by_field_name("property")),
                function.child_by_field_name("object"),
            )
            arguments = [
                a for a in call.child_by_field_name("arguments").named_children if a.type != "comment"
            ]
            if verb in EXPRESS_VERBS:
                route = _route_target(target)
                if route is not None:
                    target, local, handlers = route[0], route[1], arguments
                elif len(arguments) >= 2 and arguments[0].type in ("string", "template_string"):
                    local, handlers = unquote(arguments[0]), arguments[1:]
                else:
                    continue
                if WILDCARD_ONLY.fullmatch(local):
                    continue  # runs for every path: a check before the routes, not an endpoint
                if handlers and (key := _express_object(target, path, app_dir)):
                    method = "ANY" if verb == "all" else verb.upper()
                    registrations.append((key, local, method, [_handler(h, path, app_dir) for h in handlers]))
            elif verb == "use" and (parent := _express_object(target, path, app_dir)):
                prefix = unquote(arguments[0]) if arguments and arguments[0].type == "string" else ""
                for child in arguments[1:] if prefix else arguments:
                    if child_key := _express_child(child, path, app_dir):
                        mounts.append((parent, prefix, child_key))
    prefixes = _mount_prefixes(registrations, mounts)
    return [
        (_express_url(prefix, local), (method, handlers, handlers[-1], frozenset()))
        for key, local, method, handlers in registrations
        for prefix in sorted(prefixes[key])
    ]


def _route_target(node: Node) -> tuple[Node, str] | None:
    """For `router.route("/x").get(h).post(h)`: (router node, "/x")."""
    while node.type == "call_expression":
        function = node.child_by_field_name("function")
        if function.type != "member_expression":
            return None
        arguments = node.child_by_field_name("arguments").named_children
        if (
            text(function.child_by_field_name("property")) == "route"
            and arguments
            and arguments[0].type == "string"
        ):
            return function.child_by_field_name("object"), unquote(arguments[0])
        node = function.child_by_field_name("object")
    return None


def _handler(node: Node, path: Path, app_dir: Path) -> Found:
    if node.type in ("identifier", "member_expression"):
        return resolve_callee(node, path, app_dir) or (node, path)
    return node, path


def _is_factory(found: Found | None) -> bool:
    if found is None or found[0].type != "call_expression":
        return False
    function = found[0].child_by_field_name("function")
    return text(function) in EXPRESS_FACTORIES or _requires_express(function)


def _requires_express(node: Node) -> bool:
    """`require("express")`, called straight away in `require("express")()`."""
    if node.type != "call_expression" or text(node.child_by_field_name("function")) != "require":
        return False
    arguments = node.child_by_field_name("arguments").named_children
    return bool(arguments) and unquote(arguments[0]) == "express"


def _express_object(node: Node, path: Path, app_dir: Path) -> ExpressKey | None:
    """Key of the Express app or router that `node` names, or None if it is something else."""
    if node.type != "identifier":
        return None
    name = text(node)
    found = resolve(name, path, app_dir)
    if _is_factory(found):
        return found[1], span(found[0])
    if found is None and not imported_from_package(name, path, app_dir) and EXPRESS_PARAMETER.search(name):
        return path, name
    return None


def _express_child(node: Node, path: Path, app_dir: Path) -> ExpressKey | None:
    """Key of a router passed to `use`, by name or as `require("./routes/x")`."""
    if node.type == "identifier":
        return _express_object(node, path, app_dir)
    if node.type == "call_expression" and text(node.child_by_field_name("function")) == "require":
        module = module_file(unquote(node.child_by_field_name("arguments").named_children[0]), path, app_dir)
        found = module and export_of(module, "default", app_dir)
        return (found[1], span(found[0])) if _is_factory(found) else None
    return None


def _mount_prefixes(
    registrations: list[tuple[ExpressKey, str, str, list[Found]]],
    mounts: list[tuple[ExpressKey, str, ExpressKey]],
) -> dict[ExpressKey, set[str]]:
    """Every full prefix each app or router is reachable under, starting from objects nobody mounts."""
    children = {child for _, _, child in mounts}
    objects = {key for key, *_ in registrations} | {parent for parent, _, _ in mounts}
    prefixes: dict[ExpressKey, set[str]] = {key: set() for key in objects | children}
    stack = [(key, "", 0) for key in objects - children]
    while stack:
        key, prefix, depth = stack.pop()
        if prefix in prefixes[key] or depth > MAX_MOUNT_DEPTH:
            continue
        prefixes[key].add(prefix)
        stack += [(child, prefix + "/" + p, depth + 1) for parent, p, child in mounts if parent == key]
    return prefixes


def _express_url(prefix: str, local: str) -> str:
    segments = [s for s in f"{prefix}/{local}".split("/") if s]
    # ":id", ":id?" and ":id([0-9]+)" (a parameter with a pattern) all become "{id}"
    return "/" + "/".join(re.sub(r"^:(\w+)(\(.*\))?\??$", r"{\1}", s) for s in segments)
