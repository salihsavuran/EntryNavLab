from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.linkage_manifest import (
    LinkageManifestError,
    load_manifest,
    parse_manifest,
    verify_manifest_files,
)

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "tests/fixtures/linkage/sysroot_manifest.json"
CONTENTS = {
    "lib/libc.so.6": b"synthetic-libc-for-manifest\n",
    "lib/ld-linux-armhf.so.3": b"synthetic-loader-for-manifest\n",
}


class LinkageManifestTests(unittest.TestCase):
    def baseline(self) -> dict:
        return json.loads(MANIFEST.read_text(encoding="utf-8"))

    def write_synthetic_root(self, root: Path) -> None:
        for rel, data in CONTENTS.items():
            path = root / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)

    def test_valid_synthetic_manifest_and_digest_verification(self) -> None:
        manifest = load_manifest(MANIFEST)
        self.assertEqual(manifest.architecture["machine"], "EM_ARM")
        self.assertEqual(manifest.architecture["class_bits"], 32)
        self.assertTrue(manifest.architecture["little_endian"])
        self.assertEqual(manifest.architecture["eabi_version"], 5)
        self.assertEqual(manifest.architecture["float_abi"], "hard")
        self.assertEqual(len(manifest.files), 2)
        self.assertEqual(manifest.by_path()["lib/libc.so.6"].license, "LGPL-2.1-or-later")
        self.assertEqual(
            hashlib.sha256(CONTENTS["lib/libc.so.6"]).hexdigest(),
            manifest.by_path()["lib/libc.so.6"].sha256,
        )
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "sysroot"
            self.write_synthetic_root(root)
            result = verify_manifest_files(manifest, root)
            self.assertTrue(result["verified"])
            self.assertEqual(result["file_count"], 2)
            self.assertEqual(
                result["total_bytes"], sum(len(value) for value in CONTENTS.values())
            )
            self.assertIn("lib/libc.so.6", result["files"])
            # Verification is read-only.
            for rel, data in CONTENTS.items():
                self.assertEqual((root / rel).read_bytes(), data)

    def test_missing_file_and_digest_mismatch_are_rejected(self) -> None:
        manifest = load_manifest(MANIFEST)
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "sysroot"
            self.write_synthetic_root(root)
            (root / "lib/libc.so.6").write_bytes(b"changed")
            with self.assertRaisesRegex(LinkageManifestError, "digest mismatch"):
                verify_manifest_files(manifest, root)
            (root / "lib/libc.so.6").unlink()
            with self.assertRaises(LinkageManifestError):
                verify_manifest_files(manifest, root)
            # Symlink escaping the root is never accepted.
            outside = Path(folder) / "outside.bin"
            outside.write_bytes(CONTENTS["lib/libc.so.6"])
            (root / "lib/libc.so.6").symlink_to("../../outside.bin")
            with self.assertRaises(LinkageManifestError):
                verify_manifest_files(manifest, root)

    def test_unsafe_paths_duplicates_and_bad_digests_are_rejected(self) -> None:
        unsafe_paths = [
            "/etc/passwd",
            "../outside",
            "lib/../../outside",
            "lib/./file",
            "lib//file",
            "lib\\file",
            "C:/windows",
            "https://example.invalid/file",
            "",
            123,
        ]
        for path in unsafe_paths:
            with self.subTest(path=path):
                data = self.baseline()
                data["files"][0]["path"] = path
                with self.assertRaises(LinkageManifestError):
                    parse_manifest(data)
        data = self.baseline()
        data["files"].append(dict(data["files"][0]))
        with self.assertRaisesRegex(LinkageManifestError, "duplicate manifest path"):
            parse_manifest(data)
        for digest in ("abc", "0" * 63, "A" * 64, "g" * 64, 123, None):
            with self.subTest(digest=digest):
                data = self.baseline()
                data["files"][0]["sha256"] = digest
                with self.assertRaises(LinkageManifestError):
                    parse_manifest(data)

    def test_provenance_architecture_license_and_personal_fields(self) -> None:
        mutations = [
            lambda d: d.update(schema="wrong"),
            lambda d: d.update(extra=1),
            lambda d: d.update(provenance=""),
            lambda d: d["architecture"].update(machine="EM_AARCH64"),
            lambda d: d["architecture"].update(class_bits=64),
            lambda d: d["architecture"].update(little_endian=False),
            lambda d: d["architecture"].update(eabi_version=4),
            lambda d: d["architecture"].update(float_abi="soft"),
            lambda d: d["architecture"].update(class_bits=True),
            lambda d: d["architecture"].update(extra="x86"),
            lambda d: d["files"][0].update(license=""),
            lambda d: d["files"][0].update(license="bad/license"),
            lambda d: d["files"][0].update(license="line\nbreak"),
            lambda d: d["files"][0].update(extra="personal"),
            lambda d: d.update(email="person@example.invalid"),
            lambda d: d.update(files=[]),
        ]
        for index, mutate in enumerate(mutations):
            with self.subTest(case=index):
                data = self.baseline()
                mutate(data)
                with self.assertRaises(LinkageManifestError):
                    parse_manifest(data)
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "duplicate.json"
            path.write_text(
                '{"schema":"entrynav-linkage-sysroot-manifest/v1","schema":"x"}',
                encoding="utf-8",
            )
            with self.assertRaisesRegex(LinkageManifestError, "duplicate JSON key"):
                load_manifest(path)

    def test_cli_validation_and_static_offline_source(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "sysroot"
            self.write_synthetic_root(root)
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "tools.linkage_manifest",
                    "--manifest",
                    str(MANIFEST),
                    "--root",
                    str(root),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            parsed = json.loads(result.stdout)
            self.assertTrue(parsed["valid"])
            self.assertTrue(parsed["files"]["verified"])
            self.assertNotIn(folder, result.stdout)
            (root / "lib/libc.so.6").write_bytes(b"bad")
            bad = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "tools.linkage_manifest",
                    "--manifest",
                    str(MANIFEST),
                    "--root",
                    str(root),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotEqual(bad.returncode, 0)
            self.assertIn("error:", bad.stderr)
        source = (ROOT / "tools/linkage_manifest.py").read_text(encoding="utf-8")
        for forbidden in (
            "urllib",
            "requests",
            "socket",
            "subprocess",
            "curl",
            "wget",
            "pip ",
            "dnf ",
            "os.system",
        ):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
