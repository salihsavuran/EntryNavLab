from __future__ import annotations

import inspect
import unittest
from pathlib import Path

from emulator.panel import Guest, PanelAdapter, State as PanelState
from sdk.playback import PlaybackController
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

    def send(self, key: str) -> None:
        self.sent.append(key)

    def next_state(self, timeout: float = 60) -> PanelState:
        return PanelState(0, 0, 0, 0, 5, 1, 0, 800, 0)

    def close(self) -> None:
        pass


class ReplayContractTests(unittest.TestCase):
    def test_contract_documents_two_independent_modes_and_responses(self) -> None:
        doc = Path("docs/scenario-replay.md").read_text(encoding="utf-8")
        section = doc.split("## Optional panel/guest integration", 1)[1]
        section = section.split("## Compatibility and verification", 1)[0]
        self.assertIn("Two independent modes and response contract", section)
        for token in (
            "Guest mode (ARM Linux state)",
            "Preview mode (host synthetic state)",
            "STATE ",
            "menu page phone play volume ignition speed rpm position",
            "left`, `right`, `enter`, `back`, `power`, `tick`, `quit",
            "HALT",
            "preview_state",
            "guest_state",
            "GuestDisconnected",
            "UnsupportedGuestOperation",
            "Historical integration gaps traced",
        ):
            self.assertIn(token, section)

    def test_guest_methods_never_touch_preview_and_preview_never_sends(self) -> None:
        events = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        clock = FakeClock()
        guest = FakeGuest()
        adapter = PanelAdapter(preview_events=events, clock=clock, guest=guest)
        # Preview actions never write the guest stream.
        adapter.preview_play()
        self.assertEqual(adapter.poll_preview()[0], events[0])
        self.assertEqual(guest.sent, [])
        self.assertIsNone(adapter.guest_state)
        # Guest actions never change preview state or playback timeline.
        preview_before = adapter.preview_state
        now_before = adapter._preview.now_ms
        guest_state = adapter.send_guest("right")
        self.assertEqual(guest.sent, ["right"])
        self.assertEqual(adapter.guest_state, guest_state)
        self.assertEqual(adapter.preview_state, preview_before)
        self.assertEqual(adapter._preview.now_ms, now_before)
        self.assertEqual(adapter._preview.playing, True)
        self.assertIsInstance(adapter.preview_state, VehicleState)
        self.assertIsInstance(adapter.guest_state, PanelState)
        self.assertIsInstance(adapter._preview, PlaybackController)

    def test_guest_serial_surface_remains_key_oriented(self) -> None:
        source = inspect.getsource(Guest.send)
        self.assertIn('key + "\\n"', source)
        self.assertNotIn("vehicle_input", source)
        init = Path("emulator/guest/init").read_text(encoding="utf-8")
        handler = Path("emulator/guest/serial_handler.sh").read_text(encoding="utf-8")
        self.assertIn(". /serial_handler.sh", init)
        self.assertIn("serial_loop", init)
        self.assertIn("controller \"$key\"", handler)
        self.assertIn('echo "STATE ', handler)
        runtime = Path("emulator/guest/runtime.c").read_text(encoding="utf-8")
        self.assertIn("parse_vehicle_input", runtime)
        self.assertIn("ENTRYNAV_NO_START", runtime)


if __name__ == "__main__":
    unittest.main()
