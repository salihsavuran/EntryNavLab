"""Synthetic dependency traversal showing first unresolved edge per root.

Only explicit fixture ``needed`` relationships are followed.  Missing ``needed``
fields are reported as unknown edges, never guessed as leaves; ambiguous names,
cycles and traversal limits are blockers with explicit paths.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

GRAPH_SCHEMA = "entrynav-linkage-dependency/v1"
REPORT_SCHEMA = "entrynav-linkage-dependency-report/v1"
TOKEN_RE = re.compile(r"^[A-Za-z0-9_.+:-]+$")
DEFAULT_MAX_DEPTH = 32
DEFAULT_MAX_NODES = 256


class LinkageDependencyError(ValueError):
    """Raised for malformed synthetic dependency graph input."""


@dataclass(frozen=True)
class DependencyNode:
    name: str
    id: str
    needed: tuple[str, ...] | None


@dataclass(frozen=True)
class DependencyGraph:
    roots: tuple[str, ...]
    nodes: tuple[DependencyNode, ...]


def _duplicate_key_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise LinkageDependencyError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _expect_dict(value: Any, label: str, required: set[str], optional: set[str]) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise LinkageDependencyError(f"{label} must be an object")
    missing = sorted(required - set(value))
    extra = sorted(set(value) - required - optional)
    if missing or extra:
        raise LinkageDependencyError(
            f"{label} fields invalid (missing={missing}, unknown={extra})"
        )
    return value


def _token(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value or not TOKEN_RE.fullmatch(value):
        raise LinkageDependencyError(f"{label} is not a safe token: {value!r}")
    return value


def parse_dependency_graph(data: Any) -> DependencyGraph:
    root = _expect_dict(
        data, "dependency-graph", {"schema", "roots", "nodes"}, set()
    )
    if root["schema"] != GRAPH_SCHEMA:
        raise LinkageDependencyError(
            f"unsupported dependency graph schema: {root['schema']!r}"
        )
    raw_roots = root["roots"]
    if not isinstance(raw_roots, list) or not raw_roots:
        raise LinkageDependencyError("dependency-graph.roots must be a non-empty list")
    roots: list[str] = []
    for index, raw in enumerate(raw_roots):
        name = _token(raw, f"roots[{index}]")
        if name in roots:
            raise LinkageDependencyError(f"duplicate root: {name}")
        roots.append(name)
    raw_nodes = root["nodes"]
    if not isinstance(raw_nodes, list) or not raw_nodes:
        raise LinkageDependencyError("dependency-graph.nodes must be a non-empty list")
    nodes: list[DependencyNode] = []
    seen_ids: set[str] = set()
    for index, raw in enumerate(raw_nodes):
        label = f"nodes[{index}]"
        item = _expect_dict(raw, label, {"name"}, {"id", "needed"})
        name = _token(item["name"], f"{label}.name")
        node_id = (
            _token(item["id"], f"{label}.id") if "id" in item else name
        )
        if node_id in seen_ids:
            raise LinkageDependencyError(f"duplicate node id: {node_id}")
        seen_ids.add(node_id)
        if "needed" in item:
            raw_needed = item["needed"]
            if not isinstance(raw_needed, list):
                raise LinkageDependencyError(f"{label}.needed must be a list")
            needed_list: list[str] = []
            for dep_index, dep in enumerate(raw_needed):
                dep_name = _token(dep, f"{label}.needed[{dep_index}]")
                if dep_name in needed_list:
                    raise LinkageDependencyError(
                        f"duplicate dependency in {label}: {dep_name}"
                    )
                needed_list.append(dep_name)
            needed: tuple[str, ...] | None = tuple(needed_list)
        else:
            needed = None
        nodes.append(DependencyNode(name=name, id=node_id, needed=needed))
    names = {node.name for node in nodes}
    for root_name in roots:
        if root_name not in names:
            raise LinkageDependencyError(f"root node is absent: {root_name}")
    return DependencyGraph(roots=tuple(roots), nodes=tuple(nodes))


def load_dependency_graph(path: str | Path) -> DependencyGraph:
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise LinkageDependencyError(f"cannot read dependency graph: {exc}") from exc
    try:
        data = json.loads(text, object_pairs_hook=_duplicate_key_hook)
    except json.JSONDecodeError as exc:
        raise LinkageDependencyError(f"invalid dependency graph JSON: {exc}") from exc
    return parse_dependency_graph(data)


def analyze_dependency_graph(
    graph: DependencyGraph,
    *,
    max_depth: int = DEFAULT_MAX_DEPTH,
    max_nodes: int = DEFAULT_MAX_NODES,
) -> dict[str, Any]:
    if not isinstance(graph, DependencyGraph):
        raise LinkageDependencyError("analysis requires a DependencyGraph")
    for name, value in (("max_depth", max_depth), ("max_nodes", max_nodes)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise LinkageDependencyError(f"{name} must be a non-negative integer")
    nodes_by_name: dict[str, list[DependencyNode]] = {}
    for node in graph.nodes:
        nodes_by_name.setdefault(node.name, []).append(node)
    for name in nodes_by_name:
        nodes_by_name[name].sort(key=lambda node: node.id)
    for root_name in graph.roots:
        if root_name not in nodes_by_name:
            raise LinkageDependencyError(f"root node is absent: {root_name}")

    ambiguity = [
        {
            "name": name,
            "ids": [node.id for node in sorted(items, key=lambda node: node.id)],
        }
        for name, items in sorted(nodes_by_name.items())
        if len(items) > 1
    ]
    roots_report: list[dict[str, Any]] = []
    for root_name in graph.roots:
        blockers: list[dict[str, Any]] = []
        limit_reached = False
        expanded_nodes = 0
        stop = False
        root_candidates = nodes_by_name[root_name]
        if len(root_candidates) > 1:
            blockers.append(
                {
                    "path": [root_name],
                    "from": root_name,
                    "to": None,
                    "reason": "ambiguous_provider",
                    "candidate_ids": [node.id for node in root_candidates],
                }
            )
            roots_report.append(
                {
                    "root": root_name,
                    "status": "blocked",
                    "first_unresolved_edge": blockers[0],
                    "blockers": blockers,
                    "expanded_nodes": expanded_nodes,
                    "limit_reached": limit_reached,
                }
            )
            continue
        root_node = root_candidates[0]

        def explore(node: DependencyNode, path: list[str], depth: int) -> None:
            nonlocal expanded_nodes, limit_reached, stop
            if stop:
                return
            if node.needed is None:
                blockers.append(
                    {
                        "path": list(path),
                        "from": node.name,
                        "to": None,
                        "reason": "missing_edges",
                    }
                )
                return
            expanded_nodes += 1
            for dependency in node.needed:
                if stop:
                    return
                candidates = nodes_by_name.get(dependency, [])
                if not candidates:
                    blockers.append(
                        {
                            "path": [*path, dependency],
                            "from": node.name,
                            "to": dependency,
                            "reason": "missing_provider",
                        }
                    )
                    continue
                if len(candidates) > 1:
                    blockers.append(
                        {
                            "path": [*path, dependency],
                            "from": node.name,
                            "to": dependency,
                            "reason": "ambiguous_provider",
                            "candidate_ids": [item.id for item in candidates],
                        }
                    )
                    continue
                if dependency in path:
                    blockers.append(
                        {
                            "path": [*path, dependency],
                            "from": node.name,
                            "to": dependency,
                            "reason": "cycle",
                        }
                    )
                    continue
                if depth + 1 > max_depth or expanded_nodes >= max_nodes:
                    blockers.append(
                        {
                            "path": [*path, dependency],
                            "from": node.name,
                            "to": dependency,
                            "reason": "traversal_limit",
                        }
                    )
                    limit_reached = True
                    stop = True
                    return
                explore(candidates[0], [*path, dependency], depth + 1)

        explore(root_node, [root_name], 0)
        roots_report.append(
            {
                "root": root_name,
                "status": "blocked" if blockers else "resolved",
                "first_unresolved_edge": blockers[0] if blockers else None,
                "blockers": blockers,
                "expanded_nodes": expanded_nodes,
                "limit_reached": limit_reached,
            }
        )
    return {
        "schema": REPORT_SCHEMA,
        "scope": (
            "Synthetic dependency fixture traversal only; missing relationships "
            "are reported as blockers and never guessed."
        ),
        "limits": {"max_depth": max_depth, "max_nodes": max_nodes},
        "ambiguous_provider_names": ambiguity,
        "summary": {
            "roots": len(roots_report),
            "resolved": sum(1 for row in roots_report if row["status"] == "resolved"),
            "blocked": sum(1 for row in roots_report if row["status"] == "blocked"),
            "limit_hit": sum(1 for row in roots_report if row["limit_reached"]),
        },
        "roots": roots_report,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.linkage_dependency",
        description="Synthetic dependency blocker report.",
    )
    parser.add_argument("--graph", required=True)
    parser.add_argument("--max-depth", type=int, default=DEFAULT_MAX_DEPTH)
    parser.add_argument("--max-nodes", type=int, default=DEFAULT_MAX_NODES)
    args = parser.parse_args(argv)
    try:
        graph = load_dependency_graph(args.graph)
        result = analyze_dependency_graph(
            graph, max_depth=args.max_depth, max_nodes=args.max_nodes
        )
    except (LinkageDependencyError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
