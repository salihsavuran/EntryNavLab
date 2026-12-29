from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tools.linkage_probes import (
    ROOT,
    SOURCE_DIR,
    build_probe_matrix,
    capture_tool_versions,
    verify_matrix_with_readelf,
)
from tools.runtime_elf import inspect_elf


class LinkageProbeTests(unittest.TestCase):
    def test_sources_are_original_and_no_built_objects_are_shipped(self) -> None:
        sources = sorted(path.name for path in SOURCE_DIR.iterdir() if path.is_file())
        self.assertEqual(
            sources,
            [
                "label_only.map",
                "link_consumer.c",
                "link_library.c",
                "link_symbol_cases.c",
                "link_timeout_probe.c",
                "link_weak_library.c",
                "symbol_cases.map",
                "target_v1.map",
                "target_v2.map",
            ],
        )
        for path in SOURCE_DIR.iterdir():
            if path.is_file():
                self.assertNotIn(path.suffix, {".o", ".so", ".elf", ".a", ".bin"})
                self.assertNotEqual(path.read_bytes()[:4], b"\x7fELF")

    def test_build_matching_wrong_version_wrong_symbol_and_verify_readelf(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            matrix = build_probe_matrix(folder)
            self.assertTrue(matrix.consumer.is_file())
            self.assertEqual(set(matrix.libraries), {"matching", "wrong_version", "wrong_symbol"})
            outputs = verify_matrix_with_readelf(matrix)
            self.assertIn("target_symbol@LIB_1.0", outputs["consumer"])
            self.assertIn("File: libtarget.so.1", outputs["consumer"])
            self.assertIn("BIND_NOW", outputs["consumer"])
            self.assertIn("NOW", outputs["consumer"])
            self.assertIn("NEEDED)                     Shared library: [libtarget.so.1]", outputs["consumer"])

            self.assertIn("target_symbol@@LIB_1.0", outputs["matching"])
            self.assertIn("other_symbol@@LIB_1.0", outputs["matching"])
            self.assertIn("Name: LIB_1.0", outputs["matching"])
            self.assertIn("Name: libtarget.so.1", outputs["matching"])

            self.assertIn("target_symbol@@LIB_2.0", outputs["wrong_version"])
            self.assertIn("Name: LIB_2.0", outputs["wrong_version"])
            self.assertNotIn("LIB_1.0", outputs["wrong_version"])

            self.assertIn("other_symbol@@LIB_1.0", outputs["wrong_symbol"])
            self.assertIn("Name: LIB_1.0", outputs["wrong_symbol"])
            self.assertNotIn("target_symbol", outputs["wrong_symbol"])

            consumer_info = inspect_elf(matrix.consumer)
            self.assertEqual(consumer_info.interp, "/lib/ld-linux.so.3")
            self.assertIn("libtarget.so.1", consumer_info.needed)
            self.assertEqual(consumer_info.class_bits, 32)
            self.assertEqual(consumer_info.float_abi, "hard")
            self.assertEqual(inspect_elf(matrix.libraries["matching"]).soname, "libtarget.so.1")

    def test_build_is_temporary_and_artifact_hashes_are_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            matrix_a = build_probe_matrix(first)
            matrix_b = build_probe_matrix(second)
            self.assertEqual(matrix_a.artifact_hashes(), matrix_b.artifact_hashes())
            # Outputs exist only under each caller-provided disposable tree.
            self.assertTrue(matrix_a.consumer.is_relative_to(Path(first)))
            self.assertFalse(matrix_a.consumer.is_relative_to(ROOT))
            self.assertFalse(matrix_b.consumer.is_relative_to(ROOT))

    def test_tool_versions_are_captured(self) -> None:
        versions = capture_tool_versions()
        self.assertEqual(
            set(versions), {"clang", "ld.lld", "qemu-arm-static", "readelf"}
        )
        self.assertIn("clang", versions["clang"])
        self.assertIn("LLD", versions["ld.lld"])
        self.assertIn("qemu-arm", versions["qemu-arm-static"])
        self.assertIn("readelf", versions["readelf"])


if __name__ == "__main__":
    unittest.main()
