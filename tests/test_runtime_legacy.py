from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.runtime_legacy import assess_legacy_baseline

ROOT = Path(__file__).resolve().parents[1]
TOOLCHAIN = ROOT / ".lab/root/usr/bin"

LIBC_C = """
int foo(void) { return 1; }
int bar(void) { return 2; }
"""
LIBGCC_C = """
int gcc34(void) { return 1; }
int gcc35(void) { return 2; }
"""
LIBC_MAP = """
GLIBC_2.4 { global: foo; local: *; };
GLIBC_2.7 { global: bar; } GLIBC_2.4;
"""
LIBGCC_MAP = """
GCC_3.4 { global: gcc34; local: *; };
GCC_3.5 { global: gcc35; } GCC_3.4;
"""


@unittest.skipUnless(
    (TOOLCHAIN / "clang").exists() or shutil.which("clang"),
    "Clang toolchain is unavailable",
)
class LegacyBaselineAssessmentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls._tmp.name)
        cls.snapshot = cls.base / "snapshot"
        cls.snapshot.mkdir()
        cls.sysroot = cls.base / "sysroot"
        (cls.sysroot / "lib/arm-linux-gnueabihf").mkdir(parents=True)
        cls.env = os.environ.copy()
        cls.env["PATH"] = str(TOOLCHAIN) + os.pathsep + cls.env.get("PATH", "")
        lib_dir = str(ROOT / ".lab/root/usr/lib64")
        existing = cls.env.get("LD_LIBRARY_PATH", "")
        cls.env["LD_LIBRARY_PATH"] = lib_dir + (os.pathsep + existing if existing else "")
        cls.clang = str(TOOLCHAIN / "clang") if (TOOLCHAIN / "clang").exists() else "clang"
        cls.ld_lld = str(TOOLCHAIN / "ld.lld") if (TOOLCHAIN / "ld.lld").exists() else "ld.lld"
        cls._write_snapshot()
        cls._build_local_sysroot()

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
    def _write_snapshot(cls) -> None:
        package = {
            "platform": "Synthetic legacy baseline fixture",
            "scope": "Tiny lab-only metadata fixture.",
            "packages": [
                {
                    "id": "0000AAAA",
                    "version": "1.2.3",
                    "note": "Legacy baseline metadata only",
                    "files": [
                        "aaaa/bin/demo",
                        "aaaa/lib/ld-2.15.so",
                        "aaaa/lib/libc-2.15.so",
                        "aaaa/lib/libstdc++.so.6.0.14",
                        "aaaa/lib/libgcc_s.so.1",
                    ],
                }
            ],
        }
        inventory = {
            "version": "1.2.3",
            "root": "aaaa/bin/demo",
            "interpreter": "/lib/ld-linux.so.3",
            "abi": "ELF32 little-endian ARMv7-A EABI5 VFPv3-D16 hard-float",
            "needed": ["libc.so.6", "libstdc++.so.6", "libgcc_s.so.1"],
            "observed_version_tags": {
                "aaaa/bin/demo": [
                    "GLIBC_2.4",
                    "GLIBC_2.7",
                    "GLIBCXX_3.4.14",
                    "CXXABI_1.3",
                    "GCC_3.5",
                ]
            },
            "candidates": {
                "ld-linux.so.3": [
                    {"path": "aaaa/lib/ld-2.15.so", "needed": []}
                ],
                "libc.so.6": [
                    {"path": "aaaa/lib/libc-2.15.so", "needed": []}
                ],
                "libstdc++.so.6": [
                    {"path": "aaaa/lib/libstdc++.so.6.0.14", "needed": []}
                ],
                "libgcc_s.so.1": [
                    {"path": "aaaa/lib/libgcc_s.so.1", "needed": []}
                ],
            },
        }
        (cls.snapshot / "package-map.json").write_text(
            json.dumps(package, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        (cls.snapshot / "elf-dependencies.json").write_text(
            json.dumps(inventory, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        (cls.snapshot / "runtime-compatibility.md").write_text(
            "# Synthetic legacy compatibility notes\n", encoding="utf-8"
        )
        lines = []
        for name in (
            "package-map.json",
            "elf-dependencies.json",
            "runtime-compatibility.md",
        ):
            digest = hashlib.sha256((cls.snapshot / name).read_bytes()).hexdigest()
            lines.append(f"{digest}  {name}")
        (cls.snapshot / "SHA256SUMS").write_text(
            "\n".join(lines) + "\n", encoding="utf-8"
        )

    @classmethod
    def _compile_object(cls, source_text: str, name: str) -> Path:
        source = cls.base / f"{name}.c"
        source.write_text(source_text, encoding="utf-8")
        obj = cls.base / f"{name}.o"
        cls._run(
            cls.clang,
            "--target=armv7-linux-gnueabihf",
            "-mcpu=cortex-a9",
            "-mfpu=vfpv3-d16",
            "-mfloat-abi=hard",
            "-fPIC",
            "-fno-asynchronous-unwind-tables",
            "-fno-unwind-tables",
            "-c",
            str(source),
            "-o",
            str(obj),
        )
        return obj

    @classmethod
    def _build_so(
        cls, obj: Path, soname: str, output: Path, version_map_text: str | None = None
    ) -> None:
        args = [cls.ld_lld, "-shared", "-soname", soname]
        if version_map_text is not None:
            map_path = cls.base / f"{soname}.map"
            map_path.write_text(version_map_text, encoding="utf-8")
            args.append(f"--version-script={map_path}")
        args.extend([str(obj), "-o", str(output)])
        cls._run(*args)

    @classmethod
    def _build_local_sysroot(cls) -> None:
        libc_obj = cls._compile_object(LIBC_C, "libc")
        libgcc_obj = cls._compile_object(LIBGCC_C, "libgcc")
        libc = cls.sysroot / "lib/arm-linux-gnueabihf/libc.so.6"
        libgcc = cls.sysroot / "lib/arm-linux-gnueabihf/libgcc_s.so.1"
        loader = cls.sysroot / "lib/arm-linux-gnueabihf/ld-linux-armhf.so.3"
        cls._build_so(libc_obj, "libc.so.6", libc, LIBC_MAP)
        cls._build_so(libgcc_obj, "libgcc_s.so.1", libgcc, LIBGCC_MAP)
        cls._build_so(libc_obj, "ld-linux-armhf.so.3", loader, LIBC_MAP)
        os.symlink("ld-linux-armhf.so.3", cls.sysroot / "lib/ld-linux.so.3")
        os.symlink(
            "arm-linux-gnueabihf/ld-linux-armhf.so.3",
            cls.sysroot / "lib/ld-linux-armhf.so.3",
        )
        # Optional positive libstdc++ fixture is written only when requested by
        # a test, keeping the baseline sysroot intentionally incomplete.

    @classmethod
    def _build_local_libstdcxx(cls, target: Path) -> None:
        obj = cls._compile_object(
            "int cxx(void) { return 1; }\n", "libstdcxx"
        )
        version_map = "GLIBCXX_3.4.14 { global: cxx; local: *; };\nCXXABI_1.3 { } GLIBCXX_3.4.14;\n"
        cls._build_so(obj, "libstdc++.so.6", target, version_map)

    def test_missing_libstdcxx_and_legacy_glibc_are_reported(self) -> None:
        report = assess_legacy_baseline(
            self.snapshot,
            self.sysroot,
            search_dirs=("/lib", "/lib/arm-linux-gnueabihf"),
        )
        self.assertEqual(report["schema"], "entrynav-legacy-baseline/v1")
        self.assertEqual(report["target"]["glibc_version"], "2.15")
        self.assertEqual(
            report["target"]["glibc_files"],
            ["ld-2.15.so", "libc-2.15.so"],
        )
        self.assertEqual(
            report["target"]["libstdcxx_filename"], "libstdc++.so.6.0.14"
        )
        self.assertIn("libstdc++.so.6", report["missing_providers"])
        self.assertIn("libstdc++.so.6.0.14", report["missing_providers"])
        self.assertNotIn("libc.so.6", report["missing_providers"])
        self.assertFalse(report["conclusion"]["glibc_2_15_baseline_available"])
        self.assertFalse(report["conclusion"]["libstdcxx_6_0_14_available"])
        self.assertFalse(report["conclusion"]["local_complete"])
        self.assertTrue(report["conclusion"]["no_host_libc_replacement_or_blind_alias"])

        local_libc = report["local"]["providers"]["libc.so.6"]
        self.assertTrue(local_libc["present"])
        self.assertEqual(local_libc["soname"], "libc.so.6")
        self.assertEqual(local_libc["abi_status"], "match")
        self.assertEqual(local_libc["provided_versions"], ["GLIBC_2.4", "GLIBC_2.7"])
        self.assertEqual(
            report["label_coverage"]["by_group"]["glibc"],
            {"observed": ["GLIBC_2.4", "GLIBC_2.7"], "present": ["GLIBC_2.4", "GLIBC_2.7"], "missing": []},
        )
        self.assertIn(
            "libc.so.6", report["label_coverage"]["satisfied_by_local"]["GLIBC_2.7"]
        )
        self.assertEqual(
            report["label_coverage"]["satisfied_by_local"]["GCC_3.5"], ["libgcc_s.so.1"]
        )
        self.assertEqual(
            report["label_coverage"]["missing_labels"],
            ["CXXABI_1.3", "GLIBCXX_3.4.14"],
        )
        self.assertIn(
            "GLIBCXX_3.4.14",
            report["label_coverage"]["by_group"]["libstdc++"]["missing"],
        )
        self.assertEqual(len(report["legacy_sysroot_plan"]), 5)
        self.assertIn("never replace host libc", report["legacy_sysroot_plan"][0])

        first = json.dumps(report, sort_keys=True)
        second = json.dumps(
            assess_legacy_baseline(
                self.snapshot,
                self.sysroot,
                search_dirs=("/lib", "/lib/arm-linux-gnueabihf"),
            ),
            sort_keys=True,
        )
        self.assertEqual(first, second)

    def test_positive_synthetic_libstdcxx_satisfies_labels_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / "sysroot"
            shutil.copytree(self.sysroot, copy, symlinks=True)
            target = copy / "lib/arm-linux-gnueabihf/libstdc++.so.6.0.14"
            self._build_local_libstdcxx(target)
            os.symlink("arm-linux-gnueabihf/libstdc++.so.6.0.14", copy / "lib/libstdc++.so.6")
            report = assess_legacy_baseline(
                self.snapshot,
                copy,
                search_dirs=("/lib", "/lib/arm-linux-gnueabihf"),
            )
            self.assertNotIn("libstdc++.so.6", report["missing_providers"])
            self.assertNotIn("libstdc++.so.6.0.14", report["missing_providers"])
            self.assertTrue(report["conclusion"]["libstdcxx_6_0_14_available"])
            self.assertEqual(report["label_coverage"]["missing_labels"], [])
            local_cxx = report["local"]["providers"]["libstdc++.so.6"]
            self.assertTrue(local_cxx["present"])
            self.assertFalse(local_cxx["ambiguous"])
            self.assertEqual(
                local_cxx["provided_versions"], ["CXXABI_1.3", "GLIBCXX_3.4.14"]
            )

            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "tools.runtime_legacy",
                    "--snapshot",
                    str(self.snapshot),
                    "--sysroot",
                    str(copy),
                    "--search-dir",
                    "/lib",
                    "--search-dir",
                    "/lib/arm-linux-gnueabihf",
                ],
                cwd=ROOT,
                env=self.env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            parsed = json.loads(result.stdout)
            self.assertTrue(parsed["conclusion"]["libstdcxx_6_0_14_available"])

        error = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.runtime_legacy",
                "--snapshot",
                str(self.base / "absent"),
                "--sysroot",
                str(self.sysroot),
            ],
            cwd=ROOT,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(error.returncode, 0)
        self.assertIn("error:", error.stderr)


if __name__ == "__main__":
    unittest.main()
