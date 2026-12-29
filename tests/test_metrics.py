from __future__ import annotations

import unittest
from pathlib import Path

from simulation.vehicle.metrics import ScenarioMetrics, compute_metrics
from simulation.vehicle.model import State
from simulation.vehicle.scenario import ScenarioEvent, parse_scenario

FIXTURE = Path("tests/fixtures/scenario_idle_acceleration_stop.json")


class MetricsTests(unittest.TestCase):
    def test_fixture_metrics_and_hand_check(self) -> None:
        events = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        metrics = compute_metrics(events)
        # Intervals held at: 20 km/h for 500 ms, 50 for 800 ms, 30 for 800 ms.
        expected_km = (20 * 500 + 50 * 800 + 30 * 800) / 3_600_000
        self.assertEqual(
            metrics,
            ScenarioMetrics(
                duration_ms=3200,
                peak_speed_kmh=50,
                peak_rpm=2400,
                distance_km=expected_km,
            ),
        )
        self.assertAlmostEqual(metrics.distance_km, 74_000 / 3_600_000)

    def test_irregular_intervals_hand_checked(self) -> None:
        events = (
            ScenarioEvent(1000, State(True, 10, 1000)),
            ScenarioEvent(2000, State(True, 30, 2000)),
            ScenarioEvent(3500, State(True, 0, 500)),
        )
        # Held 10 km/h for 1000 ms and 30 km/h for 1500 ms:
        # (10 * 1000 + 30 * 1500) / 3600000 = 55 / 3600 km.
        metrics = compute_metrics(events)
        self.assertEqual(metrics.duration_ms, 2500)
        self.assertEqual(metrics.peak_speed_kmh, 30)
        self.assertEqual(metrics.peak_rpm, 2000)
        self.assertAlmostEqual(metrics.distance_km, 55 / 3600, places=12)
        self.assertEqual(metrics.distance_km, (10 * 1000 + 30 * 1500) / 3_600_000)

    def test_single_event_has_zero_duration_and_distance(self) -> None:
        events = (ScenarioEvent(500, State(False, 0, 0)),)
        metrics = compute_metrics(events)
        self.assertEqual(metrics, ScenarioMetrics(0, 0, 0, 0.0))

    def test_empty_and_invalid_events_rejected(self) -> None:
        with self.assertRaises(ValueError):
            compute_metrics(())
        with self.assertRaises(ValueError):
            compute_metrics(
                (
                    ScenarioEvent(100, State(True, 0, 800)),
                    ScenarioEvent(100, State(True, 1, 900)),
                )
            )
        with self.assertRaises(ValueError):
            compute_metrics([("bad", State(True, 0, 800))])  # type: ignore[list-item]


if __name__ == "__main__":
    unittest.main()
