from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.runtime_elf import (
    RuntimeElfError,
    compare_loader_paths,
    inspect_elf,
)

ROOT = Path(__file__).resolve().parents[1]
TOOLCHAIN = ROOT / ".lab/root/usr/bin"

MAIN_C = r"""
extern int provide(void);
void _start(void) {
    register long r0 __asm__("r0") = provide();
    register long r7 __asm__("r7") = 1;
    __asm__ volatile("svc #0" : : "r"(r0), "r"(r7) : "memory");
    __builtin_unreachable();
}
"""
PROVIDED_C = "int provide(void) { return 7; }\n"
OTHER_C = "int other(void) { return 9; }\n"
VERSION_MAP = "DEMO_1.0 { global: provide; local: *; };\n"


@unittest.skipUnless(
    (TOOLCHAIN / "clang").exists() or shutil.which("clang"),
    "Clang toolchain is unavailable",
)
class SyntheticElfInspectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls._tmp.name)
        cls.env = os.environ.copy()
        cls.env["PATH"] = str(TOOLCHAIN) + os.pathsep + cls.env.get("PATH", "")
        lib_dir = str(ROOT / ".lab/root/usr/lib64")
        existing_lib = cls.env.get("LD_LIBRARY_PATH", "")
        cls.env["LD_LIBRARY_PATH"] = lib_dir + (os.pathsep + existing_lib if existing_lib else "")
        tool_name = "clang"
        cls.clang = str(TOOLCHAIN / tool_name) if (TOOLCHAIN / tool_name).exists() else tool_name
        cls.ld_lld = str(TOOLCHAIN / "ld.lld") if (TOOLCHAIN / "ld.lld").exists() else "ld.lld"
        cls.main = cls.base / "demo"
        cls.library = cls.base / "libprovided.so.1"
        cls._build_synthetic_elfs()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    @classmethod
    def _run(cls, *args: str) -> None:
        result = subprocess.run(
            list(args),
            cwd=cls.base,
            env=cls.env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode != 0:
            raise AssertionError(f"command failed: {args}\n{result.stderr}")

    @classmethod
    def _compile_arm(cls, source: Path, output: Path, *, flags: list[str] | None = None) -> None:
        cls._run(
            cls.clang,
            "--target=armv7-linux-gnueabihf",
            "-mcpu=cortex-a9",
            "-mfpu=vfpv3-d16",
            "-mfloat-abi=hard",
            "-fno-asynchronous-unwind-tables",
            "-fno-unwind-tables",
            *(flags or []),
            "-c",
            str(source),
            "-o",
            str(output),
        )

    @classmethod
    def _build_synthetic_elfs(cls) -> None:
        provided_c = cls.base / "provided.c"
        main_c = cls.base / "main.c"
        other_c = cls.base / "other.c"
        version_map = cls.base / "provided.map"
        provided_c.write_text(PROVIDED_C, encoding="utf-8")
        main_c.write_text(MAIN_C, encoding="utf-8")
        other_c.write_text(OTHER_C, encoding="utf-8")
        version_map.write_text(VERSION_MAP, encoding="utf-8")
        provided_o = cls.base / "provided.o"
        other_o = cls.base / "other.o"
        main_o = cls.base / "main.o"
        cls._compile_arm(provided_c, provided_o, flags=["-fPIC"])
        cls._compile_arm(other_c, other_o, flags=["-fPIC"])
        cls._compile_arm(main_c, main_o, flags=["-fPIE"])
        cls._run(
            cls.ld_lld,
            "-shared",
            "-soname",
            "libprovided.so.1",
            f"--version-script={version_map}",
            str(provided_o),
            "-o",
            str(cls.library),
        )
        cls._run(
            cls.ld_lld,
            "-shared",
            "-soname",
            "libother.so.1",
            str(other_o),
            "-o",
            str(cls.base / "libother.so.1"),
        )
        cls._run(
            cls.ld_lld,
            "-pie",
            "--dynamic-linker=/lib/ld-demo.so.1",
            "-o",
            str(cls.main),
            str(main_o),
            f"-L{cls.base}",
            "-l:libprovided.so.1",
        )

    def test_inspect_executable_metadata_versions_and_arm_attributes(self) -> None:
        info = inspect_elf(self.main)
        self.assertEqual(info.class_bits, 32)
        self.assertTrue(info.little_endian)
        self.assertEqual(info.machine, "EM_ARM")
        self.assertEqual(info.eabi_version, 5)
        self.assertEqual(info.float_abi, "hard")
        self.assertEqual(info.interp, "/lib/ld-demo.so.1")
        self.assertIsNone(info.soname)
        self.assertEqual(info.needed, ("libprovided.so.1",))
        self.assertEqual(info.required_versions, {"libprovided.so.1": ("DEMO_1.0",)})
        self.assertEqual(info.provided_versions, ())
        self.assertTrue(info.arm_attributes_present)
        self.assertEqual(info.vfp_args, "vfp")
        self.assertEqual(info.fp_arch, "vfpv3-d16")
        self.assertEqual(info.cpu_name, "cortex-a9")
        self.assertIsNone(info.arm_attributes_error)
        self.assertRegex(info.sha256, r"^[0-9a-f]{64}$")
        self.assertGreater(info.size, 0)
        payload = info.to_dict()
        self.assertEqual(payload["required_versions"], {"libprovided.so.1": ["DEMO_1.0"]})

    def test_inspect_shared_library_soname_and_definition(self) -> None:
        info = inspect_elf(self.library)
        self.assertEqual(info.soname, "libprovided.so.1")
        self.assertIsNone(info.interp)
        self.assertEqual(info.needed, ())
        self.assertEqual(info.provided_versions, ("DEMO_1.0",))
        self.assertEqual(info.required_versions, {})
        self.assertEqual(info.vfp_args, "vfp")
        self.assertIsNone(info.arm_attributes_error)

    def test_loader_alias_comparison_reports_identity_and_soname(self) -> None:
        sysroot = self.base / "sysroot"
        (sysroot / "lib/arm").mkdir(parents=True)
        target = sysroot / "lib/arm/ld-demo.so.1"
        shutil.copy2(self.library, target)
        os.symlink("arm/ld-demo.so.1", sysroot / "lib/ld-linux-armhf.so.3")
        os.symlink("ld-linux-armhf.so.3", sysroot / "lib/ld-linux.so.3")
        result = compare_loader_paths(sysroot)
        self.assertEqual(result["missing"], [])
        self.assertEqual(result["inspection_errors"], [])
        self.assertTrue(result["same_target"])
        self.assertTrue(result["same_identity"])
        self.assertEqual(result["actual_soname"], "libprovided.so.1")
        self.assertFalse(result["ambiguous_soname"])
        self.assertEqual(
            [row["resolved_guest_path"] for row in result["paths"]],
            ["/lib/arm/ld-demo.so.1", "/lib/arm/ld-demo.so.1"],
        )
        self.assertEqual(
            result["paths"][0]["symlink_chain"],
            ["/lib/ld-linux.so.3", "/lib/ld-linux-armhf.so.3"],
        )

    def test_loader_comparison_reports_mismatch_and_missing_path(self) -> None:
        sysroot = self.base / "sysroot-mismatch"
        (sysroot / "lib").mkdir(parents=True)
        shutil.copy2(self.library, sysroot / "lib/ld-a.so")
        shutil.copy2(self.base / "libother.so.1", sysroot / "lib/ld-b.so")
        result = compare_loader_paths(
            sysroot, ("/lib/ld-a.so", "/lib/ld-b.so", "/lib/ld-missing.so")
        )
        self.assertEqual(result["missing"], ["/lib/ld-missing.so"])
        self.assertEqual(result["inspection_errors"], [])
        self.assertFalse(result["same_target"])
        self.assertFalse(result["same_identity"])
        self.assertTrue(result["ambiguous_soname"])
        self.assertEqual(
            result["sonames"], ["libother.so.1", "libprovided.so.1"]
        )
        self.assertIsNone(result["actual_soname"])
        self.assertFalse(result["paths"][2]["exists"])

    def test_invalid_and_oversized_elf_inputs(self) -> None:
        bad = self.base / "not-elf.bin"
        bad.write_bytes(b"not an ELF file")
        with self.assertRaises(RuntimeElfError):
            inspect_elf(bad)
        with self.assertRaises(RuntimeElfError):
            inspect_elf(self.base)
        with self.assertRaises(RuntimeElfError):
            inspect_elf(self.base / "missing")
        with self.assertRaises(RuntimeElfError):
            inspect_elf(self.main, max_bytes=4)

    def test_inspector_has_no_ldd_or_input_execution(self) -> None:
        source = (ROOT / "tools/runtime_elf.py").read_text(encoding="utf-8")
        self.assertNotIn("subprocess", source)
        self.assertNotIn("os.system", source)
        self.assertNotIn("Popen", source)
        self.assertNotIn("ldd", source)


if __name__ == "__main__":
    unittest.main()
