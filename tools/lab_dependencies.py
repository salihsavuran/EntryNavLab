"""Reusable, data-only reader for static ELF dependency inventories.

The reader never opens a listed library or executes anything.  It separates
the direct DT_NEEDED names from names reached through explicit candidate
``needed`` edges.  If a candidate has no recorded parent/dependency list, it
is kept as incomplete and no edge is invented from its path or prefix.
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

PACKAGE_ID_RE = re.compile(r"^[0-9A-F]{8}$")
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
VERSION_LABEL_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*_[0-9]+(?:\.[0-9]+)*$")


class InventoryError(ValueError):
    """Raised for malformed or hostile static inventory data."""


@dataclass(frozen=True)
class Candidate:
    path: str
    needed: tuple[str, ...] | None

    @property
    def has_parent_relationships(self) -> bool:
        return self.needed is not None


@dataclass(frozen=True)
class DependencyInventory:
    version: str
    root: str
    interpreter: str
    abi: str
    direct_needed: tuple[str, ...]
    observed_version_tags: Mapping[str, tuple[str, ...]]
    candidates: Mapping[str, tuple[Candidate, ...]]
    incomplete_candidates: tuple[tuple[str, str], ...]

    @property
    def direct_names(self) -> tuple[str, ...]:
        return self.direct_needed

    @property
    def interpreter_name(self) -> str:
        return self.interpreter.rsplit("/", 1)[-1]

    def candidates_for(self, name: str) -> tuple[Candidate, ...]:
        return self.candidates.get(name, ())

    def recursive_inventory(self, *, include_interpreter: bool = True) -> "RecursiveInventory":
        pending = list(self.direct_needed)
        if include_interpreter:
            pending.append(self.interpreter_name)
        seen: set[str] = set()
        edges: dict[str, tuple[str, ...]] = {}
        covered: set[str] = set()
        missing: set[str] = set()
        incomplete: set[str] = set()
        while pending:
            name = pending.pop(0)
            if name in seen:
                continue
            seen.add(name)
            entries = self.candidates_for(name)
            if not entries:
                missing.add(name)
                continue
            covered.add(name)
            explicit_dependencies: list[str] = []
            has_explicit = False
            for entry in entries:
                if entry.needed is None:
                    # Missing parent relationship: do not assume an empty
                    # list and do not infer edges from the path prefix.
                    incomplete.add(name)
                    continue
                has_explicit = True
                for dependency in entry.needed:
                    if dependency not in explicit_dependencies:
                        explicit_dependencies.append(dependency)
                    if dependency not in seen:
                        pending.append(dependency)
            if has_explicit:
                edges[name] = tuple(explicit_dependencies)
        return RecursiveInventory(
            direct_names=tuple(self.direct_needed),
            recursive_names=tuple(sorted(seen)),
            covered_names=tuple(sorted(covered)),
            missing_names=tuple(sorted(missing)),
            incomplete_names=tuple(sorted(incomplete)),
            edges={name: edges[name] for name in sorted(edges)},
        )


@dataclass(frozen=True)
class RecursiveInventory:
    direct_names: tuple[str, ...]
    recursive_names: tuple[str, ...]
    covered_names: tuple[str, ...]
    missing_names: tuple[str, ...]
    incomplete_names: tuple[str, ...]
    edges: Mapping[str, tuple[str, ...]]

    @property
    def direct(self) -> tuple[str, ...]:
        return self.direct_names

    @property
    def recursive(self) -> tuple[str, ...]:
        return self.recursive_names

    def summary(self) -> dict[str, Any]:
        return {
            "direct_count": len(self.direct_names),
            "recursive_count": len(self.recursive_names),
            "covered_count": len(self.covered_names),
            "missing_count": len(self.missing_names),
            "missing_names": list(self.missing_names),
            "incomplete_count": len(self.incomplete_names),
            "incomplete_names": list(self.incomplete_names),
        }


def _duplicate_key_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise InventoryError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _as_dict(value: Any, label: str, required: set[str], optional: set[str] | None = None) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise InventoryError(f"{label} must be an object")
    optional = optional or set()
    keys = set(value)
    missing = sorted(required - keys)
    extra = sorted(keys - required - optional)
    if missing or extra:
        raise InventoryError(
            f"{label} keys mismatch (missing={missing}, extra={extra})"
        )
    return value


def _as_string(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise InventoryError(f"{label} must be a non-empty string")
    return value


def _as_list(value: Any, label: str) -> list[Any]:
    if not isinstance(value, list):
        raise InventoryError(f"{label} must be a list")
    return value


def validate_version_field(value: Any, label: str) -> str:
    text = _as_string(value, label)
    if not VERSION_RE.fullmatch(text):
        raise InventoryError(f"{label} must be a three-part numeric version: {text!r}")
    return text


def validate_version_label(value: Any, label: str) -> str:
    text = _as_string(value, label)
    if not VERSION_LABEL_RE.fullmatch(text):
        raise InventoryError(f"{label} is not a version label: {text!r}")
    return text


def validate_relative_path(value: Any, label: str) -> str:
    text = _as_string(value, label)
    if "\x00" in text or "\\" in text:
        raise InventoryError(f"{label} contains a forbidden character")
    if text.startswith("/") or re.match(r"^[A-Za-z]:", text):
        raise InventoryError(f"{label} must be relative: {text!r}")
    if any(part in ("", ".", "..") for part in text.split("/")):
        raise InventoryError(f"{label} is not a clean relative path: {text!r}")
    return text


def validate_guest_path(value: Any, label: str) -> str:
    text = _as_string(value, label)
    if "\x00" in text or "\\" in text:
        raise InventoryError(f"{label} contains a forbidden character")
    if not text.startswith("/") or text.startswith("//"):
        raise InventoryError(f"{label} must be a single guest-absolute path: {text!r}")
    if any(part in ("", ".", "..") for part in text[1:].split("/")):
        raise InventoryError(f"{label} is not a normalized guest path: {text!r}")
    return text


def validate_library_name(value: Any, label: str) -> str:
    text = _as_string(value, label)
    if any(ch in text for ch in ("\x00", "/", "\\")) or text in (".", ".."):
        raise InventoryError(f"{label} must be a plain library name: {text!r}")
    return text


def _name_list(value: Any, label: str) -> tuple[str, ...]:
    result: list[str] = []
    seen: set[str] = set()
    for index, raw_name in enumerate(_as_list(value, label)):
        name = validate_library_name(raw_name, f"{label}[{index}]")
        if name in seen:
            raise InventoryError(f"duplicate name in {label}: {name!r}")
        seen.add(name)
        result.append(name)
    return tuple(result)


def parse_inventory(data: Any) -> DependencyInventory:
    root = _as_dict(
        data,
        "inventory",
        {
            "version",
            "root",
            "interpreter",
            "abi",
            "needed",
            "observed_version_tags",
            "candidates",
        },
    )
    version = validate_version_field(root["version"], "inventory.version")
    root_path = validate_relative_path(root["root"], "inventory.root")
    interpreter = validate_guest_path(root["interpreter"], "inventory.interpreter")
    abi = _as_string(root["abi"], "inventory.abi")
    direct = _name_list(root["needed"], "inventory.needed")

    observed_raw = root["observed_version_tags"]
    if not isinstance(observed_raw, dict):
        raise InventoryError("inventory.observed_version_tags must be an object")
    observed: dict[str, tuple[str, ...]] = {}
    for raw_path, raw_labels in observed_raw.items():
        path = validate_relative_path(raw_path, "observed_version_tags key")
        labels: list[str] = []
        for index, raw_label in enumerate(
            _as_list(raw_labels, f"observed_version_tags[{path!r}]")
        ):
            label = validate_version_label(
                raw_label, f"observed_version_tags[{path!r}][{index}]"
            )
            if label in labels:
                raise InventoryError(f"duplicate version label {label!r} for {path!r}")
            labels.append(label)
        observed[path] = tuple(labels)

    candidates_raw = root["candidates"]
    if not isinstance(candidates_raw, dict):
        raise InventoryError("inventory.candidates must be an object")
    candidates: dict[str, tuple[Candidate, ...]] = {}
    incomplete: list[tuple[str, str]] = []
    for raw_name, raw_entries in candidates_raw.items():
        name = validate_library_name(raw_name, "candidates key")
        entries: list[Candidate] = []
        seen_paths: set[str] = set()
        for index, raw_entry in enumerate(
            _as_list(raw_entries, f"candidates[{name!r}]")
        ):
            label = f"candidates[{name!r}][{index}]"
            entry = _as_dict(raw_entry, label, {"path"}, {"needed"})
            path = validate_relative_path(entry["path"], f"{label}.path")
            if path in seen_paths:
                raise InventoryError(f"duplicate candidate path for {name!r}: {path}")
            seen_paths.add(path)
            if "needed" in entry:
                needed: tuple[str, ...] | None = _name_list(
                    entry["needed"], f"{label}.needed"
                )
            else:
                needed = None
                incomplete.append((name, path))
            entries.append(Candidate(path=path, needed=needed))
        candidates[name] = tuple(entries)

    return DependencyInventory(
        version=version,
        root=root_path,
        interpreter=interpreter,
        abi=abi,
        direct_needed=direct,
        observed_version_tags=observed,
        candidates=candidates,
        incomplete_candidates=tuple(incomplete),
    )


def read_inventory(path: str | Path) -> DependencyInventory:
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise InventoryError(f"cannot read inventory {file_path.name}: {exc}") from exc
    try:
        data = json.loads(text, object_pairs_hook=_duplicate_key_hook)
    except json.JSONDecodeError as exc:
        raise InventoryError(f"invalid inventory JSON: {exc}") from exc
    return parse_inventory(data)


def parse_package_records(data: Any) -> tuple[dict[str, Any], ...]:
    """Validate the minimal package-map rows used by runtime fixtures."""
    root = _as_dict(data, "package-map", {"platform", "scope", "packages"})
    _as_string(root["platform"], "package-map.platform")
    _as_string(root["scope"], "package-map.scope")
    packages: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    seen_paths: set[str] = set()
    for index, raw_package in enumerate(_as_list(root["packages"], "packages")):
        label = f"packages[{index}]"
        package = _as_dict(raw_package, label, {"id", "version", "note", "files"})
        package_id = _as_string(package["id"], f"{label}.id")
        if not PACKAGE_ID_RE.fullmatch(package_id):
            raise InventoryError(f"{label}.id must be eight uppercase hex digits")
        if package_id in seen_ids:
            raise InventoryError(f"duplicate package id: {package_id}")
        seen_ids.add(package_id)
        version = validate_version_field(package["version"], f"{label}.version")
        _as_string(package["note"], f"{label}.note")
        prefix = package_id[-4:].lower()
        checked_files: list[str] = []
        for file_index, raw_path in enumerate(
            _as_list(package["files"], f"{label}.files")
        ):
            path = validate_relative_path(
                raw_path, f"{label}.files[{file_index}]"
            )
            if path.split("/", 1)[0] != prefix:
                raise InventoryError(
                    f"{label}.files[{file_index}] does not match component prefix {prefix!r}"
                )
            if path in seen_paths:
                raise InventoryError(f"duplicate package path: {path}")
            seen_paths.add(path)
            checked_files.append(path)
        packages.append(
            {
                "id": package_id,
                "version": version,
                "note": package["note"],
                "files": checked_files,
            }
        )
    return tuple(packages)


GRAPH_SCHEMA = "entrynav-lab-dependency-graph/v1"
GRAPH_REPORT_SCHEMA = "entrynav-lab-dependency-graph-report/v1"


@dataclass(frozen=True)
class VersionRequirement:
    soname: str
    versions: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {"soname": self.soname, "versions": list(self.versions)}


@dataclass(frozen=True)
class GraphObject:
    path: str
    soname: str
    provided_versions: tuple[str, ...] = ()
    needed: tuple[VersionRequirement, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "soname": self.soname,
            "provided_versions": list(self.provided_versions),
            "needed": [requirement.to_dict() for requirement in self.needed],
        }


@dataclass(frozen=True)
class GraphRoot:
    path: str
    interpreter: str
    needed: tuple[VersionRequirement, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "interpreter": self.interpreter,
            "needed": [requirement.to_dict() for requirement in self.needed],
        }


@dataclass(frozen=True)
class DependencyGraph:
    loader: GraphObject
    root: GraphRoot
    providers: tuple[GraphObject, ...]


def _graph_version_list(value: Any, label: str) -> tuple[str, ...]:
    versions: list[str] = []
    for index, raw in enumerate(_as_list(value, label)):
        version = validate_version_label(raw, f"{label}[{index}]")
        if version in versions:
            raise InventoryError(f"duplicate version label in {label}: {version!r}")
        versions.append(version)
    return tuple(versions)


def _graph_requirements(value: Any, label: str) -> tuple[VersionRequirement, ...]:
    requirements: list[VersionRequirement] = []
    seen: set[str] = set()
    for index, raw in enumerate(_as_list(value, label)):
        item_label = f"{label}[{index}]"
        entry = _as_dict(raw, item_label, {"soname", "versions"})
        soname = validate_library_name(entry["soname"], f"{item_label}.soname")
        if soname in seen:
            raise InventoryError(f"duplicate requirement SONAME in {label}: {soname!r}")
        seen.add(soname)
        versions = _graph_version_list(entry["versions"], f"{item_label}.versions")
        requirements.append(VersionRequirement(soname=soname, versions=versions))
    return tuple(requirements)


def parse_dependency_graph(data: Any) -> DependencyGraph:
    root = _as_dict(data, "dependency-graph", {"schema", "loader", "root", "providers"})
    if root["schema"] != GRAPH_SCHEMA:
        raise InventoryError(f"unsupported dependency graph schema: {root['schema']!r}")
    loader_raw = _as_dict(
        root["loader"], "dependency-graph.loader", {"path", "soname", "provided_versions"}
    )
    loader = GraphObject(
        path=validate_relative_path(loader_raw["path"], "dependency-graph.loader.path"),
        soname=validate_library_name(loader_raw["soname"], "dependency-graph.loader.soname"),
        provided_versions=_graph_version_list(
            loader_raw["provided_versions"], "dependency-graph.loader.provided_versions"
        ),
    )
    root_raw = _as_dict(
        root["root"], "dependency-graph.root", {"path", "interpreter", "needed"}
    )
    graph_root = GraphRoot(
        path=validate_relative_path(root_raw["path"], "dependency-graph.root.path"),
        interpreter=validate_library_name(
            root_raw["interpreter"], "dependency-graph.root.interpreter"
        ),
        needed=_graph_requirements(root_raw["needed"], "dependency-graph.root.needed"),
    )
    providers_raw = _as_list(root["providers"], "dependency-graph.providers")
    providers: list[GraphObject] = []
    seen_paths: set[str] = {loader.path, graph_root.path}
    for index, raw in enumerate(providers_raw):
        label = f"dependency-graph.providers[{index}]"
        entry = _as_dict(raw, label, {"path", "soname", "provided_versions", "needed"})
        path = validate_relative_path(entry["path"], f"{label}.path")
        if path in seen_paths:
            raise InventoryError(f"duplicate dependency graph path: {path}")
        seen_paths.add(path)
        providers.append(
            GraphObject(
                path=path,
                soname=validate_library_name(entry["soname"], f"{label}.soname"),
                provided_versions=_graph_version_list(
                    entry["provided_versions"], f"{label}.provided_versions"
                ),
                needed=_graph_requirements(entry["needed"], f"{label}.needed"),
            )
        )
    return DependencyGraph(loader=loader, root=graph_root, providers=tuple(providers))


def load_dependency_graph(path: str | Path) -> DependencyGraph:
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise InventoryError(f"cannot read dependency graph {file_path.name}: {exc}") from exc
    try:
        data = json.loads(text, object_pairs_hook=_duplicate_key_hook)
    except json.JSONDecodeError as exc:
        raise InventoryError(f"invalid dependency graph JSON: {exc}") from exc
    return parse_dependency_graph(data)


def analyze_dependency_graph(graph: DependencyGraph) -> dict[str, Any]:
    """Analyze synthetic loader/SONAME/version metadata without loading anything."""
    if not isinstance(graph, DependencyGraph):
        raise InventoryError("dependency graph analysis requires a DependencyGraph")
    sources: list[GraphObject] = [graph.loader, *graph.providers]
    by_soname: dict[str, list[GraphObject]] = {}
    for source in sources:
        by_soname.setdefault(source.soname, []).append(source)
    for soname in by_soname:
        by_soname[soname].sort(key=lambda item: item.path)

    missing_map: dict[str, set[str]] = {}
    ambiguous_map: dict[str, list[str]] = {}
    missing_versions: list[dict[str, Any]] = []

    def check_requirement(requester: str, requirement: VersionRequirement) -> None:
        candidates = by_soname.get(requirement.soname, [])
        if not candidates:
            missing_map.setdefault(requirement.soname, set()).add(requester)
            return
        if len(candidates) > 1:
            ambiguous_map[requirement.soname] = sorted(item.path for item in candidates)
            return
        provider = candidates[0]
        missing = sorted(
            set(requirement.versions) - set(provider.provided_versions)
        )
        if missing:
            missing_versions.append(
                {
                    "required_by": requester,
                    "soname": requirement.soname,
                    "missing_versions": missing,
                    "available_versions": sorted(provider.provided_versions),
                }
            )

    # Interpreter requirement first (no version labels on the root field).
    check_requirement(
        graph.root.path,
        VersionRequirement(soname=graph.root.interpreter, versions=()),
    )
    for requirement in graph.root.needed:
        check_requirement(graph.root.path, requirement)
    for provider in graph.providers:
        for requirement in provider.needed:
            check_requirement(provider.path, requirement)
    for soname, paths in list(ambiguous_map.items()):
        # Keep ambiguity even when no requirement currently asks for it.
        if len(by_soname[soname]) > 1:
            ambiguous_map[soname] = sorted(item.path for item in by_soname[soname])
    # Also report duplicate SONAME providers not referenced by any requirement.
    for soname, entries in by_soname.items():
        if len(entries) > 1:
            ambiguous_map[soname] = sorted(item.path for item in entries)

    adjacency: dict[str, set[str]] = {soname: set() for soname in by_soname}
    for source in graph.providers:
        for requirement in source.needed:
            if requirement.soname in by_soname:
                adjacency[source.soname].add(requirement.soname)

    cycles: set[tuple[str, ...]] = set()

    def dfs(start: str, current: str, path: list[str], visited: set[str]) -> None:
        for next_node in sorted(adjacency.get(current, ())):
            if next_node == start:
                cycles.add(tuple([*path, start]))
            elif next_node not in visited and next_node > start:
                visited.add(next_node)
                path.append(next_node)
                dfs(start, next_node, path, visited)
                path.pop()
                visited.remove(next_node)

    for start in sorted(adjacency):
        dfs(start, start, [start], {start})

    interpreter_candidates = by_soname.get(graph.root.interpreter, [])
    missing_providers = [
        {"soname": soname, "required_by": sorted(requesters)}
        for soname, requesters in sorted(missing_map.items())
    ]
    missing_versions.sort(
        key=lambda item: (item["soname"], item["required_by"], item["missing_versions"])
    )
    ambiguous_providers = [
        {"soname": soname, "providers": paths}
        for soname, paths in sorted(ambiguous_map.items())
    ]
    cycle_list = [list(cycle) for cycle in sorted(cycles)]
    issues = bool(
        missing_providers or missing_versions or ambiguous_providers or cycle_list
    )
    return {
        "schema": GRAPH_REPORT_SCHEMA,
        "loader": {
            "path": graph.loader.path,
            "soname": graph.loader.soname,
            "provided_versions": sorted(graph.loader.provided_versions),
            "matches_interpreter": graph.loader.soname == graph.root.interpreter,
            "interpreter_provider_paths": sorted(
                item.path for item in interpreter_candidates
            ),
        },
        "missing_providers": missing_providers,
        "missing_version_requirements": missing_versions,
        "ambiguous_providers": ambiguous_providers,
        "cycles": cycle_list,
        "summary": {
            "provider_count": len(graph.providers),
            "missing_providers": len(missing_providers),
            "missing_version_requirements": len(missing_versions),
            "ambiguous_providers": len(ambiguous_providers),
            "cycles": len(cycle_list),
        },
        "status": "issues" if issues else "ok",
    }


def main(argv: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if argv is None else argv)
    if arguments == ["--help"]:
        print("Usage: python3 -m tools.lab_dependencies INVENTORY_JSON")
        return 0
    if len(arguments) != 1:
        print("error: expected exactly one inventory JSON path", file=sys.stderr)
        return 2
    try:
        inventory = read_inventory(arguments[0])
    except InventoryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    result = inventory.recursive_inventory()
    print(
        json.dumps(
            {
                "version": inventory.version,
                "root": inventory.root,
                "interpreter": inventory.interpreter,
                "direct_names": list(inventory.direct_names),
                "recursive": result.summary(),
                "incomplete_candidates": [
                    {"name": name, "path": path}
                    for name, path in inventory.incomplete_candidates
                ],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
