"""Discover an app's stack, endpoints, database schema and the queries each endpoint runs."""

from pathlib import Path

from scalesight.discover.routes import find_endpoints
from scalesight.discover.schema import accessors, load_schema
from scalesight.discover.stack import detect_stack
from scalesight.models import AppMap, Schema


def discover(app_dir: Path) -> AppMap:
    """Map of the app; an unsupported app gets only its stack, so it is never analysed in part."""
    stack = detect_stack(app_dir)
    if not stack.supported:
        return AppMap(stack=stack, endpoints=[], database=Schema(tables=[]))
    database = load_schema(app_dir)
    return AppMap(stack=stack, endpoints=find_endpoints(app_dir, accessors(database)), database=database)
