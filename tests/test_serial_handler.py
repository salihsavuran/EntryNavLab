from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUEST = ROOT / "emulator/guest"
TOOL_SOURCE = GUEST / "vehicle_input_tool.c"


class SerialHandlerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls._tmp.name)
        cls.binary = cls.base / "vehicle-input"
        compiled = subprocess.run(
            [
                "cc",
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-DENTRYNAV_VEHICLE_TOOL_HOST",
                str(TOOL_SOURCE),
                "-o",
                str(cls.binary),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if compiled.returncode != 0:
            raise AssertionError(compiled.stderr)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def setUp(self) -> None:
        self._test_tmp = tempfile.TemporaryDirectory()
        self.work = Path(self._test_tmp.name)
        for name in ("services.sh", "ceconn.sh", "serial_handler.sh"):
            shutil.copy2(GUEST / name, self.work / name)

    def tearDown(self) -> None:
        self._test_tmp.cleanup()

    def run_serial(self, stdin_text: str) -> subprocess.CompletedProcess[str]:
        script = (
            ". ./services.sh; . ./ceconn.sh; . ./serial_handler.sh; "
            "init_serial_state; state; serial_loop; "
            "printf 'FINAL %s %s %s %s %s %s %s %s %s [%s]\\n' "
            "$menu $page $phone $play $volume $ignition $speed $rpm "
            "$position \"$last_t_ms\""
        )
        env = os.environ.copy()
        env["VEHICLE_INPUT_BIN"] = str(self.binary)
        return subprocess.run(
            ["sh", "-c", script],
            cwd=self.work,
            env=env,
            input=stdin_text,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_valid_frames_are_acknowledged_and_update_only_vehicle_fields(self) -> None:
        result = self.run_serial(
            "VEH 1 100,1,30,1800\n"
            "VEH 1 200,0,0,0\n"
            "VEH 1 300,1,0,800\n"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(
            lines,
            [
                "STATE 0 0 0 0 5 1 0 800 0",
                "VEH OK 100 1 30 1800",
                "STATE 0 0 0 0 5 1 30 1800 0",
                "VEH OK 200 0 0 0",
                "STATE 0 0 0 0 5 0 0 0 0",
                "VEH OK 300 1 0 800",
                "STATE 0 0 0 0 5 1 0 800 0",
                "FINAL 0 0 0 0 5 1 0 800 0 [300]",
            ],
        )
        self.assertEqual(result.stderr, "")

    def test_rejections_preserve_state_timestamp_and_never_run_shell_syntax(self) -> None:
        marker = self.work / "pwned"
        lines = [
            "VEH 1 100,1,30,1800",
            "VEH 1 100,1,20,1400",          # equal timestamp
            "VEH 1 99,1,20,1400",           # backwards timestamp
            "VEH 1 200,1,301,0",            # bounds
            "VEH 1 200,0,5,0",              # transition
            "VEH 1 200,1,30",               # syntax/truncated
            "VEH 2 200,1,20,1400",          # version
            "VEH 1 200,1,0,0; touch pwned", # shell-like payload
            "VEH 1 200,1,0,0 $(touch pwned)",
            "VEH 1 " + "2" * 70 + ",1,0,0", # too long
            "VEH 1 101,1,40,2000",          # still accepted after rejections
        ]
        result = self.run_serial("\n".join(lines) + "\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(marker.exists(), "shell syntax from VEH line was executed")
        out = result.stdout.splitlines()
        self.assertEqual(
            out,
            [
                "STATE 0 0 0 0 5 1 0 800 0",
                "VEH OK 100 1 30 1800",
                "STATE 0 0 0 0 5 1 30 1800 0",
                "VEH ERROR timestamp",
                "VEH ERROR timestamp",
                "VEH ERROR bounds",
                "VEH ERROR transition",
                "VEH ERROR syntax",
                "VEH ERROR version",
                "VEH ERROR syntax",
                "VEH ERROR syntax",
                "VEH ERROR syntax",
                "VEH OK 101 1 40 2000",
                "STATE 0 0 0 0 5 1 40 2000 0",
                "FINAL 0 0 0 0 5 1 40 2000 0 [101]",
            ],
        )

    def test_reset_and_manual_power_reset_timestamp_and_manual_keys_stay_unchanged(self) -> None:
        result = self.run_serial(
            "VEH 1 500,1,20,1400\n"
            "VEH 1 RESET\n"
            "VEH 1 0,0,0,0\n"
            "power\n"
            "VEH 1 0,1,0,0\n"
            "left\n"
            "usb:KDZ:MSD\n"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(
            lines,
            [
                "STATE 0 0 0 0 5 1 0 800 0",
                "VEH OK 500 1 20 1400",
                "STATE 0 0 0 0 5 1 20 1400 0",
                "VEH OK RESET",
                "STATE 0 0 0 0 5 1 20 1400 0",
                "VEH OK 0 0 0 0",
                "STATE 0 0 0 0 5 0 0 0 0",
                "STATE 0 0 0 0 5 1 0 800 0",
                "VEH OK 0 1 0 0",
                "STATE 0 0 0 0 5 1 0 0 0",
                "STATE 6 0 0 0 5 1 0 0 0",
                "LAB DLT 1 KDZ MSD",
                "FINAL 6 0 0 0 5 1 0 0 0 [0]",
            ],
        )
        self.assertIn("LAB DLT 1 KDZ MSD", lines)
        self.assertNotIn("LAB", result.stderr)

    def test_boundary_frames_and_empty_line_manual_behavior(self) -> None:
        result = self.run_serial(
            "VEH 1 0,0,0,0\n"
            "VEH 1 86400000,1,300,12000\n"
            "VEH 1 86400001,1,0,0\n"
            "\n"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[1:5], [
            "VEH OK 0 0 0 0",
            "STATE 0 0 0 0 5 0 0 0 0",
            "VEH OK 86400000 1 300 12000",
            "STATE 0 0 0 0 5 1 300 12000 0",
        ])
        self.assertIn("STATE 0 0 0 0 5 1 300 12000 0", lines)
        self.assertEqual(lines[5], "VEH ERROR bounds")
        # Empty manual line keeps existing controller no-op + STATE behavior.
        self.assertEqual(lines[-2], "STATE 0 0 0 0 5 1 300 12000 0")
        self.assertEqual(lines[-1], "FINAL 0 0 0 0 5 1 300 12000 0 [86400000]")

    def test_init_and_handler_are_factored_without_eval_or_host_init(self) -> None:
        init = (GUEST / "init").read_text(encoding="utf-8")
        handler = (GUEST / "serial_handler.sh").read_text(encoding="utf-8")
        build = (ROOT / "scripts/guest-build.sh").read_text(encoding="utf-8")
        for token in (
            "/bin/runtime || exit 1",
            ". /services.sh",
            ". /ceconn.sh",
            ". /serial_handler.sh",
            "init_serial_state",
            "state",
            "serial_loop",
        ):
            self.assertIn(token, init)
        self.assertNotIn("eval", init)
        self.assertNotIn("eval", handler)
        self.assertNotIn("sh -c", handler)
        self.assertIn('"$vehicle_input_bin"', handler)
        self.assertIn('printf \'%s\\n\' "$veh_line"', handler)
        self.assertIn("VEH ERROR timestamp", handler)
        self.assertIn("VEH ERROR syntax", handler)
        self.assertIn("serial_handler.sh", build)
        self.assertLessEqual(len(handler.splitlines()), 150)


if __name__ == "__main__":
    unittest.main()
