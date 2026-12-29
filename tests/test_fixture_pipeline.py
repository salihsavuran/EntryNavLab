from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from emulator.panel import PanelAdapter, State as PanelState
from simulation.vehicle.metrics import compute_metrics
from simulation.vehicle.model import State as VehicleState
from simulation.vehicle.scenario import parse_scenario, replay_scenario
from simulation.vehicle.timeline import Timeline

CITY = Path("tests/fixtures/scenario_city.json")


class FakeClock:
    def __init__(self) -> None:
        self.now_ms = 0

    def __call__(self) -> int:
        return self.now_ms

    def advance(self, delta: int) -> None:
        self.now_ms += delta


class FakePanel:
    """Minimal panel sink: only receives preview states, never touches hardware."""

    def __init__(self) -> None:
        self.preview_states: list[VehicleState] = []

    def receive_preview(self, event) -> None:
        self.preview_states.append(event.state)


class FakeGuest:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.closed = 0

    def send(self, key: str) -> None:
        self.sent.append(key)

    def next_state(self, timeout: float = 60) -> PanelState:
        return PanelState(0, 0, 0, 0, 5, 1, 0, 800, 0)

    def close(self) -> None:
        self.closed += 1


class FixturePipelineTests(unittest.TestCase):
    def test_city_fixture_timeline_adapter_fake_panel_exact_sequence(self) -> None:
        events = parse_scenario(CITY.read_text(encoding="utf-8"))
        expected_states = list(replay_scenario(events))
        expected_events = list(events)
        # Direct timeline path verifies the same exact fixture sequence.
        timeline = Timeline(events)
        timeline_events = timeline.tick(0)
        timeline_events += timeline.tick(events[-1].t_ms)
        self.assertEqual(list(timeline_events), expected_events)
        self.assertEqual(compute_metrics(events).duration_ms, 12000)

        clock = FakeClock()
        panel = FakePanel()
        guest = FakeGuest()
        adapter = PanelAdapter(
            preview_events=events,
            clock=clock,
            guest=guest,
            on_preview=panel.receive_preview,
        )
        guest_state = adapter.send_guest("enter")
        adapter.preview_play()
        adapter.poll_preview()
        self.assertEqual(panel.preview_states, [expected_states[0]])
        for delta in (500, 1000, 2000, 1500, 1500, 1000, 1500, 1500, 1500):
            clock.advance(delta)
            adapter.poll_preview()
        self.assertEqual(panel.preview_states, expected_states)
        self.assertFalse(adapter.preview_cancelled)
        self.assertFalse(adapter.preview_playing)
        self.assertEqual(adapter.poll_preview(), ())
        self.assertEqual(adapter.guest_state, guest_state)

    def test_stop_and_restart_without_hardware(self) -> None:
        events = parse_scenario(CITY.read_text(encoding="utf-8"))
        expected = list(replay_scenario(events))
        clock = FakeClock()
        panel = FakePanel()
        guest = FakeGuest()
        adapter = PanelAdapter(preview_events=events, clock=clock, guest=guest, on_preview=panel.receive_preview)
        guest_state = adapter.send_guest("power")
        adapter.preview_play()
        adapter.poll_preview()  # t=0
        clock.advance(4000)
        adapter.poll_preview()  # t=500,1500,3500
        self.assertEqual(
            panel.preview_states,
            [VehicleState(False, 0, 0), VehicleState(True, 0, 800), VehicleState(True, 30, 1800), VehicleState(True, 50, 2400)],
        )
        mid_state = adapter.preview_state
        adapter.cancel_preview()
        with mock.patch("time.sleep", side_effect=AssertionError("sleep called")):
            clock.advance(20_000)
            self.assertEqual(adapter.poll_preview(), ())
        self.assertEqual(adapter.preview_state, mid_state)
        self.assertEqual(adapter.guest_state, guest_state)
        self.assertEqual(guest.sent, ["power"])
        self.assertEqual(guest.closed, 0)
        # Restart from beginning and verify the complete exact sequence again.
        panel.preview_states.clear()
        adapter.preview_restart()
        adapter.preview_play()
        adapter.poll_preview()
        clock.advance(12_000)
        adapter.poll_preview()
        self.assertEqual(panel.preview_states, expected)
        self.assertEqual(adapter.preview_state, expected[-1])
        self.assertEqual(adapter.guest_state, guest_state)
        self.assertEqual(guest.sent, ["power"])
        self.assertEqual(guest.closed, 0)


if __name__ == "__main__":
    unittest.main()
