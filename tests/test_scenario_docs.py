from __future__ import annotations

import importlib
import json
import subprocess
import sys
import unittest
from pathlib import Path

from simulation.recording import Recording, decode_recording, encode_recording
from simulation.vehicle.metrics import compute_metrics
from simulation.vehicle.scenario import parse_scenario
from simulation.vehicle.timeline import Timeline

FIXTURE = Path("tests/fixtures/scenario_idle_acceleration_stop.json")
CITY = "tests/fixtures/scenario_city.json"


class ScenarioReplayDocExamplesTests(unittest.TestCase):
    def test_doc_exists_with_required_sections(self) -> None:
        doc = Path("docs/scenario-replay.md").read_text(encoding="utf-8")
        for heading in (
            "## Scenario schema",
            "## CLI (JSON Lines)",
            "## Timeline and playback APIs",
            "## Timestamped SDK callbacks and recordings",
            "## Controller events and stream merge",
            "## Optional panel/guest integration",
            "## Compatibility and verification",
            "## Limitations",
        ):
            self.assertIn(heading, doc)
        self.assertIn("tests/fixtures/scenario_city.json", doc)

    def test_cli_examples_run_and_match_document(self) -> None:
        validate = subprocess.run(
            [sys.executable, "-m", "simulation.vehicle.cli", "validate", CITY],
            capture_output=True, text=True, check=True, timeout=10,
        )
        rows = [json.loads(line) for line in validate.stdout.splitlines()]
        self.assertEqual(rows[0]["duration_ms"], 12000)
        self.assertEqual(rows[0]["events"], 10)
        replay = subprocess.run(
            [sys.executable, "-m", "simulation.vehicle.cli", "replay", str(FIXTURE)],
            capture_output=True, text=True, check=True, timeout=10,
        )
        first = json.loads(replay.stdout.splitlines()[0])
        self.assertEqual(first, {"ignition": False, "rpm": 0, "speed_kmh": 0, "t_ms": 0})
        self.assertEqual(len(replay.stdout.splitlines()), 7)

    def test_python_examples_work(self) -> None:
        events = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        timeline = Timeline(events)
        self.assertEqual(timeline.tick(0), (events[0],))
        self.assertEqual(timeline.tick(500), events[1:3])
        metrics = compute_metrics(events)
        self.assertEqual(metrics.peak_speed_kmh, 50)
        self.assertAlmostEqual(metrics.distance_km, 74_000 / 3_600_000)
        render = importlib.import_module("mods.hello-world.main").render
        from sdk.callbacks import replay_timestamped

        rows = replay_timestamped(events, render)
        self.assertEqual(rows[0].output, "Hello EntryNavLab | 0 km/h | 0 rpm")
        recording = Recording(vehicle=events)
        data = encode_recording(recording)
        self.assertEqual(decode_recording(data), recording)
        self.assertEqual(encode_recording(decode_recording(data)), data)
        self.assertEqual(Recording(vehicle=events, controller=()).version, 1)


if __name__ == "__main__":
    unittest.main()
