from __future__ import annotations

import inspect
import unittest
from pathlib import Path

from emulator import panel
from emulator.panel import PanelAdapter, PreviewUiController, State as PanelState
from simulation.vehicle.model import State as VehicleState
from simulation.vehicle.scenario import parse_scenario

FIXTURE = Path("tests/fixtures/scenario_idle_acceleration_stop.json")


class FakeClock:
    def __init__(self) -> None:
        self.now_ms = 0

    def __call__(self) -> int:
        return self.now_ms

    def advance(self, delta: int) -> None:
        self.now_ms += delta


class FakeScheduler:
    def __init__(self, clock: FakeClock) -> None:
        self.clock = clock
        self.pending: dict[int, tuple[int, object]] = {}
        self.cancelled: list[int] = []
        self._next_id = 1
        self.fired = 0

    def after(self, delay_ms: int, callback):
        timer_id = self._next_id
        self._next_id += 1
        if delay_ms < 0:
            raise ValueError("negative delay")
        self.pending[timer_id] = (self.clock.now_ms + delay_ms, callback)
        return timer_id

    def after_cancel(self, timer_id: int) -> None:
        self.cancelled.append(timer_id)
        self.pending.pop(timer_id, None)

    def advance(self, delta_ms: int) -> int:
        target = self.clock.now_ms + delta_ms
        fired = 0
        while True:
            due = [
                (when, timer_id)
                for timer_id, (when, _) in self.pending.items()
                if when <= target
            ]
            if not due:
                break
            when, timer_id = min(due)
            callback = self.pending.pop(timer_id)[1]
            self.clock.now_ms = when
            fired += 1
            self.fired += 1
            callback()  # type: ignore[operator]
        self.clock.now_ms = target
        return fired


class FakeGuest:
    def __init__(self) -> None:
        self.sent: list[str] = []
        self.closed = 0
        self.state = PanelState(0, 0, 0, 0, 5, 1, 0, 800, 0)

    def send(self, key: str) -> None:
        self.sent.append(key)

    def next_state(self, timeout: float = 60) -> PanelState:
        return self.state

    def close(self) -> None:
        self.closed += 1


class PreviewControlTests(unittest.TestCase):
    def _setup(self, with_guest: bool = False):
        events = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        clock = FakeClock()
        scheduler = FakeScheduler(clock)
        guest = FakeGuest() if with_guest else None
        adapter = PanelAdapter(preview_events=events, clock=clock, guest=guest)
        updates = []
        controller = PreviewUiController(
            adapter,
            scheduler,
            lambda: updates.append((adapter.preview_state, adapter.preview_now_ms)),
        )
        return events, clock, scheduler, adapter, controller, updates, guest

    def test_single_timer_controls_and_correct_final_state(self) -> None:
        events, clock, scheduler, adapter, controller, updates, guest = self._setup()
        controller.play()
        self.assertEqual(len(scheduler.pending), 1)
        first_timer = next(iter(scheduler.pending))
        controller.play()  # repeated play must not create a duplicate timer
        controller.play()
        self.assertEqual(list(scheduler.pending), [first_timer])

        scheduler.advance(250)
        self.assertEqual(len(scheduler.pending), 1)
        self.assertEqual(adapter.preview_now_ms, 250)
        self.assertEqual(adapter.preview_state, events[1].state)

        controller.pause()
        self.assertEqual(scheduler.pending, {})
        self.assertFalse(adapter.preview_playing)
        paused_state = adapter.preview_state
        paused_ms = adapter.preview_now_ms
        update_count = len(updates)
        clock.advance(1000)
        scheduler.advance(100)
        self.assertEqual(len(updates), update_count)
        self.assertEqual(adapter.preview_state, paused_state)
        self.assertEqual(adapter.preview_now_ms, paused_ms)
        self.assertEqual(scheduler.fired, 5)

        controller.play()
        self.assertEqual(len(scheduler.pending), 1)
        controller.set_rate(2)
        self.assertEqual(adapter._preview.rate, 2)
        self.assertEqual(len(scheduler.pending), 1)
        located = controller.seek(1000)
        self.assertIsNone(located)
        self.assertEqual(adapter.preview_state, VehicleState(True, 50, 2400))
        self.assertEqual(len(scheduler.pending), 1)
        controller.restart()
        self.assertIsNone(adapter.preview_state)
        self.assertEqual(adapter.preview_now_ms, 0)
        self.assertEqual(len(scheduler.pending), 1)
        self.assertTrue(adapter.preview_playing)

        # Advance well past the end: playback stops and final state is stable.
        scheduler.advance(5000)
        self.assertFalse(adapter.preview_playing)
        self.assertTrue(adapter.preview_ended)
        self.assertEqual(adapter.preview_state, events[-1].state)
        self.assertGreaterEqual(adapter.preview_now_ms, events[-1].t_ms)
        self.assertEqual(scheduler.pending, {})
        final_state = adapter.preview_state
        scheduler.advance(1000)
        self.assertEqual(adapter.preview_state, final_state)
        self.assertEqual(scheduler.pending, {})
        self.assertIsNone(guest)
        self.assertIsInstance(updates[-1][0], VehicleState)

    def test_window_close_cancels_timer_and_guest_stays_independent(self) -> None:
        events, clock, scheduler, adapter, controller, updates, guest = self._setup(with_guest=True)
        guest_state = adapter.send_guest("enter")
        self.assertEqual(guest.sent, ["enter"])
        controller.play()
        self.assertEqual(len(scheduler.pending), 1)
        timer_id = next(iter(scheduler.pending))
        controller.close()
        self.assertTrue(controller.closed)
        self.assertEqual(scheduler.pending, {})
        self.assertIn(timer_id, scheduler.cancelled)
        self.assertTrue(adapter.preview_cancelled)
        self.assertFalse(adapter.preview_playing)
        frozen = adapter.preview_state
        update_count = len(updates)
        clock.advance(2000)
        scheduler.advance(1000)
        self.assertEqual(scheduler.pending, {})
        self.assertEqual(len(updates), update_count)
        self.assertEqual(adapter.preview_state, frozen)
        self.assertEqual(adapter.guest_state, guest_state)
        self.assertEqual(guest.sent, ["enter"])
        controller.close()  # idempotent
        self.assertEqual(scheduler.pending, {})
        controller.play()  # closed UI must not restart a timer
        self.assertEqual(scheduler.pending, {})

    def test_unconfigured_preview_controls_are_noops(self) -> None:
        clock = FakeClock()
        scheduler = FakeScheduler(clock)
        adapter = PanelAdapter()
        calls = []
        controller = PreviewUiController(adapter, scheduler, lambda: calls.append(1))
        controller.play()
        controller.pause()
        controller.restart()
        controller.seek(100)
        controller.set_rate(2)
        controller.cancel()
        controller.close()
        self.assertEqual(scheduler.pending, {})
        self.assertEqual(calls, [1, 1])  # cancel and close update only
        self.assertFalse(adapter.preview_configured)

    def test_tk_controls_use_controller_and_window_close_handler(self) -> None:
        source = inspect.getsource(panel.display)
        for token in (
            "PreviewUiController(adapter, root, update_preview_strip",
            "preview_ui.play",
            "preview_ui.pause",
            "preview_ui.restart",
            "preview_ui.seek",
            "preview_ui.set_rate",
            "tk.Scale(",
            '"0.5x"',
            '"1x"',
            '"2x"',
            '"4x"',
            'root.protocol("WM_DELETE_WINDOW", on_close)',
            "preview_ui.close()",
            "control_state = \"normal\" if preview_enabled else \"disabled\"",
        ):
            self.assertIn(token, source)
        # Controller schedules through scheduler.after; Tk root is the scheduler.
        controller_source = inspect.getsource(PreviewUiController)
        self.assertIn("self.scheduler.after(", controller_source)
        self.assertIn("self.scheduler.after_cancel(", controller_source)
        self.assertIn('root.bind("<Control-q>", lambda event: on_close())', source)


if __name__ == "__main__":
    unittest.main()
