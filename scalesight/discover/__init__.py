"""Discover an app's stack, endpoints, database schema and the queries each endpoint runs."""

from pathlib import Path

from scalesight.discover.routes import find_endpoints
from scalesight.discover.schema import accessors, load_schema
from scalesight.discover.stack import backup_hints, detect_stack, package_dependencies
from scalesight.models import AppMap, Schema


def discover(app_dir: Path) -> AppMap:
    """Map of the app; an unsupported app gets only its stack, so it is never analysed in part."""
    stack = detect_stack(app_dir)
    if not stack.supported:
        return AppMap(stack=stack, endpoints=[], database=Schema(tables=[]))
    database = load_schema(app_dir)
    endpoints = find_endpoints(app_dir, accessors(database))
    if not endpoints:
        reason = "no endpoints found in the app's own code (routes may be made by a package at run time)"
        stack = stack.model_copy(update={"unsupported": [*stack.unsupported, reason], "supported": False})
        return AppMap(stack=stack, endpoints=[], database=Schema(tables=[]))
    return AppMap(
        stack=stack,
        endpoints=endpoints,
        database=database,
        dependencies=sorted(package_dependencies(app_dir)),
        backup_hints=backup_hints(app_dir),
    )
