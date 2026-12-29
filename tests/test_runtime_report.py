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

from tools.runtime_report import build_report, render_json, render_markdown

ROOT = Path(__file__).resolve().parents[1]
TOOLCHAIN = ROOT / ".lab/root/usr/bin"
FIXTURE = ROOT / "tests/fixtures/runtime/snapshot"
LIB_C = "int provide(void) { return 7; }\n"


@unittest.skipUnless(
    (TOOLCHAIN / "clang").exists() or shutil.which("clang"),
    "Clang toolchain is unavailable",
)
class RuntimeReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls._tmp.name)
        cls.snapshot = cls.base / "snapshot"
        shutil.copytree(FIXTURE, cls.snapshot)
        cls.sysroot = cls.base / "sysroot"
        (cls.sysroot / "lib").mkdir(parents=True)
        (cls.sysroot / "usr/lib").mkdir(parents=True)
        cls.env = os.environ.copy()
        cls.env["PATH"] = str(TOOLCHAIN) + os.pathsep + cls.env.get("PATH", "")
        lib_dir = str(ROOT / ".lab/root/usr/lib64")
        existing = cls.env.get("LD_LIBRARY_PATH", "")
        cls.env["LD_LIBRARY_PATH"] = lib_dir + (os.pathsep + existing if existing else "")
        cls.clang = str(TOOLCHAIN / "clang") if (TOOLCHAIN / "clang").exists() else "clang"
        cls.ld_lld = str(TOOLCHAIN / "ld.lld") if (TOOLCHAIN / "ld.lld").exists() else "ld.lld"
        cls._build_fixture()
        cls._prepare_snapshot()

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
    def _build_fixture(cls) -> None:
        source = cls.base / "lib.c"
        source.write_text(LIB_C, encoding="utf-8")
        obj = cls.base / "lib.o"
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
        for soname, output in (
            ("libdemo.so", cls.sysroot / "lib/libdemo.so"),
            ("libbase.so.1", cls.sysroot / "usr/lib/libbase.so.1"),
            ("libamb.so.1", cls.sysroot / "lib/libamb.so.1"),
            ("libamb.so.1", cls.sysroot / "usr/lib/libamb.so.1"),
        ):
            cls._run(
                cls.ld_lld,
                "-shared",
                "-soname",
                soname,
                str(obj),
                "-o",
                str(output),
            )

    @classmethod
    def _prepare_snapshot(cls) -> None:
        package_path = cls.snapshot / "package-map.json"
        package = json.loads(package_path.read_text(encoding="utf-8"))
        package["packages"][0]["files"].extend(
            ["aaaa/lib/libonly.so", "aaaa/lib/libamb.so.1"]
        )
        package_path.write_text(
            json.dumps(package, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        inventory_path = cls.snapshot / "elf-dependencies.json"
        inventory = json.loads(inventory_path.read_text(encoding="utf-8"))
        inventory["needed"].extend(["libonly.so", "libamb.so.1"])
        inventory["candidates"]["libonly.so"] = [
            {"path": "aaaa/lib/libonly.so", "needed": []}
        ]
        inventory["candidates"]["libamb.so.1"] = [
            {"path": "aaaa/lib/libamb.so.1", "needed": []}
        ]
        inventory_path.write_text(
            json.dumps(inventory, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
        lines = []
        for name in (
            "package-map.json",
            "elf-dependencies.json",
            "runtime-compatibility.md",
        ):
            digest = hashlib.sha256((cls.snapshot / name).read_bytes()).hexdigest()
            lines.append(f"{digest}  {name}")
        (cls.snapshot / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def test_report_statuses_provenance_and_determinism(self) -> None:
        report = build_report(
            self.snapshot,
            self.sysroot,
            search_dirs=("/lib", "/usr/lib"),
            label="synthetic-report",
        )
        by_name = {row["name"]: row for row in report["results"]}
        self.assertEqual(by_name["libdemo.so"]["status"], "verified")
        self.assertEqual(by_name["libbase.so.1"]["status"], "verified")
        self.assertEqual(by_name["libdup.so.1"]["status"], "ambiguous")
        self.assertEqual(by_name["libamb.so.1"]["status"], "ambiguous")
        self.assertEqual(by_name["libonly.so"]["status"], "candidate-only")
        self.assertEqual(by_name["ld-demo.so.1"]["status"], "missing")

        demo = by_name["libdemo.so"]
        self.assertEqual(demo["inventory_candidates"], 1)
        self.assertEqual(demo["sysroot_provider_count"], 1)
        self.assertEqual(demo["provider_guest_paths"], ["/lib/libdemo.so"])
        self.assertEqual(demo["resolved_guest_paths"], ["/lib/libdemo.so"])
        self.assertEqual(demo["soname"], "libdemo.so")
        self.assertEqual(demo["abi_status"], "match")
        self.assertEqual(demo["reasons"], [])

        self.assertEqual(by_name["libdup.so.1"]["inventory_candidates"], 2)
        self.assertIn("multiple inventory candidates", by_name["libdup.so.1"]["reasons"])
        self.assertEqual(by_name["libamb.so.1"]["sysroot_unique_targets"], 2)
        self.assertIn(
            "multiple distinct sysroot providers", by_name["libamb.so.1"]["reasons"]
        )
        self.assertEqual(by_name["libonly.so"]["inventory_candidates"], 1)
        self.assertEqual(by_name["libonly.so"]["sysroot_provider_count"], 0)
        self.assertIn(
            "inventory candidate has no sysroot provider",
            by_name["libonly.so"]["reasons"],
        )
        self.assertEqual(by_name["ld-demo.so.1"]["inventory_candidates"], 0)
        self.assertIn(
            "no inventory candidate and no sysroot provider",
            by_name["ld-demo.so.1"]["reasons"],
        )

        self.assertEqual(
            report["summary"],
            {
                "verified": 2,
                "candidate-only": 1,
                "ambiguous": 2,
                "missing": 1,
                "total": 6,
            },
        )
        provenance = report["provenance"]
        self.assertEqual(provenance["package_count"], 2)
        self.assertTrue(provenance["hashes_verified"])
        self.assertEqual(len(provenance["snapshot_files"]), 3)
        self.assertFalse(provenance["observed_version_tags_are_requirements"])
        self.assertEqual(provenance["search_dirs"], ["/lib", "/usr/lib"])
        self.assertIn("not verified", report["verification_scope"])

        first_json = render_json(report)
        second_json = render_json(
            build_report(
                self.snapshot,
                self.sysroot,
                search_dirs=("/lib", "/usr/lib"),
                label="synthetic-report",
            )
        )
        self.assertEqual(first_json, second_json)
        first_md = render_markdown(report)
        second_md = render_markdown(
            build_report(
                self.snapshot,
                self.sysroot,
                search_dirs=("/lib", "/usr/lib"),
                label="synthetic-report",
            )
        )
        self.assertEqual(first_md, second_md)
        self.assertNotIn(str(self.base), first_json)
        self.assertNotIn(str(self.base), first_md)
        self.assertNotIn("aaaa/lib", first_json)
        self.assertNotIn("aaaa/lib", first_md)
        self.assertIn("## Provenance manifest", first_md)
        self.assertIn("## Summary", first_md)
        self.assertIn("| libdemo.so | verified |", first_md)
        self.assertIn("not an EntryNav 2.15", first_md)
        parsed = json.loads(first_json)
        self.assertEqual(parsed["schema"], "entrynav-runtime-report/v1")

    def test_cli_json_markdown_and_errors(self) -> None:
        base_args = [
            sys.executable,
            "-m",
            "tools.runtime_report",
            "--snapshot",
            str(self.snapshot),
            "--sysroot",
            str(self.sysroot),
            "--search-dir",
            "/lib",
            "--search-dir",
            "/usr/lib",
        ]
        result = subprocess.run(
            [*base_args, "--format", "json"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        parsed = json.loads(result.stdout)
        self.assertEqual(parsed["summary"]["verified"], 2)
        self.assertEqual(parsed["summary"]["total"], 6)
        json_out = self.base / "report.json"
        md_out = self.base / "report.md"
        both = subprocess.run(
            [
                *base_args,
                "--format",
                "both",
                "--json-out",
                str(json_out),
                "--markdown-out",
                str(md_out),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(both.returncode, 0, both.stderr)
        self.assertEqual(both.stdout, "")
        self.assertEqual(json_out.read_text(encoding="utf-8"), result.stdout)
        self.assertIn("# EntryNavLab runtime compatibility report", md_out.read_text(encoding="utf-8"))
        missing = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.runtime_report",
                "--snapshot",
                str(self.base / "missing-snapshot"),
                "--sysroot",
                str(self.sysroot),
                "--format",
                "json",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn("error:", missing.stderr)


if __name__ == "__main__":
    unittest.main()
