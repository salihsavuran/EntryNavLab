"""Offline metadata-only lab inventory reader and validator.

Only synthetic JSON metadata is accepted.  The tool never crawls, downloads,
reads firmware or loads libraries.  Optional provenance is descriptive text
(which summary rendering later redacts); unknown fields (including personal
fields) are rejected.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

SCHEMA = "entrynav-lab-inventory/v1"
SUMMARY_SCHEMA = "entrynav-lab-inventory-summary/v1"
REDACTED_PATH = "[redacted-path]"
_PATH_PATTERNS = (
    re.compile(r"file://[^\s\"'<>|,;)\]]+"),
    re.compile(
        r"(?<![A-Za-z0-9_:/])/(?:[A-Za-z0-9._~+@%-]+/)*"
        r"[A-Za-z0-9_~+@%-](?:[A-Za-z0-9._~+@%-]*[A-Za-z0-9_~+@%-])?"
    ),
    re.compile(
        r"(?<![A-Za-z0-9_])~/(?:[A-Za-z0-9._~+@%-]+/)*"
        r"[A-Za-z0-9_~+@%-](?:[A-Za-z0-9._~+@%-]*[A-Za-z0-9_~+@%-])?"
    ),
    re.compile(r"(?<![A-Za-z0-9_])(?:[A-Za-z]:\\|\\\\)[^\s\"'<>|,;)\]]+"),
)
COMPARISON_SCHEMA = "entrynav-lab-inventory-comparison/v1"
COMPARISON_STATUSES = (
    "exact_match",
    "version_mismatch",
    "missing",
    "unexpected",
    "conflicting_evidence",
)
COMPONENT_CLASS_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]{0,15}$")
COMPONENT_ID_RE = re.compile(r"^[0-9A-Fa-f]{8}$")
VERSION_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
MAX_VERSION_LENGTH = 32
MAX_PROVENANCE_LENGTH = 512
ALLOWED_ROLES = frozenset(
    {
        "boot",
        "runtime",
        "hmi",
        "library",
        "service",
        "metadata",
        "diagnostic",
        "comparison",
    }
)


class InventoryError(ValueError):
    """Raised for malformed, duplicate, ambiguous or personal inventory data."""


@dataclass(frozen=True)
class InventoryRecord:
    component_class: str
    id: str
    version: str
    provenance: str | None = None
    role: str | None = None

    @property
    def key(self) -> tuple[str, str]:
        return (self.component_class, self.id)

    def to_dict(self) -> dict[str, str]:
        result = {
            "component_class": self.component_class,
            "id": self.id,
            "version": self.version,
        }
        if self.provenance is not None:
            result["provenance"] = self.provenance
        if self.role is not None:
            result["role"] = self.role
        return result


@dataclass(frozen=True)
class Inventory:
    schema: str
    records: tuple[InventoryRecord, ...]

    def by_key(self) -> dict[tuple[str, str], InventoryRecord]:
        return {record.key: record for record in self.records}

    def by_id(self) -> dict[str, InventoryRecord]:
        return {record.id: record for record in self.records}

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "records": [record.to_dict() for record in self.records],
        }


def _duplicate_key_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise InventoryError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _expect_object(
    value: Any, label: str, required: set[str], optional: set[str] | None = None
) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise InventoryError(f"{label} must be an object")
    optional = optional or set()
    missing = sorted(required - set(value))
    extra = sorted(set(value) - required - optional)
    if missing or extra:
        raise InventoryError(
            f"{label} fields invalid (missing={missing}, unknown={extra})"
        )
    return value


def _validate_version(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise InventoryError(f"{label} must be a non-empty three-part version string")
    if len(value) > MAX_VERSION_LENGTH or not VERSION_RE.fullmatch(value):
        raise InventoryError(f"{label} has malformed version: {value!r}")
    return value


def _validate_component_class(value: Any, label: str) -> str:
    if not isinstance(value, str) or not COMPONENT_CLASS_RE.fullmatch(value):
        raise InventoryError(f"{label} has malformed component class: {value!r}")
    return value.upper()


def _validate_component_id(value: Any, label: str) -> str:
    if not isinstance(value, str) or not COMPONENT_ID_RE.fullmatch(value):
        raise InventoryError(f"{label} must be an eight-digit hexadecimal ID: {value!r}")
    return value.upper()


def _validate_provenance(value: Any, label: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InventoryError(f"{label} must be a non-empty descriptive string")
    if len(value) > MAX_PROVENANCE_LENGTH:
        raise InventoryError(f"{label} exceeds {MAX_PROVENANCE_LENGTH} characters")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise InventoryError(f"{label} contains control characters")
    return value


def _validate_role(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise InventoryError(f"{label} must be one unambiguous role string")
    if value not in ALLOWED_ROLES:
        raise InventoryError(f"{label} has unsupported/ambiguous role: {value!r}")
    return value


def parse_inventory(data: Any) -> Inventory:
    root = _expect_object(data, "inventory", {"schema", "records"})
    if root["schema"] != SCHEMA:
        raise InventoryError(f"unsupported inventory schema: {root['schema']!r}")
    records_raw = root["records"]
    if not isinstance(records_raw, list):
        raise InventoryError("inventory.records must be a list")
    records: list[InventoryRecord] = []
    seen_ids: set[str] = set()
    seen_keys: set[tuple[str, str]] = set()
    for index, raw_record in enumerate(records_raw):
        label = f"inventory.records[{index}]"
        record = _expect_object(
            raw_record,
            label,
            {"component_class", "id", "version"},
            {"provenance", "role"},
        )
        component_class = _validate_component_class(
            record["component_class"], f"{label}.component_class"
        )
        component_id = _validate_component_id(record["id"], f"{label}.id")
        version = _validate_version(record["version"], f"{label}.version")
        provenance = (
            _validate_provenance(record["provenance"], f"{label}.provenance")
            if "provenance" in record
            else None
        )
        role = (
            _validate_role(record["role"], f"{label}.role")
            if "role" in record
            else None
        )
        key = (component_class, component_id)
        if component_id in seen_ids:
            raise InventoryError(f"duplicate component ID: {component_id}")
        if key in seen_keys:
            raise InventoryError(f"duplicate component key: {key!r}")
        seen_ids.add(component_id)
        seen_keys.add(key)
        records.append(
            InventoryRecord(
                component_class=component_class,
                id=component_id,
                version=version,
                provenance=provenance,
                role=role,
            )
        )
    records.sort(key=lambda record: (record.component_class, record.id))
    return Inventory(schema=SCHEMA, records=tuple(records))


def load_inventory(path: str | Path) -> Inventory:
    file_path = Path(path)
    try:
        text = file_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise InventoryError(f"cannot read inventory {file_path.name}: {exc}") from exc
    try:
        data = json.loads(text, object_pairs_hook=_duplicate_key_hook)
    except json.JSONDecodeError as exc:
        raise InventoryError(f"invalid inventory JSON: {exc}") from exc
    return parse_inventory(data)


def compare_inventories(expected: Inventory, supplied: Inventory) -> dict[str, Any]:
    """Compare two inventories by exact component class, ID and version.

    Adjacent IDs (for example 0000225D and 0000225E) are always distinct; no
    prefix, filename or shared-prefix inference is performed.  A cross-class
    ID collision or contradictory explicit roles is reported as conflicting
    evidence rather than silently matched.
    """
    if not isinstance(expected, Inventory) or not isinstance(supplied, Inventory):
        raise InventoryError("expected and supplied must both be Inventory instances")
    expected_by_id = expected.by_id()
    supplied_by_id = supplied.by_id()
    results: list[dict[str, Any]] = []
    counts = {status: 0 for status in COMPARISON_STATUSES}
    for component_id in sorted(set(expected_by_id) | set(supplied_by_id)):
        expected_record = expected_by_id.get(component_id)
        supplied_record = supplied_by_id.get(component_id)
        if expected_record is not None and supplied_record is not None:
            if expected_record.component_class != supplied_record.component_class:
                status = "conflicting_evidence"
                reason = (
                    "component class differs: "
                    f"{expected_record.component_class} vs {supplied_record.component_class}"
                )
            elif expected_record.version != supplied_record.version:
                status = "version_mismatch"
                reason = (
                    "version differs: "
                    f"{expected_record.version} vs {supplied_record.version}"
                )
            elif (
                expected_record.role is not None
                and supplied_record.role is not None
                and expected_record.role != supplied_record.role
            ):
                status = "conflicting_evidence"
                reason = (
                    "role evidence differs: "
                    f"{expected_record.role} vs {supplied_record.role}"
                )
            else:
                status = "exact_match"
                reason = "class, ID and exact version match"
        elif expected_record is not None:
            status = "missing"
            reason = "expected component ID is absent from supplied inventory"
        else:
            status = "unexpected"
            reason = "supplied component ID is absent from expected inventory"
        counts[status] += 1
        results.append(
            {
                "id": component_id,
                "status": status,
                "component_class": (
                    expected_record.component_class
                    if expected_record is not None
                    else supplied_record.component_class  # type: ignore[union-attr]
                ),
                "expected_component_class": (
                    expected_record.component_class
                    if expected_record is not None
                    else None
                ),
                "supplied_component_class": (
                    supplied_record.component_class
                    if supplied_record is not None
                    else None
                ),
                "expected_version": (
                    expected_record.version if expected_record is not None else None
                ),
                "supplied_version": (
                    supplied_record.version if supplied_record is not None else None
                ),
                "expected": (
                    expected_record.to_dict() if expected_record is not None else None
                ),
                "supplied": (
                    supplied_record.to_dict() if supplied_record is not None else None
                ),
                "reason": reason,
            }
        )
    return {
        "schema": COMPARISON_SCHEMA,
        "summary": {**counts, "total": len(results)},
        "results": results,
    }


def redact_local_paths(text: str) -> str:
    """Replace absolute local POSIX/Windows/home/file-URL paths."""
    if not isinstance(text, str):
        raise InventoryError("text to redact must be a string")
    result = text
    for pattern in _PATH_PATTERNS:
        result = pattern.sub(REDACTED_PATH, result)
    return result


def markdown_escape(value: Any) -> str:
    """Escape a dynamic value for a Markdown table/heading cell."""
    text = redact_local_paths(str(value))
    return (
        text.replace("\\", "\\\\")
        .replace("|", "\\|")
        .replace("\r", " ")
        .replace("\n", " ")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def _redacted_record(record: InventoryRecord) -> dict[str, str]:
    prepared = {
        "component_class": record.component_class,
        "id": record.id,
        "version": record.version,
    }
    if record.role is not None:
        prepared["role"] = record.role
    if record.provenance is not None:
        prepared["provenance"] = redact_local_paths(record.provenance)
    return prepared


def summarize_inventory(
    inventory: Inventory,
    *,
    label: str = "synthetic-inventory",
) -> dict[str, Any]:
    """Return a deterministic redacted JSON-ready metadata summary."""
    if not isinstance(inventory, Inventory):
        raise InventoryError("summary requires a validated Inventory")
    if not isinstance(label, str) or not label.strip():
        raise InventoryError("summary label must be a non-empty string")
    records = sorted(
        inventory.records, key=lambda record: (record.component_class, record.id)
    )
    class_counts: dict[str, int] = {}
    role_counts: dict[str, int] = {}
    prepared_records = []
    for record in records:
        prepared_records.append(_redacted_record(record))
        class_counts[record.component_class] = class_counts.get(record.component_class, 0) + 1
        role_name = record.role if record.role is not None else "unspecified"
        role_counts[role_name] = role_counts.get(role_name, 0) + 1
    return {
        "schema": SUMMARY_SCHEMA,
        "label": redact_local_paths(label),
        "scope": (
            "Synthetic metadata summary only; local paths are redacted and "
            "firmware suitability is not inferred from filenames, IDs or shared prefixes."
        ),
        "firmware_suitability_inferred": False,
        "summary": {
            "record_count": len(records),
            "component_classes": sorted(class_counts),
            "class_counts": {name: class_counts[name] for name in sorted(class_counts)},
            "role_counts": {name: role_counts[name] for name in sorted(role_counts)},
        },
        "records": prepared_records,
    }


def render_inventory_json(
    inventory: Inventory,
    *,
    label: str = "synthetic-inventory",
) -> str:
    summary = summarize_inventory(inventory, label=label)
    return json.dumps(summary, sort_keys=True, indent=2, ensure_ascii=True) + "\n"


def render_inventory_markdown(
    inventory: Inventory,
    *,
    label: str = "synthetic-inventory",
) -> str:
    summary = summarize_inventory(inventory, label=label)
    counts = summary["summary"]
    classes = ", ".join(counts["component_classes"]) or "none"
    roles = ", ".join(
        f"{name}: {count}" for name, count in counts["role_counts"].items()
    ) or "none"
    lines = [
        "# EntryNavLab synthetic inventory summary",
        "",
        "Metadata summary only; firmware suitability is not inferred.",
        "",
        f"- Label: {markdown_escape(summary['label'])}",
        f"- Records: {counts['record_count']}",
        f"- Component classes: {markdown_escape(classes)}",
        f"- Roles: {markdown_escape(roles)}",
        f"- Firmware suitability inferred: {str(summary['firmware_suitability_inferred']).lower()}",
        "",
        "## Records",
        "",
        "| Component class | ID | Version | Role | Provenance |",
        "|---|---|---|---|---|",
    ]
    for record in summary["records"]:
        lines.append(
            "| "
            + " | ".join(
                [
                    markdown_escape(record["component_class"]),
                    markdown_escape(record["id"]),
                    markdown_escape(record["version"]),
                    markdown_escape(record.get("role", "-")),
                    markdown_escape(record.get("provenance", "-")),
                ]
            )
            + " |"
        )
    return "\n".join(lines) + "\n"


def encode_inventory(inventory: Inventory) -> str:
    return json.dumps(
        inventory.to_dict(),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m tools.lab_inventory",
        description="Validate or summarize a synthetic metadata-only inventory.",
    )
    parser.add_argument("path")
    parser.add_argument(
        "--format",
        choices=("validate", "json", "markdown"),
        default="validate",
    )
    parser.add_argument("--label", default="synthetic-inventory")
    args = parser.parse_args(argv)
    try:
        inventory = load_inventory(args.path)
        if args.format == "validate":
            output = encode_inventory(inventory)
        elif args.format == "json":
            output = render_inventory_json(inventory, label=args.label)
        else:
            output = render_inventory_markdown(inventory, label=args.label)
    except InventoryError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    sys.stdout.write(output if output.endswith("\n") else output + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
