from __future__ import annotations

import inspect
import unittest
from pathlib import Path

from emulator import panel
from emulator.panel import (
    BUTTON_ROW_Y,
    CANVAS_HEIGHT,
    CANVAS_WIDTH,
    PREVIEW_STRIP_HEIGHT,
    PREVIEW_STRIP_Y,
    WINDOW_HEIGHT,
    PanelAdapter,
    State as PanelState,
    format_preview_strip,
)
from simulation.vehicle.model import State as VehicleState
from simulation.vehicle.scenario import parse_scenario

FIXTURE = Path("tests/fixtures/scenario_idle_acceleration_stop.json")


class FakeClock:
    def __init__(self) -> None:
        self.now_ms = 0

    def __call__(self) -> int:
        return self.now_ms


class FakeGuest:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.state = PanelState(0, 0, 0, 0, 5, 1, 0, 800, 0)

    def send(self, key: str) -> None:
        self.sent.append(key)

    def next_state(self, timeout: float = 60) -> PanelState:
        return self.state

    def close(self) -> None:
        pass


class PreviewStripTests(unittest.TestCase):
    def test_format_preview_strip_values_are_synthetic_and_include_units(self) -> None:
        on = format_preview_strip(VehicleState(True, 30, 1800), 500)
        self.assertEqual(
            on,
            {
                "title": "SYNTHETIC PREVIEW",
                "ignition": "Ignition: ON",
                "speed": "Speed: 30 km/h",
                "rpm": "RPM: 1800 rpm",
                "position": "Timeline: 500 ms",
            },
        )
        off = format_preview_strip(VehicleState(False, 0, 0), 0)
        self.assertEqual(off["ignition"], "Ignition: OFF")
        self.assertEqual(off["speed"], "Speed: 0 km/h")
        self.assertEqual(off["rpm"], "RPM: 0 rpm")
        self.assertEqual(off["position"], "Timeline: 0 ms")
        self.assertEqual(off["title"], "SYNTHETIC PREVIEW")
        unconfigured = format_preview_strip(None, 0, configured=False)
        self.assertEqual(unconfigured["ignition"], "Ignition: --")
        self.assertEqual(unconfigured["speed"], "Speed: -- km/h")
        self.assertEqual(unconfigured["rpm"], "RPM: -- rpm")
        self.assertEqual(unconfigured["position"], "Timeline: -- ms")
        waiting = format_preview_strip(None, 250, configured=True)
        self.assertEqual(waiting["position"], "Timeline: 250 ms")
        self.assertEqual(waiting["ignition"], "Ignition: --")

    def test_preview_strip_is_outside_default_canvas(self) -> None:
        self.assertEqual((CANVAS_WIDTH, CANVAS_HEIGHT), (800, 480))
        self.assertGreaterEqual(PREVIEW_STRIP_Y, CANVAS_HEIGHT)
        self.assertGreaterEqual(BUTTON_ROW_Y, PREVIEW_STRIP_Y + PREVIEW_STRIP_HEIGHT)
        self.assertGreaterEqual(WINDOW_HEIGHT, BUTTON_ROW_Y + 50)
        source = inspect.getsource(panel.display)
        self.assertIn("tk.Canvas(root, width=CANVAS_WIDTH, height=CANVAS_HEIGHT", source)
        self.assertIn("format_preview_strip(", source)
        self.assertIn("adapter.preview_state", source)
        self.assertIn("draw(current)", source)
        self.assertNotIn("draw(adapter.preview_state", source)
        self.assertNotIn("current = adapter.preview_state", source)
        self.assertNotIn("draw(s.preview_state", source)

    def test_preview_updates_never_overwrite_guest_state(self) -> None:
        events = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        clock = FakeClock()
        guest = FakeGuest()
        adapter = PanelAdapter(preview_events=events, clock=clock, guest=guest)
        self.assertTrue(adapter.preview_configured)
        self.assertEqual(adapter.preview_now_ms, 0)
        guest_state = adapter.send_guest("enter")
        self.assertEqual(guest.sent, ["enter"])
        adapter.preview_play()
        clock.now_ms = 500
        emitted = adapter.poll_preview()
        self.assertGreaterEqual(len(emitted), 1)
        self.assertEqual(adapter.preview_now_ms, 500)
        self.assertEqual(adapter.guest_state, guest_state)
        self.assertIsNotNone(adapter.preview_state)
        self.assertEqual(guest.sent, ["enter"])
        values = format_preview_strip(adapter.preview_state, adapter.preview_now_ms)
        self.assertEqual(values["position"], "Timeline: 500 ms")
        self.assertIn(values["ignition"], ("Ignition: ON", "Ignition: OFF"))
        # Default adapter without a scenario has no preview state and no guest.
        default = PanelAdapter()
        self.assertFalse(default.preview_configured)
        self.assertEqual(default.preview_now_ms, 0)


if __name__ == "__main__":
    unittest.main()
