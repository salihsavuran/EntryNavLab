from __future__ import annotations

import importlib
import unittest
from pathlib import Path
from unittest import mock

from sdk.callbacks import TimedOutput, replay_timestamped
from sdk.host import replay as host_replay
from simulation.vehicle.model import State
from simulation.vehicle.scenario import ScenarioEvent, parse_scenario, replay_scenario

FIXTURE = Path("tests/fixtures/scenario_idle_acceleration_stop.json")


def _hello_renderer():
    # Import without running the Hello World module's __main__ block.
    module = importlib.import_module("mods.hello-world.main")
    return module.render


class TimestampedCallbacksTests(unittest.TestCase):
    def test_existing_hello_world_renderer_with_timestamped_callbacks(self) -> None:
        events = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        render = _hello_renderer()
        seen: list[tuple[int, State, str]] = []
        outputs = replay_timestamped(events, render, on_event=lambda t, s, out: seen.append((t, s, out)))
        self.assertEqual(len(outputs), 7)
        self.assertEqual([row.t_ms for row in outputs], [0, 100, 500, 1000, 1800, 2600, 3200])
        self.assertEqual(
            [row.output for row in outputs],
            [
                "Hello EntryNavLab | 0 km/h | 0 rpm",
                "Hello EntryNavLab | 0 km/h | 800 rpm",
                "Hello EntryNavLab | 20 km/h | 1400 rpm",
                "Hello EntryNavLab | 50 km/h | 2400 rpm",
                "Hello EntryNavLab | 30 km/h | 1600 rpm",
                "Hello EntryNavLab | 0 km/h | 800 rpm",
                "Hello EntryNavLab | 0 km/h | 0 rpm",
            ],
        )
        self.assertTrue(all(isinstance(row, TimedOutput) for row in outputs))
        self.assertEqual(
            seen,
            [(row.t_ms, row.state, row.output) for row in outputs],
        )
        # Existing sdk.host.replay remains unchanged and produces identical text.
        self.assertEqual(
            outputs and [row.output for row in outputs],
            host_replay(replay_scenario(events), render),
        )

    def test_callback_optional_and_no_sleeps(self) -> None:
        events = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        render = _hello_renderer()
        with mock.patch("time.sleep", side_effect=AssertionError("sleep called")):
            first = replay_timestamped(events, render)
            second = replay_timestamped(events, render)
        self.assertEqual(first, second)
        self.assertEqual([row.t_ms for row in first], [0, 100, 500, 1000, 1800, 2600, 3200])

    def test_invalid_events_rejected_before_render_or_callback(self) -> None:
        render = _hello_renderer()
        called: list[int] = []
        with self.assertRaises(ValueError):
            replay_timestamped(
                [ScenarioEvent(100, State(True, 0, 800)), ScenarioEvent(100, State(True, 1, 900))],
                render,
                on_event=lambda t, s, out: called.append(t),
            )
        self.assertEqual(called, [])
        with self.assertRaises(ValueError):
            replay_timestamped([("bad", State(True, 0, 800))], render)  # type: ignore[list-item]


if __name__ == "__main__":
    unittest.main()
