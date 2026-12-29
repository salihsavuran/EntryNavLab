from __future__ import annotations

import unittest
from pathlib import Path

from simulation.controller.events import ControllerEvent
from simulation.merge import MergedEvent, merge_streams
from simulation.vehicle.scenario import ScenarioEvent, parse_scenario

FIXTURE = Path("tests/fixtures/scenario_idle_acceleration_stop.json")


class MergeTests(unittest.TestCase):
    def test_tie_order_vehicle_first_and_controller_stable(self) -> None:
        vehicle = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        controller = (
            ControllerEvent(100, "rotate", "right"),
            ControllerEvent(100, "select"),
            ControllerEvent(500, "menu"),
            ControllerEvent(50, "back"),
        )
        merged = merge_streams(vehicle, controller)
        self.assertEqual(
            [(row.t_ms, row.source, row.event.action if row.source == "controller" else row.event.state) for row in merged],
            [
                (0, "vehicle", vehicle[0].state),
                (50, "controller", "back"),
                (100, "vehicle", vehicle[1].state),
                (100, "controller", "rotate"),
                (100, "controller", "select"),
                (500, "vehicle", vehicle[2].state),
                (500, "controller", "menu"),
                (1000, "vehicle", vehicle[3].state),
                (1800, "vehicle", vehicle[4].state),
                (2600, "vehicle", vehicle[5].state),
                (3200, "vehicle", vehicle[6].state),
            ],
        )
        self.assertTrue(all(isinstance(row, MergedEvent) for row in merged))

    def test_empty_optional_streams(self) -> None:
        vehicle = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        controller = (ControllerEvent(0, "menu"),)
        self.assertEqual(merge_streams(), ())
        self.assertEqual(merge_streams(vehicle=None, controller=None), ())
        v_only = merge_streams(vehicle=vehicle)
        self.assertEqual([row.event for row in v_only], list(vehicle))
        self.assertTrue(all(row.source == "vehicle" for row in v_only))
        c_only = merge_streams(controller=controller)
        self.assertEqual(len(c_only), 1)
        self.assertEqual(c_only[0].source, "controller")
        self.assertEqual(c_only[0].event, controller[0])
        self.assertEqual(merge_streams(vehicle=(), controller=()), ())

    def test_repeat_runs_are_identical_without_mutating_inputs(self) -> None:
        vehicle = list(parse_scenario(FIXTURE.read_text(encoding="utf-8")))
        controller = [
            ControllerEvent(0, "menu"),
            ControllerEvent(100, "rotate", "right"),
            ControllerEvent(100, "select"),
        ]
        vehicle_before = list(vehicle)
        controller_before = list(controller)
        first = merge_streams(vehicle, controller)
        second = merge_streams(vehicle, controller)
        self.assertEqual(first, second)
        self.assertEqual(vehicle, vehicle_before)
        self.assertEqual(controller, controller_before)

    def test_invalid_streams_rejected(self) -> None:
        with self.assertRaises(ValueError):
            merge_streams(vehicle=[("bad",)])  # type: ignore[list-item]
        with self.assertRaises(ValueError):
            merge_streams(
                vehicle=[
                    ScenarioEvent(10, parse_scenario(FIXTURE.read_text())[0].state),
                    ScenarioEvent(10, parse_scenario(FIXTURE.read_text())[1].state),
                ]
            )
        with self.assertRaises(ValueError):
            merge_streams(controller=[("bad",)])  # type: ignore[list-item]


if __name__ == "__main__":
    unittest.main()
