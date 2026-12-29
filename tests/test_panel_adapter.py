from __future__ import annotations

import unittest
from pathlib import Path

from emulator.panel import GuestDisconnected, PanelAdapter, State as PanelState
from sdk.guest_transport import UnsupportedGuestOperation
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
        self.close_calls = 0
        self.states = iter(
            (
                PanelState(0, 0, 0, 0, 5, 1, 0, 800, 0),
                PanelState(0, 1, 0, 0, 5, 1, 0, 800, 0),
            )
        )

    def send(self, key: str) -> None:
        self.sent.append(key)

    def next_state(self, timeout: float = 60) -> PanelState:
        return next(self.states)

    def close(self) -> None:
        self.close_calls += 1


class PanelAdapterTests(unittest.TestCase):
    def test_guest_and_preview_state_are_distinct(self) -> None:
        clock = FakeClock()
        guest = FakeGuest()
        preview_events = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        adapter = PanelAdapter(preview_events=preview_events, clock=clock, guest=guest)
        self.assertTrue(adapter.guest_connected)
        self.assertFalse(adapter.preview_playing)
        # Guest interaction updates only guest_state (panel STATE shape).
        guest_state = adapter.send_guest("right")
        self.assertEqual(guest.sent, ["right"])
        self.assertEqual(guest_state, PanelState(0, 0, 0, 0, 5, 1, 0, 800, 0))
        self.assertEqual(adapter.guest_state, guest_state)
        self.assertIsNone(adapter.preview_state)
        # Preview playback updates only preview_state (vehicle State shape).
        adapter.preview_play()
        self.assertTrue(adapter.preview_playing)
        self.assertEqual(adapter.poll_preview(), (preview_events[0],))
        self.assertEqual(adapter.preview_state, VehicleState(False, 0, 0))
        self.assertEqual(adapter.guest_state, guest_state)
        self.assertEqual(adapter.send_guest("enter"), PanelState(0, 1, 0, 0, 5, 1, 0, 800, 0))
        self.assertEqual(adapter.guest_state.page, 1)
        self.assertEqual(adapter.preview_state, VehicleState(False, 0, 0))
        self.assertIsInstance(adapter.guest_state, PanelState)
        self.assertIsInstance(adapter.preview_state, VehicleState)

    def test_disconnect_guest_closes_once_and_keeps_preview(self) -> None:
        clock = FakeClock()
        guest = FakeGuest()
        events = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        adapter = PanelAdapter(preview_events=events, clock=clock, guest=guest)
        adapter.preview_play()
        adapter.poll_preview()
        with self.assertRaises(UnsupportedGuestOperation):
            adapter.send_guest("unsupported")
        adapter.send_guest("enter")
        adapter.disconnect_guest()
        self.assertFalse(adapter.guest_connected)
        self.assertEqual(guest.close_calls, 1)
        self.assertEqual(adapter.guest_state.page, 0)
        adapter.disconnect_guest()  # idempotent
        self.assertEqual(guest.close_calls, 1)
        with self.assertRaises(GuestDisconnected):
            adapter.send_guest("back")
        # Preview remains usable after guest disconnect.
        clock.now_ms = 500
        emitted = adapter.poll_preview()
        self.assertEqual([event.t_ms for event in emitted], [100, 500])
        self.assertEqual(adapter.preview_state, VehicleState(True, 20, 1400))

    def test_cancel_preview_stops_playback_without_guest_state_change(self) -> None:
        clock = FakeClock()
        guest = FakeGuest()
        events = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        adapter = PanelAdapter(preview_events=events, clock=clock, guest=guest)
        guest_state = adapter.send_guest("power")
        adapter.preview_play()
        adapter.poll_preview()
        adapter.cancel_preview()
        self.assertTrue(adapter.preview_cancelled)
        self.assertFalse(adapter.preview_playing)
        clock.now_ms = 1000
        self.assertEqual(adapter.poll_preview(), ())
        self.assertEqual(adapter.preview_state, VehicleState(False, 0, 0))
        self.assertEqual(adapter.guest_state, guest_state)
        self.assertTrue(adapter.guest_connected)
        adapter.preview_restart()
        self.assertFalse(adapter.preview_cancelled)
        adapter.preview_play()
        self.assertEqual(adapter.poll_preview(), (events[0],))
        adapter.preview_seek(1000)
        self.assertEqual(adapter.preview_state, VehicleState(True, 50, 2400))
        self.assertEqual(adapter.guest_state, guest_state)
        adapter.cancel_guest()
        self.assertEqual(guest.close_calls, 1)
        self.assertEqual(adapter.preview_state, VehicleState(True, 50, 2400))

    def test_invalid_adapter_configuration(self) -> None:
        events = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        with self.assertRaises(ValueError):
            PanelAdapter(preview_events=events)
        adapter = PanelAdapter()
        with self.assertRaises(ValueError):
            adapter.preview_play()
        with self.assertRaises(GuestDisconnected):
            adapter.send_guest("left")




class PanelReviewTests(unittest.TestCase):
    def test_quit_never_waits_for_state(self) -> None:
        guest = FakeGuest()
        adapter = PanelAdapter(guest=guest)
        with self.assertRaises(GuestDisconnected):
            adapter.send_guest("quit")
        self.assertFalse(adapter.guest_connected)
        self.assertEqual(guest.close_calls, 1)
        self.assertEqual(guest.sent, [])

    def test_restart_clears_previous_preview(self) -> None:
        adapter = PanelAdapter(parse_scenario(FIXTURE.read_text()), FakeClock())
        self.assertIsNotNone(adapter.preview_seek(500))
        adapter.preview_restart()
        self.assertIsNone(adapter.preview_state)

    def test_direct_script_import_without_pythonpath(self) -> None:
        import subprocess
        import sys
        subprocess.run([sys.executable, "-I", "emulator/panel.py", "--help"],
                       capture_output=True, timeout=5, check=True)


if __name__ == "__main__":
    unittest.main()
