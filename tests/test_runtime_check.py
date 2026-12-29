from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/check-runtime.sh"


class RuntimeCheckScriptTests(unittest.TestCase):
    def test_script_is_executable_valid_shell_and_bounded(self) -> None:
        self.assertTrue(SCRIPT.is_file())
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        result = subprocess.run(
            ["bash", "-n", str(SCRIPT)],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        text = SCRIPT.read_text(encoding="utf-8")
        for required in (
            "set -euo pipefail",
            "emulator/runtime/libanswer.c",
            "emulator/runtime/probe.c",
            "timeout 30",
            "timeout 10",
            "timeout 120 python3 emulator/panel.py --check",
            "RUNTIME probe-exit=42",
            "RUNTIME missing-library-exit=",
            "artifacts-preserved",
            "rm -rf \"$work\"",
        ):
            self.assertIn(required, text)
        for forbidden in (
            "guest-build.sh",
            "curl",
            "wget",
            "git ",
            "sudo",
            "xhost",
            "DISPLAY=",
        ):
            self.assertNotIn(forbidden, text)

    def test_script_only_uses_own_probe_and_existing_guest_check(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        self.assertIn("qemu-arm-static", text)
        self.assertIn("emulator/panel.py --check", text)
        self.assertNotIn("emulator/guest/init", text)
        self.assertNotIn("runtime.c", text)
        self.assertNotIn("scripts/run-tests.sh", text)
        # The script builds in a fresh temp dir, not in .lab/guest.
        self.assertIn("mktemp -d", text)
        self.assertNotIn("> .lab/guest", text)


if __name__ == "__main__":
    unittest.main()
