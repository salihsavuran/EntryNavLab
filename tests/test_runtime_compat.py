from __future__ import annotations

import dataclasses
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.runtime_compat import (
    AbiRequirement,
    TARGET_ABI,
    combine_status,
    compare_abi,
    compare_elf_pair,
    compare_versioned_symbols,
)
from tools.runtime_elf import inspect_elf

ROOT = Path(__file__).resolve().parents[1]
TOOLCHAIN = ROOT / ".lab/root/usr/bin"

PROVIDED_C = "int provide(void) { return 7; }\n"
MAIN_C = r"""
extern int provide(void);
void _start(void) {
    register long r0 __asm__("r0") = provide();
    register long r7 __asm__("r7") = 1;
    __asm__ volatile("svc #0" : : "r"(r0), "r"(r7) : "memory");
    __builtin_unreachable();
}
"""
MAP_ONE = "DEMO_1.0 { global: provide; local: *; };\n"
MAP_TWO = "DEMO_2.0 { global: provide; local: *; };\n"


@unittest.skipUnless(
    (TOOLCHAIN / "clang").exists() or shutil.which("clang"),
    "Clang toolchain is unavailable",
)
class RuntimeCompatibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls._tmp.name)
        cls.env = os.environ.copy()
        cls.env["PATH"] = str(TOOLCHAIN) + os.pathsep + cls.env.get("PATH", "")
        lib_dir = str(ROOT / ".lab/root/usr/lib64")
        existing = cls.env.get("LD_LIBRARY_PATH", "")
        cls.env["LD_LIBRARY_PATH"] = lib_dir + (os.pathsep + existing if existing else "")
        cls.clang = str(TOOLCHAIN / "clang") if (TOOLCHAIN / "clang").exists() else "clang"
        cls.ld_lld = str(TOOLCHAIN / "ld.lld") if (TOOLCHAIN / "ld.lld").exists() else "ld.lld"
        cls.executable = cls.base / "demo"
        cls.provider = cls.base / "libprovided.so.1"
        cls.alt_provider = cls.base / "libprovided-v2.so.1"
        cls.soft_lib = cls.base / "libsoft.so.1"
        cls._build()

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    @classmethod
    def _run(cls, *args: str) -> None:
        result = subprocess.run(
            list(args), cwd=cls.base, env=cls.env, capture_output=True, text=True, timeout=30
        )
        if result.returncode != 0:
            raise AssertionError(f"command failed: {args}\n{result.stderr}")

    @classmethod
    def _compile(cls, source: Path, output: Path, target: str, flags: list[str]) -> None:
        cls._run(
            cls.clang,
            f"--target={target}",
            "-mcpu=cortex-a9",
            "-mfpu=vfpv3-d16",
            "-fno-asynchronous-unwind-tables",
            "-fno-unwind-tables",
            *flags,
            "-c",
            str(source),
            "-o",
            str(output),
        )

    @classmethod
    def _build(cls) -> None:
        provided_c = cls.base / "provided.c"
        main_c = cls.base / "main.c"
        provided_c.write_text(PROVIDED_C, encoding="utf-8")
        main_c.write_text(MAIN_C, encoding="utf-8")
        (cls.base / "one.map").write_text(MAP_ONE, encoding="utf-8")
        (cls.base / "two.map").write_text(MAP_TWO, encoding="utf-8")
        provided_o = cls.base / "provided.o"
        main_o = cls.base / "main.o"
        cls._compile(
            provided_c,
            provided_o,
            "armv7-linux-gnueabihf",
            ["-mfloat-abi=hard", "-fPIC"],
        )
        cls._compile(
            main_c,
            main_o,
            "armv7-linux-gnueabihf",
            ["-mfloat-abi=hard", "-fPIE"],
        )
        for output, version_map in (
            (cls.provider, cls.base / "one.map"),
            (cls.alt_provider, cls.base / "two.map"),
        ):
            cls._run(
                cls.ld_lld,
                "-shared",
                "-soname",
                "libprovided.so.1",
                f"--version-script={version_map}",
                str(provided_o),
                "-o",
                str(output),
            )
        cls._run(
            cls.ld_lld,
            "-pie",
            "--dynamic-linker=/lib/ld-demo.so.1",
            "-o",
            str(cls.executable),
            str(main_o),
            f"-L{cls.base}",
            "-l:libprovided.so.1",
        )
        soft_o = cls.base / "soft.o"
        cls._compile(
            provided_c,
            soft_o,
            "armv7-linux-gnueabi",
            ["-mfloat-abi=soft", "-fPIC"],
        )
        cls._run(
            cls.ld_lld,
            "-shared",
            "-soname",
            "libsoft.so.1",
            str(soft_o),
            "-o",
            str(cls.soft_lib),
        )

    def test_hard_float_pair_matches_abi_and_versions(self) -> None:
        executable = inspect_elf(self.executable)
        provider = inspect_elf(self.provider)
        result = compare_elf_pair(executable, provider)
        self.assertEqual(result["provider_name"], "libprovided.so.1")
        self.assertEqual(result["subject_abi"]["status"], "match")
        self.assertEqual(result["provider_abi"]["status"], "match")
        self.assertEqual(result["versions"]["status"], "match")
        self.assertEqual(result["versions"]["required_versions"], {"libprovided.so.1": ["DEMO_1.0"]})
        self.assertEqual(result["versions"]["provided_definitions"], {"libprovided.so.1": ["DEMO_1.0"]})
        self.assertEqual(result["versions"]["missing_versions"], {})
        self.assertEqual(result["status"], "match")
        self.assertEqual(
            result["subject_abi"]["fields"]["vfp_args"],
            {"expected": "vfp", "observed": "vfp", "status": "match"},
        )

    def test_soft_float_and_missing_attributes_are_mismatch_or_unknown(self) -> None:
        hard = inspect_elf(self.provider)
        soft = inspect_elf(self.soft_lib)
        soft_result = compare_abi(soft)
        self.assertEqual(soft_result["fields"]["float_abi"]["status"], "mismatch")
        self.assertEqual(soft_result["fields"]["vfp_args"]["status"], "unknown")
        self.assertEqual(soft_result["fields"]["eabi_version"]["status"], "match")
        self.assertEqual(soft_result["status"], "mismatch")

        missing_vfp = dataclasses.replace(hard, vfp_args=None)
        missing_result = compare_abi(missing_vfp)
        self.assertEqual(missing_result["fields"]["vfp_args"]["status"], "unknown")
        self.assertEqual(missing_result["status"], "unknown")

        expected_none = compare_abi(hard, AbiRequirement(vfp_args=None))
        self.assertEqual(expected_none["fields"]["vfp_args"]["status"], "unknown")

    def test_mismatched_version_labels_are_reported_separately(self) -> None:
        executable = inspect_elf(self.executable)
        alternate = inspect_elf(self.alt_provider)
        result = compare_elf_pair(executable, alternate)
        self.assertEqual(result["versions"]["status"], "mismatch")
        self.assertEqual(
            result["versions"]["missing_versions"],
            {"libprovided.so.1": ["DEMO_1.0"]},
        )
        self.assertEqual(
            result["versions"]["provided_definitions"],
            {"libprovided.so.1": ["DEMO_2.0"]},
        )
        self.assertEqual(result["status"], "mismatch")

        observed_only = compare_versioned_symbols(
            observed_tags={"obj": ["GLIBCXX_3.4.14"]},
            required_versions={"libstdc++.so.6": ["GLIBCXX_3.4.14"]},
            provided_definitions={"libstdc++.so.6": []},
        )
        self.assertFalse(observed_only["observed_tags_are_requirements"])
        self.assertEqual(observed_only["observed_tags"], {"obj": ["GLIBCXX_3.4.14"]})
        self.assertEqual(
            observed_only["missing_versions"], {"libstdc++.so.6": ["GLIBCXX_3.4.14"]}
        )
        self.assertEqual(observed_only["status"], "mismatch")

    def test_missing_provider_and_missing_evidence_stay_distinct(self) -> None:
        missing_provider = compare_versioned_symbols(
            required_versions={"libxcb.so.1": ["GLIBC_2.4"]},
            provided_definitions={},
        )
        self.assertEqual(missing_provider["missing_providers"], ["libxcb.so.1"])
        self.assertEqual(missing_provider["status"], "mismatch")

        unknown = compare_versioned_symbols(
            required_versions={"libunknown.so": ["X_1.0"]},
            provided_definitions={"libunknown.so": None},
        )
        self.assertEqual(unknown["unknown_providers"], ["libunknown.so"])
        self.assertEqual(unknown["missing_versions"], {})
        self.assertEqual(unknown["status"], "unknown")

        no_requirements = compare_versioned_symbols(
            required_versions={}, provided_definitions={"libx.so": ["X_1.0"]}
        )
        self.assertEqual(no_requirements["status"], "unknown")
        self.assertEqual(combine_status(["match", "match"]), "match")
        self.assertEqual(combine_status(["match", "unknown"]), "unknown")
        self.assertEqual(combine_status(["unknown", "mismatch"]), "mismatch")
        self.assertEqual(combine_status([]), "unknown")
        self.assertEqual(TARGET_ABI.class_bits, 32)


if __name__ == "__main__":
    unittest.main()
