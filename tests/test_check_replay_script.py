from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/check-replay.sh"
DOC = ROOT / "docs/scenario-replay.md"


class CheckReplayScriptTests(unittest.TestCase):
    def test_script_is_executable_valid_shell_and_opt_in(self) -> None:
        self.assertTrue(SCRIPT.is_file())
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        syntax = subprocess.run(
            ["bash", "-n", str(SCRIPT)], capture_output=True, text=True, timeout=10
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)
        help_result = subprocess.run(
            ["bash", str(SCRIPT), "--help"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("Opt-in live check", help_result.stdout)
        self.assertIn("Does not rebuild", help_result.stdout)
        self.assertNotIn("REPLAY live-guest=passed", help_result.stdout)
        bad_arg = subprocess.run(
            ["bash", str(SCRIPT), "--unexpected"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertNotEqual(bad_arg.returncode, 0)

    def test_script_contains_exact_synthetic_guest_check_and_expected_lines(self) -> None:
        text = SCRIPT.read_text(encoding="utf-8")
        for token in (
            "set -euo pipefail",
            "source scripts/env.sh",
            "timeout 120 python3 -",
            "from emulator.panel import Guest, State as PanelState",
            "from sdk.forwarding import GuestForwarder",
            "from sdk.vehicle_input import VehicleInput",
            "REPLAY initial=ok state=",
            "REPLAY frame1=ok state=",
            "REPLAY reject-timestamp=ok",
            "REPLAY reject-state-preserved=ok state=",
            "REPLAY reject-bounds=ok",
            "REPLAY reset=ok state=",
            "REPLAY after-reset-frame=ok state=",
            "REPLAY manual-enter=ok state=",
            "REPLAY manual-back=ok state=",
            "REPLAY manual-power-off=ok state=",
            "REPLAY manual-power-on=ok state=",
            "REPLAY manual-timestamp-reset=ok state=",
            "REPLAY manual-return=ok state=",
            "REPLAY live-guest=passed",
            "guest_before=\"$(sha256sum",
            "guest_after=\"$(sha256sum",
        ):
            self.assertIn(token, text)
        # The docstring comment mentions the rebuild command; strip comments
        # for the execution check.
        non_comment = "\n".join(
            line for line in text.splitlines() if not line.lstrip().startswith("#")
        )
        for forbidden in ("guest-build.sh", "curl", "wget", "ssh", "scp", "git "):
            self.assertNotIn(forbidden, non_comment)

    def test_documented_command_and_expected_output_are_not_marked_passed(self) -> None:
        doc = DOC.read_text(encoding="utf-8")
        self.assertIn("## Opt-in live synthetic guest check", doc)
        self.assertIn("bash scripts/guest-build.sh", doc)
        self.assertIn("bash scripts/check-replay.sh", doc)
        self.assertIn("REPLAY live-guest=passed", doc)
        self.assertIn("did not mark that live run passed", doc)
        section = doc.split("## Opt-in live synthetic guest check", 1)[1]
        self.assertIn("REPLAY initial=ok state=0 0 0 0 5 1 0 800 0", section)
        self.assertIn("REPLAY manual-return=ok state=6 0 0 0 5 1 0 950 0", section)


if __name__ == "__main__":
    unittest.main()
