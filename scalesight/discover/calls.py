"""Outside calls, database clients and caches on a handler's path: the facts the design analysers use."""

import re
from pathlib import Path

from tree_sitter import Node

from scalesight.discover.syntax import (
    FUNCTION_TYPES,
    LOOP_TYPES,
    STRING_TYPES,
    binding,
    call_arguments,
    code_ref,
    member_call,
    object_members,
    package_of,
    span,
    string_value,
    text,
    unquote,
)
from scalesight.models import ClientCreation, ExternalCall

# Packages whose API is billed per call.
PAID_SDKS = {
    "openai",
    "@anthropic-ai/sdk",
    "@google/generative-ai",
    "@google/genai",
    "@mistralai/mistralai",
    "groq-sdk",
    "cohere-ai",
    "replicate",
    "ai",
    "twilio",
    "@sendgrid/mail",
    "resend",
}
PAID_HOSTS = (
    "api.openai.com",
    "api.anthropic.com",
    "generativelanguage.googleapis.com",
    "api.mistral.ai",
    "api.groq.com",
    "api.cohere.",
    "api.replicate.com",
    "api.together.xyz",
    "openrouter.ai",
    "api.twilio.com",
    "api.sendgrid.com",
    "api.resend.com",
)
SDK_RETRIES = {
    "openai",
    "@anthropic-ai/sdk",
    "groq-sdk",
    "ai",
}  # retry twice by default, unless maxRetries: 0
AI_SDK_CALLS = {"generateText", "streamText", "generateObject", "streamObject", "embed", "embedMany"}
HTTP_PACKAGES = {"axios", "got", "ky"}
HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "request"}
BODY_METHODS = {"post", "put", "patch"}  # axios takes (url, body, options) for these
TIMEOUT_KEYS = {"timeout", "signal", "abortSignal"}
RETRY_PACKAGES = {"p-retry", "async-retry", "retry", "exponential-backoff", "promise-retry"}
DB_CLIENTS = {
    "Pool": ("pg", "pg Pool"),
    "Client": ("pg", "pg Client"),
    "PrismaClient": ("@prisma/client", "PrismaClient"),
}
CACHE_PACKAGES = {"redis", "ioredis", "@upstash/redis", "@vercel/kv", "lru-cache", "node-cache", "keyv"}
CACHE_FUNCTIONS = {("next/cache", "unstable_cache"), ("react", "cache")}
CACHE_NAME = re.compile(r"cache", re.I)
CACHE_HEADER = "cache-control"


def external_call(call: Node, path: Path, app_dir: Path, file: str) -> ExternalCall | None:
    """An HTTP request or a paid SDK call, with whether it has a timeout; guards are filled in later."""
    function, arguments = call.child_by_field_name("function"), call_arguments(call)
    root = _root(function)
    if root.type != "identifier":
        return None
    name = text(root)
    package, client = _origin(name, call, path, app_dir)
    method = text(function.child_by_field_name("property")) if function.type == "member_expression" else None
    options: list[Node] = []
    if name == "fetch" and function.type == "identifier" and _is_fetch(package, call, path, app_dir):
        library, options, url = "fetch", arguments[1:2], arguments[:1]
    elif package == "axios" and (method is None or method in HTTP_METHODS):
        at = 2 if method in BODY_METHODS else 0 if method in (None, "request") else 1
        library, options, url = "axios", arguments[at : at + 1], arguments[:1] if at else []
    elif package in ("got", "ky") and (method is None or method in HTTP_METHODS):
        library, options, url = package, arguments[1:2], arguments[:1]
    elif package == "ai" and function.type == "identifier" and name in AI_SDK_CALLS:
        library, options, url = "ai", arguments[:1], []
    elif package in PAID_SDKS and method is not None and not method.startswith(("set", "get")):
        library, options, url = package, [a for a in arguments if a.type == "object"], []
    else:
        return None
    if (
        client is not None
    ):  # options given once, to the client: new OpenAI({ timeout }), axios.create({ timeout })
        options += [a for a in call_arguments(client) if a.type == "object"]
    keys = {key: value for option in options for key, value in object_members(option).items()}
    target = string_value(url[0], path, app_dir) if url else None
    return ExternalCall(
        library=library,
        target=target,
        paid=library in PAID_SDKS or any(host in (target or "") for host in PAID_HOSTS),
        timeout=bool(TIMEOUT_KEYS & keys.keys()),
        retry=library in SDK_RETRIES and ("maxRetries" not in keys or text(keys["maxRetries"]) != "0"),
        fallback=False,
        code_ref=code_ref(call, file),
    )


def guards(node: Node, root: Node, path: Path, app_dir: Path) -> tuple[bool, bool]:
    """(fallback, retry) for code at `node`, looking no further out than `root`: a failure is caught by a
    try block or `.catch()`; it is retried by a loop around a try block or a retry helper's callback."""
    fallback = retry = False
    child, current = node, node.parent
    while current is not None and span(child) != span(root):
        if current.type == "try_statement" and current.child_by_field_name("body") == child:
            fallback = True
        elif current.type == "member_expression" and text(current.child_by_field_name("property")) == "catch":
            fallback = True
        elif current.type in LOOP_TYPES and fallback:
            retry = True
        elif child.type in FUNCTION_TYPES and current.type == "arguments":
            function = current.parent.child_by_field_name("function")  # None for `new Promise(...)`
            callee = function and _root(function)
            retry |= (
                callee is not None
                and callee.type == "identifier"
                and package_of(text(callee), path, app_dir) in RETRY_PACKAGES
            )
        child, current = current, current.parent
    return fallback, retry


def client_creation(node: Node, path: Path, app_dir: Path, file: str) -> ClientCreation | None:
    """`new Pool()`, `new Client()` or `new PrismaClient()` that runs on every call, not kept for reuse."""
    constructor = node.child_by_field_name("constructor")
    if constructor.type == "member_expression":  # new pg.Pool()
        name, owner = (
            text(constructor.child_by_field_name("property")),
            constructor.child_by_field_name("object"),
        )
    else:
        name, owner = text(constructor), constructor
    package, library = DB_CLIENTS.get(name, (None, None))
    if package is None or package_of(text(owner), path, app_dir) != package:
        return None
    parent = node.parent
    while parent.type in ("parenthesized_expression", "await_expression"):
        parent = parent.parent
    # Kept for reuse: `pool ??= new Pool()`, `cached = new Pool()`, `global.prisma || new PrismaClient()`.
    if parent.type in ("assignment_expression", "augmented_assignment_expression") or (
        parent.type == "binary_expression" and text(parent.child_by_field_name("operator")) in ("??", "||")
    ):
        return None
    return ClientCreation(library=library, code_ref=code_ref(node, file))


def cache_sign(node: Node, path: Path, app_dir: Path) -> str | None:
    """What makes `node` a sign of caching, if anything."""
    if node.type in STRING_TYPES and unquote(node).lower() == CACHE_HEADER:
        return "Cache-Control header"
    if node.type != "call_expression":
        return None
    function = node.child_by_field_name("function")
    root = _root(function)
    if root.type != "identifier":
        return None
    package, _ = _origin(text(root), node, path, app_dir)
    if package in CACHE_PACKAGES:
        return package
    if function.type == "identifier" and (package, text(function)) in CACHE_FUNCTIONS:
        return text(function)
    member = member_call(node)
    if member and member[0] in ("get", "set", "has") and CACHE_NAME.search(text(member[1])):
        return f"{text(member[1])}.{member[0]}"
    return None


def _is_fetch(package: str | None, call: Node, path: Path, app_dir: Path) -> bool:
    """The global fetch or one imported from a fetch package, not an app function named fetch."""
    if package is None:
        return binding("fetch", call, path, app_dir) is None
    return package in ("node-fetch", "undici")


def _root(node: Node) -> Node:
    """`openai` in `openai.chat.completions.create`."""
    while node.type == "member_expression":
        node = node.child_by_field_name("object")
    return node


def _origin(name: str, at: Node, path: Path, app_dir: Path, depth: int = 3) -> tuple[str | None, Node | None]:
    """(package, client-making call) behind a name: imported from the package itself, or bound to
    `new X(...)` / `x.create(...)` / `x(...)` where `x` comes from it, e.g. `const openai = new OpenAI()`."""
    if package := package_of(name, path, app_dir):
        return package, None
    found = binding(name, at, path, app_dir)
    if found is None or depth == 0:
        return None, None
    value, file = found
    while value.type in ("await_expression", "parenthesized_expression"):
        value = value.named_children[0]
    if value.type not in ("new_expression", "call_expression"):
        return None, None
    callee = _root(value.child_by_field_name("constructor") or value.child_by_field_name("function"))
    if callee.type != "identifier":
        return None, None
    package, _ = _origin(text(callee), value, file, app_dir, depth - 1)
    return package, value
