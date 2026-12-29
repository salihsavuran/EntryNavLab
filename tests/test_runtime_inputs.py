from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from tools.runtime_inputs import (
    RuntimeInputError,
    parse_elf_dependencies,
    parse_package_map,
    validate_snapshot,
)

FIXTURE = Path("tests/fixtures/runtime/snapshot")


class RuntimeInputValidationTests(unittest.TestCase):
    def test_synthetic_snapshot_counts_missing_and_duplicates(self) -> None:
        summary = validate_snapshot(FIXTURE)
        self.assertTrue(summary["hashes_verified"])
        self.assertEqual(summary["package_count"], 2)
        self.assertEqual(summary["package_ids"], ["0000AAAA", "0000BBBB"])
        self.assertEqual(summary["direct_names_count"], 2)
        self.assertEqual(summary["direct_covered_count"], 2)
        self.assertEqual(summary["direct_missing"], [])
        # Recursive closure includes the interpreter basename and libbase.so.1.
        self.assertEqual(summary["recursive_names_count"], 4)
        self.assertEqual(summary["recursive_covered_count"], 3)
        self.assertEqual(summary["recursive_missing"], ["ld-demo.so.1"])
        self.assertEqual(summary["candidate_names_count"], 4)
        self.assertEqual(summary["candidate_entries_count"], 4)
        self.assertEqual(summary["empty_candidate_names"], ["ld-demo.so.1"])
        self.assertEqual(
            summary["duplicate_candidate_names"],
            [{"name": "libdup.so.1", "count": 2}],
        )
        self.assertEqual(summary["observed_version_tag_objects"], 1)
        self.assertEqual(summary["observed_version_tags_count"], 2)

    def test_hash_mismatch_and_missing_file_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / "snapshot"
            shutil.copytree(FIXTURE, copy)
            (copy / "package-map.json").write_text(
                (copy / "package-map.json").read_text(encoding="utf-8") + "\n",
                encoding="utf-8",
            )
            with self.assertRaisesRegex(RuntimeInputError, "SHA-256 mismatch"):
                validate_snapshot(copy)
            shutil.copy(FIXTURE / "package-map.json", copy / "package-map.json")
            (copy / "runtime-compatibility.md").unlink()
            with self.assertRaisesRegex(RuntimeInputError, "missing snapshot file"):
                validate_snapshot(copy)

    def test_sha_manifest_rejects_unsafe_or_incomplete_entries(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / "snapshot"
            shutil.copytree(FIXTURE, copy)
            original = (copy / "SHA256SUMS").read_text(encoding="utf-8")
            bad_manifest = "\n".join(original.splitlines()[:2]) + "\n"
            (copy / "SHA256SUMS").write_text(bad_manifest, encoding="utf-8")
            with self.assertRaisesRegex(RuntimeInputError, "must list exactly"):
                validate_snapshot(copy)
            lines = original.splitlines()
            lines[0] = lines[0].replace("package-map.json", "../package-map.json")
            (copy / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
            with self.assertRaisesRegex(RuntimeInputError, "unsafe name"):
                validate_snapshot(copy)

    def test_package_map_rejects_bad_types_ids_versions_and_paths(self) -> None:
        package = json.loads((FIXTURE / "package-map.json").read_text(encoding="utf-8"))
        bad_cases = [
            ("duplicate id", lambda d: d["packages"].append(dict(d["packages"][0]))),
            ("bad id", lambda d: d["packages"][0].update(id="0000aaaa")),
            ("bad version", lambda d: d["packages"][0].update(version="1.2")),
            ("version bool", lambda d: d["packages"][0].update(version=True)),
            ("absolute path", lambda d: d["packages"][0]["files"].append("/tmp/x")),
            ("parent path", lambda d: d["packages"][0]["files"].append("aaaa/../x")),
            ("backslash path", lambda d: d["packages"][0]["files"].append("aaaa\\x")),
            ("wrong prefix", lambda d: d["packages"][0]["files"].append("bbbb/x")),
            ("duplicate file", lambda d: d["packages"][0]["files"].append("aaaa/bin/demo")),
            ("unknown key", lambda d: d["packages"][0].update(extra=1)),
            ("non-list files", lambda d: d["packages"][0].update(files="aaaa/bin/demo")),
        ]
        for label, mutate in bad_cases:
            with self.subTest(label=label):
                data = json.loads(json.dumps(package))
                mutate(data)
                with self.assertRaises(RuntimeInputError):
                    parse_package_map(data)

    def test_elf_inventory_rejects_bad_types_names_versions_and_paths(self) -> None:
        inventory = json.loads(
            (FIXTURE / "elf-dependencies.json").read_text(encoding="utf-8")
        )
        package = parse_package_map(
            json.loads((FIXTURE / "package-map.json").read_text(encoding="utf-8"))
        )
        files = set(package["files"])
        bad_cases = [
            ("bad version", lambda d: d.update(version="1.2")),
            ("invalid interpreter relative", lambda d: d.update(interpreter="lib/ld.so")),
            ("interpreter traversal", lambda d: d.update(interpreter="/lib/../ld.so")),
            ("duplicate direct", lambda d: d.update(needed=["libdemo.so", "libdemo.so"])),
            ("slashed needed", lambda d: d.update(needed=["/lib/libdemo.so"])),
            ("bad version tag", lambda d: d["observed_version_tags"]["aaaa/bin/demo"].append("GLIBC_PRIVATE")),
            ("duplicate version tag", lambda d: d["observed_version_tags"]["aaaa/bin/demo"].append("GLIBC_2.4")),
            ("bad observed path", lambda d: d["observed_version_tags"].update({"aaaa/../x": ["DEMO_1.0"]})),
            ("missing packaged path", lambda d: d["candidates"]["libdemo.so"][0].update(path="aaaa/lib/missing.so")),
            ("duplicate candidate path", lambda d: d["candidates"]["libdup.so.1"][1].update(path="bbbb/lib/libdup.so.1a")),
            ("bad candidate needed type", lambda d: d["candidates"]["libdemo.so"][0].update(needed="libbase.so.1")),
            ("unknown top key", lambda d: d.update(extra=1)),
        ]
        for label, mutate in bad_cases:
            with self.subTest(label=label):
                data = json.loads(json.dumps(inventory))
                mutate(data)
                with self.assertRaises(RuntimeInputError):
                    parse_elf_dependencies(data, files)

    def test_duplicate_json_keys_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / "snapshot"
            shutil.copytree(FIXTURE, copy)
            text = (copy / "package-map.json").read_text(encoding="utf-8")
            duplicate = text.replace(
                '"platform": "Synthetic runtime fixture",',
                '"platform": "Synthetic runtime fixture", "platform": "duplicate",',
            )
            (copy / "package-map.json").write_text(duplicate, encoding="utf-8")
            with self.assertRaisesRegex(RuntimeInputError, "duplicate JSON key"):
                validate_snapshot(copy, verify_hashes=False)


if __name__ == "__main__":
    unittest.main()
