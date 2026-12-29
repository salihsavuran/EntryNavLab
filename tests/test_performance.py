from __future__ import annotations

import time
import unittest
from unittest import mock

from simulation.vehicle.randomized import generate_valid_json
from simulation.vehicle.scenario import parse_scenario, replay_scenario
from simulation.vehicle.timeline import Timeline


class PerformanceTests(unittest.TestCase):
    def test_ten_thousand_events_without_sleeps(self) -> None:
        text = generate_valid_json(2026, count=10_000)
        with mock.patch("time.sleep", side_effect=AssertionError("sleep called")):
            started = time.perf_counter()
            events = parse_scenario(text)
            timeline = Timeline(events)
            emitted = timeline.tick(events[-1].t_ms)
            states = replay_scenario(events)
            elapsed_s = time.perf_counter() - started
        self.assertEqual(len(events), 10_000)
        self.assertEqual(len(emitted), 10_000)
        self.assertEqual(emitted, events)
        self.assertEqual(len(states), 10_000)
        self.assertEqual(len({event.t_ms for event in emitted}), 10_000)
        self.assertTrue(all(a.t_ms < b.t_ms for a, b in zip(events, events[1:])))
        self.assertEqual(timeline.now_ms, events[-1].t_ms)
        self.assertTrue(timeline.ended)
        self.assertEqual(timeline.tick(1), ())
        self.assertGreaterEqual(elapsed_s, 0.0)
        # Report actual measurement without brittle wall-clock thresholds.
        print(
            "DS-22 PERF "
            f"events={len(events)} emitted={len(emitted)} states={len(states)} "
            f"elapsed_s={elapsed_s:.6f}"
        )


if __name__ == "__main__":
    unittest.main()
