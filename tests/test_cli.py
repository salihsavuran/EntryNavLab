from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

FIXTURE = "tests/fixtures/scenario_city.json"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "simulation.vehicle.cli", *args],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )


class CliTests(unittest.TestCase):
    def test_validate_stable_json_lines(self) -> None:
        first = _run("validate", FIXTURE)
        second = _run("validate", FIXTURE)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, second.stdout)
        lines = first.stdout.splitlines()
        self.assertEqual(len(lines), 1)
        row = json.loads(lines[0])
        self.assertEqual(row["command"], "validate")
        self.assertEqual(row["path"], FIXTURE)
        self.assertTrue(row["valid"])
        self.assertEqual(row["events"], 10)
        self.assertEqual(row["duration_ms"], 12000)
        self.assertEqual(row["final_state"], {"ignition": True, "rpm": 800, "speed_kmh": 0})
        self.assertEqual(
            lines[0],
            '{"command":"validate","duration_ms":12000,"events":10,'
            '"final_state":{"ignition":true,"rpm":800,"speed_kmh":0},"path":"tests/fixtures/scenario_city.json","valid":true}',
        )

    def test_replay_stable_json_lines(self) -> None:
        first = _run("replay", FIXTURE)
        second = _run("replay", FIXTURE)
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(first.stdout, second.stdout)
        lines = first.stdout.splitlines()
        self.assertEqual(len(lines), 10)
        rows = [json.loads(line) for line in lines]
        self.assertEqual(rows[0], {"ignition": False, "rpm": 0, "speed_kmh": 0, "t_ms": 0})
        self.assertEqual(rows[-1], {"ignition": True, "rpm": 800, "speed_kmh": 0, "t_ms": 12000})
        self.assertEqual([row["t_ms"] for row in rows], [0, 500, 1500, 3500, 5000, 6500, 7500, 9000, 10500, 12000])
        self.assertTrue(first.stdout.endswith("\n"))
        self.assertNotIn("\n\n", first.stdout)

    def test_multiple_fixture_paths_keep_order(self) -> None:
        second_fixture = "tests/fixtures/scenario_stationary.json"
        result = _run("validate", FIXTURE, second_fixture)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual([row["path"] for row in rows], [FIXTURE, second_fixture])
        replay = _run("replay", second_fixture)
        self.assertEqual(replay.returncode, 0, replay.stderr)
        rows = [json.loads(line) for line in replay.stdout.splitlines()]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[-1]["rpm"], 800)

    def test_error_exits_are_nonzero_and_print_to_stderr(self) -> None:
        cases = [
            ("validate", "tests/fixtures/does_not_exist.json"),
            ("replay", "tests/fixtures/does_not_exist.json"),
        ]
        for command, path in cases:
            with self.subTest(command=command, path=path):
                result = _run(command, path)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn("error:", result.stderr)
        with tempfile.TemporaryDirectory() as folder:
            bad = Path(folder) / "bad.json"
            bad.write_text("[]", encoding="utf-8")
            for command in ("validate", "replay"):
                result = _run(command, str(bad))
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn("empty", result.stderr)
            broken = Path(folder) / "broken.json"
            broken.write_text("{", encoding="utf-8")
            result = _run("validate", str(broken))
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            self.assertIn("error:", result.stderr)
        unknown = _run("unknown", FIXTURE)
        self.assertNotEqual(unknown.returncode, 0)


if __name__ == "__main__":
    unittest.main()
