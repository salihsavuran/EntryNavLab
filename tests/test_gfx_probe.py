from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from tools.gfx_build import (
    GfxBuildError,
    SOURCE_DIR,
    build_cpu_probe,
    readelf_attributes,
)
from tools.gfx_frame import MAX_HEIGHT, MAX_WIDTH
from tools.gfx_reference import CPU_PATTERN_LAYOUT, cpu_pattern_rgba
from tools.runtime_elf import inspect_elf


class GfxCpuProbeTests(unittest.TestCase):
    def test_original_sources_only_and_no_built_objects_shipped(self) -> None:
        files = sorted(path.name for path in SOURCE_DIR.iterdir() if path.is_file())
        self.assertIn("cpu_probe.c", files)
        self.assertIn("gfx_common.h", files)
        for path in SOURCE_DIR.iterdir():
            if path.is_file():
                self.assertNotIn(path.suffix, {".o", ".so", ".elf", ".a", ".bin"})
                self.assertNotEqual(path.read_bytes()[:4], b"\x7fELF")
        source = (SOURCE_DIR / "gfx_common.h").read_text(encoding="utf-8")
        self.assertIn("GFX_WRITE_MAX_ATTEMPTS", source)
        self.assertIn("retries >= GFX_WRITE_MAX_ATTEMPTS", source)
        self.assertTrue(CPU_PATTERN_LAYOUT["formula"]["R"])
        probe_source = (SOURCE_DIR / "cpu_probe.c").read_text(encoding="utf-8")
        for forbidden in ("malloc", "fopen", "printf", "EGL", "X11", "glReadPixels"):
            self.assertNotIn(forbidden, probe_source)

    def test_build_small_static_probe_and_readelf_attributes(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            built = build_cpu_probe(folder, width=4, height=3)
            self.assertTrue(built.path.is_file())
            self.assertTrue(built.object_path.is_file())
            readelf = readelf_attributes(built.path)
            for token in (
                "Class:",
                "ELF32",
                "little endian",
                "Machine:",
                "ARM",
                "Type:",
                "EXEC",
                "Version5 EABI",
                "hard-float ABI",
                "Tag_ABI_VFP_args: VFP registers",
                "Tag_FP_arch: VFPv3-D16",
                "There is no dynamic section in this file.",
            ):
                self.assertIn(token, readelf)
            self.assertNotIn("INTERP", readelf)
            self.assertNotIn("NEEDED", readelf)
            # BuiltProbe stores explicit readelf facts only; verify flags.
            self.assertFalse(built.readelf["has_interp"])
            self.assertFalse(built.readelf["has_dynamic_section"])
            info = inspect_elf(built.path)
            self.assertEqual(info.class_bits, 32)
            self.assertTrue(info.little_endian)
            self.assertEqual(info.machine, "EM_ARM")
            self.assertEqual(info.eabi_version, 5)
            self.assertEqual(info.float_abi, "hard")
            self.assertEqual(info.vfp_args, "vfp")
            self.assertIsNone(info.interp)
            self.assertIsNone(info.soname)
            self.assertEqual(info.needed, ())
            self.assertEqual(built.artifact_sha256, hashlib.sha256(built.path.read_bytes()).hexdigest())

    def test_800x480_target_build_and_dimension_validation(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            built = build_cpu_probe(folder, width=MAX_WIDTH, height=MAX_HEIGHT)
            self.assertEqual(built.width, MAX_WIDTH)
            self.assertEqual(built.height, MAX_HEIGHT)
            # Row-buffer probe remains tiny; no pixel array is statically linked.
            self.assertLess(built.path.stat().st_size, 64 * 1024)
        with tempfile.TemporaryDirectory() as folder:
            for width, height in ((0, 1), (1, 0), (MAX_WIDTH + 1, 1), (1, MAX_HEIGHT + 1), (True, 1), (1.5, 1)):
                with self.subTest(width=width, height=height):
                    with self.assertRaises(GfxBuildError):
                        build_cpu_probe(folder, width=width, height=height)  # type: ignore[arg-type]

    def test_reference_pattern_is_asymmetric_and_has_expected_compact_size(self) -> None:
        pixels = cpu_pattern_rgba(4, 3)
        self.assertEqual(len(pixels), 4 * 3 * 4)
        # Swapped channels would differ and rows/columns are not uniform.
        self.assertNotEqual(pixels[0:1], pixels[1:2])
        self.assertNotEqual(pixels[0:4], pixels[4:8])
        row1 = pixels[: 4 * 4]
        row2 = pixels[4 * 4 : 8 * 4]
        self.assertNotEqual(row1, row2)
        self.assertEqual(cpu_pattern_rgba(4, 3), pixels)
        with self.assertRaises(ValueError):
            cpu_pattern_rgba(0, 2)

    def test_build_is_deterministic_across_two_temp_trees(self) -> None:
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            a = build_cpu_probe(first, width=3, height=2)
            b = build_cpu_probe(second, width=3, height=2)
            self.assertEqual(a.artifact_sha256, b.artifact_sha256)
            self.assertEqual(a.elf, b.elf)
            self.assertTrue(a.path.is_relative_to(Path(first)))
            self.assertTrue(b.path.is_relative_to(Path(second)))


if __name__ == "__main__":
    unittest.main()
