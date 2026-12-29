from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/check-linkage.sh"


class CheckLinkageScriptTests(unittest.TestCase):
    def test_script_is_executable_valid_shell_and_help_is_side_effect_free(self) -> None:
        self.assertTrue(SCRIPT.is_file())
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        syntax = subprocess.run(
            ["bash", "-n", str(SCRIPT)], capture_output=True, text=True, timeout=10
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)
        help_result = subprocess.run(
            ["bash", str(SCRIPT), "--help"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("fresh", help_result.stdout)
        self.assertIn("temporary directory", help_result.stdout)
        self.assertIn("SKIPPED", help_result.stdout)
        self.assertIn("sysroot fingerprint", help_result.stdout)
        self.assertIn("fetch packages", help_result.stdout)
        self.assertIn("access the network", help_result.stdout)
        self.assertNotIn("LINKAGE result=ok", help_result.stdout)
        bad = subprocess.run(
            ["bash", str(SCRIPT), "--unexpected"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertNotEqual(bad.returncode, 0)

    def test_script_contents_rebuilds_temp_offline_with_skip_and_fingerprint(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        for token in (
            "set -euo pipefail",
            "source scripts/env.sh",
            "mktemp -d",
            "trap 'rm -rf \"$work\"' EXIT",
            "timeout 30",
            "timeout 60",
            "timeout 120",
            "timeout 20",
            "tools.linkage_report",
            "--skip-runtime",
            "tools.linkage_sysroot",
            "--fingerprint",
            "SKIPPED",
            "LINKAGE sysroot-unchanged=ok",
            "LINKAGE result=ok",
            "sha256sum \"$work/report.json\"",
            "sha256sum \"$work/report.md\"",
            "command -v qemu-arm-static",
        ):
            self.assertIn(token, text)
        for forbidden in (
            "scripts/guest-build.sh",
            "scripts/guest-run.sh",
            "emulator/panel.py",
            "curl",
            "wget",
            "pip ",
            "dnf ",
            "git ",
            "sudo",
            "qemu-system-arm",
        ):
            self.assertNotIn(forbidden, text)


if __name__ == "__main__":
    unittest.main()
