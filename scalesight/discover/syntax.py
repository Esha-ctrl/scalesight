"""JS/TS source: parsing with tree-sitter and resolving names across the app's own files."""

import json
import os
import re
from collections.abc import Iterator
from functools import cache
from pathlib import Path

import tree_sitter_typescript as tsts
from tree_sitter import Language, Node, Parser

from scalesight.models import CodeRef

SOURCE_SUFFIXES = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".mts", ".cts")
_TS_ONLY_SUFFIXES = (".ts", ".mts", ".cts")

Span = tuple[int, int]


def app_files(app_dir: Path, suffixes: tuple[str, ...]) -> list[Path]:
    """Files in the app with these suffixes, skipping node_modules, hidden folders and .d.ts files."""
    files = []
    # os.walk does not follow symlinks, so nothing outside the app is read.
    for root, dirs, names in os.walk(app_dir):
        dirs[:] = sorted(d for d in dirs if d != "node_modules" and not d.startswith("."))
        files += [Path(root) / n for n in sorted(names) if n.endswith(suffixes) and not n.endswith(".d.ts")]
    return files


@cache
def _parser(tsx: bool) -> Parser:
    return Parser(Language(tsts.language_tsx() if tsx else tsts.language_typescript()))


@cache
def parse(path: Path) -> Node:
    """Root node of a source file, parsed with the TSX grammar where JSX may appear."""
    return _parser(path.suffix not in _TS_ONLY_SUFFIXES).parse(path.read_bytes()).root_node


def span(node: Node) -> Span:
    return node.start_byte, node.end_byte


def walk(node: Node, skip: frozenset[Span] = frozenset()) -> Iterator[Node]:
    """Nodes under `node`, depth first, without entering nodes whose span is in `skip`."""
    stack = [node]
    while stack:
        current = stack.pop()
        if span(current) in skip:
            continue
        yield current
        stack.extend(reversed(current.children))


def text(node: Node) -> str:
    return node.text.decode()


def unquote(node: Node) -> str:
    return text(node).strip("'\"`")


def code_ref(node: Node, file: str) -> CodeRef:
    return CodeRef(file=file, start_line=node.start_point.row + 1, end_line=node.end_point.row + 1)


Found = tuple[Node, Path]

FUNCTION_TYPES = (
    "arrow_function",
    "function_expression",
    "function_declaration",
    "generator_function_declaration",
    "method_definition",
)
_REFERENCE_TYPES = ("identifier", "shorthand_property_identifier")
LOOP_TYPES = ("for_statement", "for_in_statement", "while_statement", "do_statement")
STRING_TYPES = ("string", "template_string")


def declarations(root: Node) -> Iterator[Node]:
    """Top-level statements, with `export` stripped from exported declarations."""
    for statement in root.named_children:
        declaration = statement.child_by_field_name("declaration")
        yield declaration if statement.type == "export_statement" and declaration else statement


def declarators(declaration: Node) -> Iterator[tuple[Node, Node | None]]:
    if declaration.type in ("lexical_declaration", "variable_declaration"):
        for declarator in declaration.named_children:
            if declarator.type == "variable_declarator":
                yield declarator.child_by_field_name("name"), declarator.child_by_field_name("value")


def _local_value(root: Node, name: str) -> Node | None:
    """What a top-level name is bound to: a function or class declaration, or a variable's value."""
    for declaration in declarations(root):
        if declaration.type in (
            "function_declaration",
            "generator_function_declaration",
            "class_declaration",
        ):
            if text(declaration.child_by_field_name("name")) == name:
                return declaration
        for target, value in declarators(declaration):
            if target.type == "identifier" and text(target) == name and value is not None:
                return value
    return None


def _require(value: Node | None) -> str | None:
    if value is not None and value.type == "call_expression":
        function, arguments = value.child_by_field_name("function"), value.child_by_field_name("arguments")
        if (
            text(function) == "require"
            and arguments.named_children
            and arguments.named_children[0].type == "string"
        ):
            return unquote(arguments.named_children[0])
    return None


def _imports(root: Node) -> dict[str, tuple[str, str]]:
    """Local name -> (module specifier, exported name, "default", or "*" for the whole module)."""
    imports = {}
    for statement in root.named_children:
        if statement.type == "import_statement":
            source = unquote(statement.child_by_field_name("source"))
            for clause in (c for c in statement.named_children if c.type == "import_clause"):
                for part in clause.named_children:
                    if part.type == "identifier":
                        imports[text(part)] = (source, "default")
                    elif part.type == "namespace_import":
                        imports[text(part.named_children[0])] = (source, "*")
                    elif part.type == "named_imports":
                        for spec in part.named_children:
                            name, alias = spec.child_by_field_name("name"), spec.child_by_field_name("alias")
                            imports[text(alias or name)] = (source, text(name))
        for target, value in declarators(statement):
            if (source := _require(value)) is None:
                continue
            if target.type == "identifier":
                imports[text(target)] = (source, "*")
            elif target.type == "object_pattern":
                for part in target.named_children:
                    if part.type == "shorthand_property_identifier_pattern":
                        imports[text(part)] = (source, text(part))
                    elif part.type == "pair_pattern":
                        key, local = part.child_by_field_name("key"), part.child_by_field_name("value")
                        imports[text(local)] = (source, text(key))
    return imports


def module_exports(path: Path) -> dict[str, Node]:
    """Exported name ("default" for the default export) -> the exported node, ES modules and CommonJS."""
    exports = {}
    for statement in parse(path).named_children:
        if statement.type == "export_statement" and statement.child_by_field_name("source") is None:
            declaration = statement.child_by_field_name("declaration")
            if any(c.type == "default" for c in statement.children):
                exports["default"] = declaration or statement.child_by_field_name("value")
            elif declaration is not None and declaration.type == "function_declaration":
                exports[text(declaration.child_by_field_name("name"))] = declaration
            elif declaration is not None:
                exports |= {text(t): v for t, v in declarators(declaration) if t.type == "identifier" and v}
            for clause in (c for c in statement.named_children if c.type == "export_clause"):
                for spec in clause.named_children:
                    name, alias = spec.child_by_field_name("name"), spec.child_by_field_name("alias")
                    exports[text(alias or name)] = name
        elif (
            statement.type == "expression_statement"
            and statement.named_children[0].type == "assignment_expression"
        ):
            assignment = statement.named_children[0]
            target, value = (
                text(assignment.child_by_field_name("left")),
                assignment.child_by_field_name("right"),
            )
            if target == "module.exports":
                exports["default"] = value
                if value.type == "object":
                    exports |= object_members(value)
            elif target.startswith(("exports.", "module.exports.")):
                exports[target.rsplit(".", 1)[1]] = value
    return exports


def object_members(node: Node) -> dict[str, Node]:
    """Key -> value of an object literal; a shorthand property is its own value."""
    if node.type != "object":
        return {}
    members = {}
    for part in node.named_children:
        if part.type == "pair":
            members[unquote(part.child_by_field_name("key"))] = part.child_by_field_name("value")
        elif part.type == "shorthand_property_identifier":
            members[text(part)] = part
        elif part.type == "method_definition":
            members[text(part.child_by_field_name("name"))] = part
    return members


def module_file(specifier: str, importer: Path, app_dir: Path) -> Path | None:
    """File inside the app that a relative or aliased import points to; None for packages."""
    if specifier.startswith("."):
        bases = [importer.parent / specifier]
    else:
        prefix, targets = next(((p, t) for p, t in _aliases(app_dir) if specifier.startswith(p)), ("", ()))
        bases = [target / specifier[len(prefix) :] for target in targets]
    for base in bases:
        candidates = [base, *(base.with_name(base.name + s) for s in SOURCE_SUFFIXES)]
        candidates += [base / f"index{s}" for s in SOURCE_SUFFIXES]
        for candidate in candidates:
            resolved = candidate.resolve()
            if resolved.is_file() and resolved.suffix in SOURCE_SUFFIXES and resolved.is_relative_to(app_dir):
                return resolved
    return None


JSONC_SKIP = re.compile(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/', re.S)  # strings are kept, comments dropped


@cache
def _aliases(app_dir: Path) -> tuple[tuple[str, tuple[Path, ...]], ...]:
    """Import prefixes and the folders they stand for: `paths` in the app's tsconfig.json or jsconfig.json
    (patterns like `@routes/*`), then the common `@/` and `~/`. Longest prefix first."""
    found = {"@/": (app_dir, app_dir / "src"), "~/": (app_dir, app_dir / "src")}
    for name in ("jsconfig.json", "tsconfig.json"):
        config = app_dir / name
        if not config.is_file():
            continue
        source = JSONC_SKIP.sub(
            lambda m: m[0] if m[0].startswith('"') else "", config.read_text("utf-8", "replace")
        )
        try:
            options = json.loads(re.sub(r",(\s*[}\]])", r"\1", source)).get("compilerOptions", {})
        except json.JSONDecodeError:
            continue
        base = app_dir / options.get("baseUrl", ".")
        for pattern, targets in options.get("paths", {}).items():
            if pattern.endswith("/*") and len(pattern) > 2:  # "*" alone would claim every package
                found[pattern[:-1]] = tuple(base / t.removesuffix("*") for t in targets if t.endswith("*"))
    return tuple(sorted(found.items(), key=lambda item: -len(item[0])))


def package_of(name: str, path: Path, app_dir: Path) -> str | None:
    """The package a top-level name in `path` is imported from; None if it is not imported from one."""
    specifier = _imports(parse(path)).get(name, (None,))[0]
    return specifier if specifier is not None and module_file(specifier, path, app_dir) is None else None


def imported_from_package(name: str, path: Path, app_dir: Path) -> bool:
    return package_of(name, path, app_dir) is not None


def call_arguments(call: Node) -> list[Node]:
    arguments = call.child_by_field_name("arguments")
    return [a for a in arguments.named_children if a.type != "comment"] if arguments else []


def member_call(call: Node) -> tuple[str, Node] | None:
    """(method name, receiver) when the call is `receiver.method(...)`."""
    function = call.child_by_field_name("function")
    if function.type != "member_expression":
        return None
    return text(function.child_by_field_name("property")), function.child_by_field_name("object")


def binding(name: str, node: Node, path: Path, app_dir: Path) -> Found | None:
    """What `name`, used at `node`, is bound to: a variable in an enclosing scope, else a top-level name."""
    scope = node.parent
    while scope is not None:
        for child in scope.named_children:
            for target, value in declarators(child):
                if target.type == "identifier" and text(target) == name and value is not None:
                    return value, path
        scope = scope.parent
    return resolve(name, path, app_dir)


def string_value(node: Node, path: Path, app_dir: Path) -> str | None:
    """A string literal, or a constant holding one declared in an enclosing scope or imported."""
    if node.type in STRING_TYPES:
        return unquote(node)
    found = binding(text(node), node, path, app_dir) if node.type == "identifier" else None
    return unquote(found[0]) if found and found[0].type in STRING_TYPES else None


def resolve(name: str, path: Path, app_dir: Path) -> Found | None:
    """What top-level name `name` in `path` refers to, following imports into the app's own files."""
    return _resolve(name, path, app_dir, set())


def _resolve(name: str, path: Path, app_dir: Path, seen: set[tuple[Path, str]]) -> Found | None:
    if (path, name) in seen:
        return None
    seen.add((path, name))
    root = parse(path)
    if name in (imports := _imports(root)):
        specifier, exported = imports[name]
        module = module_file(specifier, path, app_dir)
        return _export(module, exported, app_dir, seen) if module else None
    node = _local_value(root, name)
    return (node, path) if node is not None else None


def _export(module: Path, exported: str, app_dir: Path, seen: set[tuple[Path, str]]) -> Found | None:
    node = module_exports(module).get("default" if exported == "*" else exported)
    if node is None:
        return None
    return _resolve(text(node), module, app_dir, seen) if node.type in _REFERENCE_TYPES else (node, module)


def export_of(path: Path, name: str, app_dir: Path) -> Found | None:
    """The value exported from `path` as `name` ("default" for the default export)."""
    return _export(path, name, app_dir, set())


def resolve_callee(node: Node, path: Path, app_dir: Path) -> Found | None:
    """Definition of `f` or `obj.f` used as a callee or callback, if it is in the app's own files."""
    if node.type in _REFERENCE_TYPES:
        return resolve(text(node), path, app_dir)
    if node.type != "member_expression" or node.child_by_field_name("object").type != "identifier":
        return None
    owner, member = text(node.child_by_field_name("object")), text(node.child_by_field_name("property"))
    specifier, exported = _imports(parse(path)).get(owner, (None, None))
    module = specifier and module_file(specifier, path, app_dir)
    if module and exported == "*" and (found := export_of(module, member, app_dir)):
        return found
    container = resolve(owner, path, app_dir)
    if container is None or container[0].type != "object":
        return None
    value = object_members(container[0]).get(member)
    if value is None:
        return None
    return (
        resolve(text(value), container[1], app_dir)
        if value.type in _REFERENCE_TYPES
        else (value, container[1])
    )
