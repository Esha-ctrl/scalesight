"""EXPLAIN (ANALYZE, BUFFERS) plans of the queries an app ran, read from auto_explain's log output."""

import json

from scalesight.models import Plan, PlanNode


def parse_plans(log: str, user: str) -> list[Plan]:
    """Plans of statements run by `user`, from postgres stderr with auto_explain.log_format=json
    and log_line_prefix "%u|".

    Each plan is a "duration: ... plan:" line followed by indented JSON lines.
    """
    plans, lines = [], log.splitlines()
    for i, line in enumerate(lines):
        if not line.startswith(f"{user}|") or "duration:" not in line or not line.rstrip().endswith("plan:"):
            continue
        body = []
        for following in lines[i + 1 :]:
            if not following[:1].isspace():
                break
            body.append(following)
        document = json.loads("\n".join(body))
        duration = float(line.split("duration:")[1].split("ms")[0])
        plans.append(_plan(document, duration))
    return plans


def _plan(document: dict, duration_ms: float) -> Plan:
    root = document["Plan"]
    return Plan(
        query=document.get("Query Text", ""),
        duration_ms=duration_ms,
        shared_hit_blocks=root.get("Shared Hit Blocks", 0),
        shared_read_blocks=root.get("Shared Read Blocks", 0),
        nodes=[_node(n) for n in _walk(root)],
    )


def _walk(node: dict) -> list[dict]:
    return [node] + [d for child in node.get("Plans", []) for d in _walk(child)]


def _node(node: dict) -> PlanNode:
    return PlanNode(
        node_type=node["Node Type"],
        relation=node.get("Relation Name"),
        index=node.get("Index Name"),
        filter=node.get("Filter") or node.get("Index Cond"),
        actual_rows=node.get("Actual Rows", 0),
        loops=node.get("Actual Loops", 1),
        rows_removed_by_filter=node.get("Rows Removed by Filter", 0),
    )
