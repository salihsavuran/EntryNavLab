from __future__ import annotations

import json
import unittest

from tools.lab_inventory import (
    InventoryError,
    SCHEMA,
    compare_inventories,
    parse_inventory,
)


def inventory(records: list[dict]) -> object:
    return parse_inventory({"schema": SCHEMA, "records": records})


def record(
    component_class: str,
    component_id: str,
    version: str,
    role: str | None = None,
) -> dict:
    result = {
        "component_class": component_class,
        "id": component_id,
        "version": version,
    }
    if role is not None:
        result["role"] = role
    return result


class InventoryComparisonTests(unittest.TestCase):
    def test_exact_match_version_mismatch_missing_and_unexpected(self) -> None:
        expected = inventory(
            [
                record("SWFL", "0000225D", "100.011.001", "runtime"),
                record("SWFL", "0000225E", "130.026.001", "hmi"),
                record("HWEL", "0000246D", "130.026.001", "boot"),
            ]
        )
        supplied = inventory(
            [
                record("SWFL", "0000225E", "130.026.002", "hmi"),
                record("SWFL", "0000225F", "130.026.001", "comparison"),
                record("HWEL", "0000246D", "130.026.001", "boot"),
            ]
        )
        comparison = compare_inventories(expected, supplied)
        self.assertEqual(comparison["schema"], "entrynav-lab-inventory-comparison/v1")
        self.assertEqual(
            comparison["summary"],
            {
                "exact_match": 1,
                "version_mismatch": 1,
                "missing": 1,
                "unexpected": 1,
                "conflicting_evidence": 0,
                "total": 4,
            },
        )
        by_id = {row["id"]: row for row in comparison["results"]}
        self.assertEqual(by_id["0000225D"]["status"], "missing")
        self.assertEqual(by_id["0000225E"]["status"], "version_mismatch")
        self.assertEqual(by_id["0000225E"]["expected_version"], "130.026.001")
        self.assertEqual(by_id["0000225E"]["supplied_version"], "130.026.002")
        self.assertEqual(by_id["0000225F"]["status"], "unexpected")
        self.assertEqual(by_id["0000246D"]["status"], "exact_match")
        self.assertEqual(by_id["0000225D"]["expected"]["role"], "runtime")
        self.assertEqual(by_id["0000225D"]["supplied"], None)
        # Deterministic repeat and canonical ID ordering.
        self.assertEqual(comparison, compare_inventories(expected, supplied))
        self.assertEqual(
            [row["id"] for row in comparison["results"]],
            ["0000225D", "0000225E", "0000225F", "0000246D"],
        )
        json.dumps(comparison, sort_keys=True)

    def test_adjacent_ids_are_distinct_and_never_prefix_matched(self) -> None:
        expected_225d = inventory(
            [record("SWFL", "0000225D", "100.011.001", "runtime")]
        )
        supplied_225e_same_version = inventory(
            [record("SWFL", "0000225E", "100.011.001", "runtime")]
        )
        comparison = compare_inventories(expected_225d, supplied_225e_same_version)
        self.assertEqual(
            comparison["summary"],
            {
                "exact_match": 0,
                "version_mismatch": 0,
                "missing": 1,
                "unexpected": 1,
                "conflicting_evidence": 0,
                "total": 2,
            },
        )
        by_id = {row["id"]: row for row in comparison["results"]}
        self.assertEqual(by_id["0000225D"]["status"], "missing")
        self.assertEqual(by_id["0000225E"]["status"], "unexpected")
        self.assertNotEqual(by_id["0000225D"]["status"], "exact_match")

        # Reversed direction also keeps adjacent IDs separate.
        reverse = compare_inventories(
            inventory([record("SWFL", "0000225E", "130.026.001", "hmi")]),
            inventory([record("SWFL", "0000225D", "130.026.001", "hmi")]),
        )
        self.assertEqual(reverse["summary"]["missing"], 1)
        self.assertEqual(reverse["summary"]["unexpected"], 1)
        self.assertEqual(reverse["summary"]["exact_match"], 0)

        # Presence of both adjacent IDs matches each exactly once.
        both_expected = inventory(
            [
                record("SWFL", "0000225D", "100.011.001", "runtime"),
                record("SWFL", "0000225E", "130.026.001", "hmi"),
            ]
        )
        both_supplied = inventory(
            [
                record("SWFL", "0000225D", "100.011.001", "runtime"),
                record("SWFL", "0000225E", "130.026.001", "hmi"),
            ]
        )
        matched = compare_inventories(both_expected, both_supplied)
        self.assertEqual(matched["summary"]["exact_match"], 2)
        self.assertEqual(
            [row["id"] for row in matched["results"]],
            ["0000225D", "0000225E"],
        )

    def test_conflicting_evidence_class_and_role(self) -> None:
        class_conflict = compare_inventories(
            inventory([record("SWFL", "0000225E", "130.026.001", "hmi")]),
            inventory([record("HWEL", "0000225E", "130.026.001", "hmi")]),
        )
        self.assertEqual(class_conflict["summary"]["conflicting_evidence"], 1)
        self.assertEqual(class_conflict["summary"]["exact_match"], 0)
        self.assertEqual(
            class_conflict["summary"]["missing"], 0
        )
        self.assertEqual(class_conflict["summary"]["unexpected"], 0)
        row = class_conflict["results"][0]
        self.assertEqual(row["status"], "conflicting_evidence")
        self.assertEqual(row["expected_component_class"], "SWFL")
        self.assertEqual(row["supplied_component_class"], "HWEL")
        self.assertIn("component class differs", row["reason"])

        role_conflict = compare_inventories(
            inventory([record("SWFL", "0000225E", "130.026.001", "hmi")]),
            inventory([record("SWFL", "0000225E", "130.026.001", "runtime")]),
        )
        self.assertEqual(role_conflict["summary"]["conflicting_evidence"], 1)
        self.assertEqual(
            role_conflict["results"][0]["status"], "conflicting_evidence"
        )
        self.assertIn("role evidence differs", role_conflict["results"][0]["reason"])

        # Role known on only one side is not a contradiction.
        one_role = compare_inventories(
            inventory([record("SWFL", "0000225E", "130.026.001", "hmi")]),
            inventory([record("SWFL", "0000225E", "130.026.001", None)]),
        )
        self.assertEqual(one_role["summary"]["exact_match"], 1)

    def test_invalid_comparison_arguments_rejected(self) -> None:
        valid = inventory([])
        with self.assertRaises(InventoryError):
            compare_inventories(valid, {})  # type: ignore[arg-type]
        with self.assertRaises(InventoryError):
            compare_inventories([], valid)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
