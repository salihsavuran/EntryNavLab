from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.lab_inventory import (
    SCHEMA,
    InventoryError,
    encode_inventory,
    load_inventory,
    parse_inventory,
)

FIXTURE = Path("tests/fixtures/inventory/synthetic.json")


class LabInventoryTests(unittest.TestCase):
    def baseline(self) -> dict:
        return json.loads(FIXTURE.read_text(encoding="utf-8"))

    def test_valid_synthetic_fixture_is_sorted_and_canonical(self) -> None:
        inventory = load_inventory(FIXTURE)
        self.assertEqual(inventory.schema, SCHEMA)
        self.assertEqual(
            [record.key for record in inventory.records],
            [("HWEL", "0000246D"), ("SWFL", "0000225D"), ("SWFL", "0000225E")],
        )
        first = inventory.records[1]
        self.assertEqual(first.version, "100.011.001")
        self.assertEqual(first.role, "runtime")
        self.assertEqual(
            first.provenance, "Artificial lab metadata fixture; not upstream data"
        )
        self.assertIsNone(inventory.records[0].provenance)
        self.assertEqual(inventory.by_id()["0000225E"].component_class, "SWFL")
        encoded = encode_inventory(inventory)
        self.assertEqual(encoded, encode_inventory(load_inventory(FIXTURE)))
        self.assertNotIn("\n", encoded)
        # Input order and hex/class case normalize to the same canonical form.
        data = self.baseline()
        data["records"].reverse()
        target = next(
            record for record in data["records"] if record["id"] == "0000225D"
        )
        target["id"] = "0000225d"
        target["component_class"] = "swfl"
        self.assertEqual(encode_inventory(parse_inventory(data)), encoded)

    def test_malformed_versions_ids_classes_and_schema_are_rejected(self) -> None:
        bad_versions = [
            "1.2",
            "1.2.3.4",
            "1.2.-3",
            "1.2.a",
            "",
            " 1.2.3",
            "1.2.3 ",
            "1." + "2" * 40 + ".3",
            123,
            True,
            None,
        ]
        for version in bad_versions:
            with self.subTest(version=version):
                data = self.baseline()
                data["records"][0]["version"] = version
                with self.assertRaises(InventoryError):
                    parse_inventory(data)
        for bad_id in ("225E", "0000225", "0000225EE", "0000225G", "", 123, True):
            with self.subTest(id=bad_id):
                data = self.baseline()
                data["records"][0]["id"] = bad_id
                with self.assertRaises(InventoryError):
                    parse_inventory(data)
        for bad_class in ("", "1SWFL", "SW FL", "SWFL!", "S" * 20, None, 1):
            with self.subTest(component_class=bad_class):
                data = self.baseline()
                data["records"][0]["component_class"] = bad_class
                with self.assertRaises(InventoryError):
                    parse_inventory(data)
        for bad_schema in (None, "other/v1", 1, ""):
            with self.subTest(schema=bad_schema):
                data = self.baseline()
                data["schema"] = bad_schema
                with self.assertRaises(InventoryError):
                    parse_inventory(data)
        for bad_root in (None, [], {"schema": SCHEMA}, {"schema": SCHEMA, "records": {}}):
            with self.assertRaises(InventoryError):
                parse_inventory(bad_root)

    def test_duplicates_and_ambiguous_roles_are_rejected(self) -> None:
        data = self.baseline()
        duplicate = json.loads(json.dumps(data["records"][0]))
        data["records"].append(duplicate)
        with self.assertRaisesRegex(InventoryError, "duplicate component ID"):
            parse_inventory(data)
        # Same ID with another class/case is still a duplicate ID.
        data = self.baseline()
        dup = dict(data["records"][0])
        dup["id"] = "0000225e"
        dup["component_class"] = "SWFL"
        data["records"].append(dup)
        with self.assertRaises(InventoryError):
            parse_inventory(data)
        for role in (["runtime", "hmi"], {"role": "runtime"}, "unknown", "", "RUNTIME", None, 1):
            with self.subTest(role=role):
                data = self.baseline()
                data["records"][0]["role"] = role
                with self.assertRaises(InventoryError):
                    parse_inventory(data)
        data = self.baseline()
        data["records"][0]["roles"] = ["runtime"]
        with self.assertRaises(InventoryError):
            parse_inventory(data)

    def test_unknown_personal_fields_and_bad_provenance_are_rejected(self) -> None:
        for key in ("email", "owner", "path", "local_path", "notes"):
            with self.subTest(record_key=key):
                data = self.baseline()
                data["records"][0][key] = "private"
                with self.assertRaises(InventoryError):
                    parse_inventory(data)
            with self.subTest(top_key=key):
                data = self.baseline()
                data[key] = "private"
                with self.assertRaises(InventoryError):
                    parse_inventory(data)
        for provenance in (1, "", "   ", "line\nbreak", "tab\tvalue", "x" * 513, None):
            with self.subTest(provenance=provenance):
                data = self.baseline()
                data["records"][0]["provenance"] = provenance
                with self.assertRaises(InventoryError):
                    parse_inventory(data)

    def test_duplicate_json_keys_and_unreadable_files_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "duplicate.json"
            path.write_text(
                '{"schema":"entrynav-lab-inventory/v1","schema":"entrynav-lab-inventory/v1","records":[]}',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(InventoryError, "duplicate JSON key"):
                load_inventory(path)
            malformed = Path(folder) / "malformed.json"
            malformed.write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(InventoryError, "invalid inventory JSON"):
                load_inventory(malformed)
            with self.assertRaises(InventoryError):
                load_inventory(Path(folder) / "missing.json")


if __name__ == "__main__":
    unittest.main()
