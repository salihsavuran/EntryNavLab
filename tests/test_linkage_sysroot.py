from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.linkage_probes import build_probe_matrix
from tools.linkage_sysroot import (
    LinkageSysrootError,
    SysrootRequirement,
    audit_sysroot,
    load_requirements,
    parse_requirements,
    scan_sysroot_providers,
    sysroot_fingerprint,
)

ROOT = Path(__file__).resolve().parents[1]
SYSROOT = ROOT / ".lab/guest/sysroot"
REQUIREMENTS = ROOT / "tests/fixtures/linkage/sysroot_requirements.json"


class LinkageSysrootAuditTests(unittest.TestCase):
    def test_local_lab_sysroot_providers_and_version_definitions(self) -> None:
        before = sysroot_fingerprint(SYSROOT)
        requirements = load_requirements(REQUIREMENTS)
        report = audit_sysroot(SYSROOT, requirements)
        after = sysroot_fingerprint(SYSROOT)
        self.assertEqual(before, after)
        self.assertEqual(report["schema"], "entrynav-linkage-sysroot-audit/v1")
        self.assertIs(report["exact_glibc_release_required"], False)
        self.assertIn("No exact glibc release", report["release_assumption"])
        self.assertGreater(report["providers"]["c_count"], 0)
        self.assertEqual(report["providers"]["cxx_count"], 0)
        c_names = {item["soname"] for item in report["providers"]["c"]}
        self.assertIn("libc.so.6", c_names)
        self.assertIn("libgcc_s.so.1", c_names)
        self.assertTrue(report["definitions"]["GLIBC"]["present"])
        self.assertIn("GLIBC_2.4", report["definitions"]["GLIBC"]["labels"])
        self.assertIn(
            "libc.so.6", report["definitions"]["GLIBC"]["providers"]["GLIBC_2.4"]
        )
        self.assertFalse(report["definitions"]["GLIBCXX"]["present"])
        self.assertFalse(report["definitions"]["CXXABI"]["present"])
        self.assertEqual(report["summary"]["total"], 6)
        self.assertEqual(report["summary"]["satisfied"], 2)
        self.assertEqual(report["summary"]["missing_library"], 1)
        self.assertEqual(report["summary"]["missing_symbol"], 1)
        self.assertEqual(report["summary"]["missing_version"], 1)
        self.assertEqual(report["summary"]["unknown"], 1)
        by_id = {row["id"]: row for row in report["requirements"]}
        self.assertEqual(by_id["c-libc-version-symbol"]["status"], "satisfied")
        self.assertIn(
            "libc.so.6", by_id["c-libc-version-symbol"]["provider"] or ""
        )
        self.assertEqual(by_id["missing-cxx-library"]["status"], "missing_library")
        self.assertEqual(by_id["missing-libc-symbol"]["status"], "missing_symbol")
        self.assertEqual(by_id["missing-libc-version"]["status"], "missing_version")
        self.assertIn("GLIBC_2.4", by_id["missing-libc-version"]["available_symbol_versions"])
        self.assertEqual(by_id["unknown-provider-requirement"]["status"], "unknown")
        # No absolute host path appears in the serialized audit report.
        rendered = json.dumps(report, sort_keys=True)
        self.assertNotIn(str(ROOT), rendered)
        self.assertNotIn(str(SYSROOT.parent), rendered)

    def test_synthetic_sysroot_status_distinctions_and_fingerprint(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "sysroot"
            libdir = root / "lib/arm-linux-gnueabihf"
            libdir.mkdir(parents=True)
            matrix = build_probe_matrix(Path(folder) / "build")
            shutil.copy2(
                matrix.libraries["matching"], libdir / "libtarget.so.1"
            )
            (root / "lib/libalias.so.1").symlink_to("arm-linux-gnueabihf/libtarget.so.1")
            (root / "etc.txt").write_text("synthetic non-ELF", encoding="utf-8")
            providers = scan_sysroot_providers(root)
            self.assertEqual(len(providers), 1)
            self.assertEqual(providers[0].guest_path, "/lib/arm-linux-gnueabihf/libtarget.so.1")
            self.assertEqual(providers[0].soname, "libtarget.so.1")
            requirements = [
                SysrootRequirement("ok-lib", "libtarget.so.1"),
                SysrootRequirement("ok-symbol-version", "libtarget.so.1", "target_symbol", "LIB_1.0"),
                SysrootRequirement("ok-symbol-default", "libtarget.so.1", "target_symbol", None),
                SysrootRequirement("missing-lib", "libabsent.so.1", "x", "X_1.0"),
                SysrootRequirement("missing-symbol", "libtarget.so.1", "absent_symbol", "LIB_1.0"),
                SysrootRequirement("missing-version", "libtarget.so.1", "target_symbol", "LIB_9.0"),
                SysrootRequirement("unknown-provider", None, "target_symbol", "LIB_1.0"),
            ]
            report = audit_sysroot(root, requirements)
            by_id = {row["id"]: row for row in report["requirements"]}
            self.assertEqual(by_id["ok-lib"]["status"], "satisfied")
            self.assertEqual(by_id["ok-symbol-version"]["status"], "satisfied")
            self.assertEqual(by_id["ok-symbol-default"]["status"], "satisfied")
            self.assertEqual(by_id["missing-lib"]["status"], "missing_library")
            self.assertEqual(by_id["missing-symbol"]["status"], "missing_symbol")
            self.assertEqual(by_id["missing-version"]["status"], "missing_version")
            self.assertEqual(
                by_id["missing-version"]["reason"], "version_not_defined_on_symbol"
            )
            self.assertEqual(by_id["unknown-provider"]["status"], "unknown")
            self.assertEqual(report["summary"]["satisfied"], 3)
            self.assertEqual(report["summary"]["missing_library"], 1)
            self.assertEqual(report["summary"]["missing_symbol"], 1)
            self.assertEqual(report["summary"]["missing_version"], 1)
            self.assertEqual(report["summary"]["unknown"], 1)

            fingerprint = sysroot_fingerprint(root)
            self.assertEqual(fingerprint, sysroot_fingerprint(root))
            (root / "etc.txt").write_text("changed", encoding="utf-8")
            self.assertNotEqual(fingerprint, sysroot_fingerprint(root))
            (root / "lib/libalias.so.1").unlink()
            (root / "lib/libalias.so.1").symlink_to("different.so.1")
            self.assertNotEqual(fingerprint, sysroot_fingerprint(root))

    def test_requirements_validation_and_cli(self) -> None:
        data = json.loads(REQUIREMENTS.read_text(encoding="utf-8"))
        mutations = [
            lambda d: d.update(schema="wrong"),
            lambda d: d.update(extra=True),
            lambda d: d["requirements"].append(dict(d["requirements"][0])),
            lambda d: d["requirements"][0].update(library="lib/../../x"),
            lambda d: d["requirements"][0].update(symbol="bad symbol"),
            lambda d: d["requirements"][0].update(version="not a version"),
            lambda d: d["requirements"][0].update(extra=1),
            lambda d: d["requirements"][0].update(id=""),
        ]
        for index, mutate in enumerate(mutations):
            with self.subTest(case=index):
                candidate = json.loads(json.dumps(data))
                mutate(candidate)
                with self.assertRaises(LinkageSysrootError):
                    parse_requirements(candidate)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "duplicate.json"
            path.write_text(
                '{"schema":"entrynav-linkage-requirements/v1","schema":"x"}',
                encoding="utf-8",
            )
            with self.assertRaises(LinkageSysrootError):
                load_requirements(path)
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.linkage_sysroot",
                "--sysroot",
                str(SYSROOT),
                "--requirements",
                str(REQUIREMENTS),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        parsed = json.loads(result.stdout)
        self.assertEqual(parsed["summary"]["satisfied"], 2)
        self.assertNotIn(str(ROOT), result.stdout)
        fp = subprocess.run(
            [sys.executable, "-m", "tools.linkage_sysroot", "--sysroot", str(SYSROOT), "--fingerprint"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(fp.returncode, 0, fp.stderr)
        self.assertEqual(json.loads(fp.stdout)["fingerprint"], sysroot_fingerprint(SYSROOT))

    def test_audit_source_is_static_only(self) -> None:
        source = Path("tools/linkage_sysroot.py").read_text(encoding="utf-8")
        for forbidden in ("subprocess", "ctypes", "CDLL", "dlopen", "os.system", "Popen"):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
