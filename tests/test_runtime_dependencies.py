from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.lab_dependencies import (
    InventoryError,
    parse_inventory,
    parse_package_records,
    read_inventory,
    validate_guest_path,
    validate_library_name,
    validate_relative_path,
    validate_version_field,
    validate_version_label,
)

FIXTURE = Path("tests/fixtures/runtime/snapshot")


class StaticInventoryReaderTests(unittest.TestCase):
    def _inventory_data(self) -> dict:
        return json.loads(
            (FIXTURE / "elf-dependencies.json").read_text(encoding="utf-8")
        )

    def test_direct_and_recursive_names_are_distinct(self) -> None:
        inventory = read_inventory(FIXTURE / "elf-dependencies.json")
        self.assertEqual(inventory.direct_names, ("libdemo.so", "libdup.so.1"))
        recursive = inventory.recursive_inventory()
        self.assertEqual(recursive.direct, ("libdemo.so", "libdup.so.1"))
        self.assertEqual(
            recursive.recursive,
            ("ld-demo.so.1", "libbase.so.1", "libdemo.so", "libdup.so.1"),
        )
        self.assertEqual(
            recursive.covered_names,
            ("libbase.so.1", "libdemo.so", "libdup.so.1"),
        )
        self.assertEqual(recursive.missing_names, ("ld-demo.so.1",))
        self.assertEqual(recursive.incomplete_names, ())
        self.assertEqual(
            recursive.edges,
            {
                "libbase.so.1": (),
                "libdemo.so": ("libbase.so.1",),
                "libdup.so.1": (),
            },
        )
        self.assertEqual(recursive.summary()["direct_count"], 2)
        self.assertEqual(recursive.summary()["recursive_count"], 4)

    def test_missing_parent_relationships_do_not_invent_edges(self) -> None:
        data = self._inventory_data()
        # Remove the explicit dependency list from libdemo.so.  Its path prefix
        # and the presence of libbase.so.1 elsewhere must not create an edge.
        del data["candidates"]["libdemo.so"][0]["needed"]
        inventory = parse_inventory(data)
        self.assertEqual(
            inventory.incomplete_candidates,
            (("libdemo.so", "aaaa/lib/libdemo.so"),),
        )
        recursive = inventory.recursive_inventory()
        self.assertNotIn("libbase.so.1", recursive.recursive)
        self.assertEqual(
            recursive.recursive,
            ("ld-demo.so.1", "libdemo.so", "libdup.so.1"),
        )
        self.assertEqual(recursive.incomplete_names, ("libdemo.so",))
        self.assertNotIn("libdemo.so", recursive.edges)
        self.assertEqual(recursive.missing_names, ("ld-demo.so.1",))

    def test_missing_candidate_is_reported_not_connected(self) -> None:
        data = self._inventory_data()
        data["needed"].append("libghost.so.9")
        recursive = parse_inventory(data).recursive_inventory()
        self.assertIn("libghost.so.9", recursive.recursive)
        self.assertIn("libghost.so.9", recursive.missing_names)
        self.assertNotIn("libghost.so.9", recursive.edges)

    def test_validation_of_types_paths_names_and_versions(self) -> None:
        self.assertEqual(validate_version_field("130.026.001", "v"), "130.026.001")
        self.assertEqual(validate_version_label("GLIBCXX_3.4.14", "v"), "GLIBCXX_3.4.14")
        self.assertEqual(validate_relative_path("2465/lib/libc.so.6", "p"), "2465/lib/libc.so.6")
        self.assertEqual(validate_guest_path("/lib/ld-linux.so.3", "p"), "/lib/ld-linux.so.3")
        self.assertEqual(validate_library_name("libstdc++.so.6", "n"), "libstdc++.so.6")
        validators = [
            (validate_version_field, "1.2"),
            (validate_version_label, "GLIBC_PRIVATE"),
            (validate_relative_path, "/lib/libc.so.6"),
            (validate_relative_path, "../lib/libc.so.6"),
            (validate_relative_path, "2465//libc.so.6"),
            (validate_relative_path, "2465\\libc.so.6"),
            (validate_guest_path, "lib/ld.so"),
            (validate_guest_path, "/lib/../ld.so"),
            (validate_library_name, "lib/libdemo.so"),
            (validate_library_name, ""),
            (validate_library_name, True),
        ]
        for validator, value in validators:
            with self.subTest(validator=validator.__name__, value=value):
                with self.assertRaises(InventoryError):
                    validator(value, "field")

    def test_rejects_bad_inventory_structure_duplicate_keys_and_paths(self) -> None:
        baseline = self._inventory_data()
        mutations = [
            lambda d: d.update(version="1.2"),
            lambda d: d.update(extra=1),
            lambda d: d.update(interpreter="/lib/../ld.so"),
            lambda d: d.update(root="aaaa/../bin/demo"),
            lambda d: d["needed"].append("libdemo.so"),
            lambda d: d["candidates"]["libdup.so.1"].append(
                {"path": "bbbb/lib/libdup.so.1a", "needed": []}
            ),
            lambda d: d["candidates"]["libdup.so.1"][0].update(path="/bbbb/x"),
            lambda d: d["candidates"]["libdemo.so"][0].update(needed="libbase.so.1"),
            lambda d: d["candidates"]["libdemo.so"][0].update(extra=True),
            lambda d: d["observed_version_tags"]["aaaa/bin/demo"].append("bad"),
        ]
        for index, mutate in enumerate(mutations):
            with self.subTest(case=index):
                data = json.loads(json.dumps(baseline))
                mutate(data)
                with self.assertRaises(InventoryError):
                    parse_inventory(data)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "inventory.json"
            path.write_text('{"version":"1.2.3","version":"1.2.4"}', encoding="utf-8")
            with self.assertRaisesRegex(InventoryError, "duplicate JSON key"):
                read_inventory(path)
            with self.assertRaises(InventoryError):
                read_inventory(Path(folder) / "missing.json")

    def test_package_record_validation(self) -> None:
        package = json.loads(
            (FIXTURE / "package-map.json").read_text(encoding="utf-8")
        )
        records = parse_package_records(package)
        self.assertEqual([row["id"] for row in records], ["0000AAAA", "0000BBBB"])
        self.assertEqual(records[0]["version"], "1.2.3")
        self.assertEqual(len(records[0]["files"]), 3)
        package["packages"][1]["files"].append("aaaa/evil")
        with self.assertRaisesRegex(InventoryError, "component prefix"):
            parse_package_records(package)


if __name__ == "__main__":
    unittest.main()
