from __future__ import annotations

import unittest
from pathlib import Path

from emulator.panel import PanelAdapter, PreviewUiController
from sdk.playback import PlaybackController
from simulation.vehicle.model import State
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
        self._next_id = 1

    def after(self, delay_ms: int, callback):
        timer_id = self._next_id
        self._next_id += 1
        self.pending[timer_id] = (self.clock.now_ms + delay_ms, callback)
        return timer_id

    def after_cancel(self, timer_id: int) -> None:
        self.pending.pop(timer_id, None)

    def advance(self, delta_ms: int) -> int:
        target = self.clock.now_ms + delta_ms
        fired = 0
        while True:
            due = [
                (when, timer_id)
                for timer_id, (when, _) in self.pending.items()
                if when <= target and when >= self.clock.now_ms
            ]
            if not due:
                break
            when, timer_id = min(due)
            callback = self.pending.pop(timer_id)[1]
            self.clock.now_ms = when
            fired += 1
            callback()  # type: ignore[operator]
        self.clock.now_ms = target
        return fired


class PlaybackRegressionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.events = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        self.clock = FakeClock()

    def test_repeated_play_preserves_elapsed_time_exactly_once(self) -> None:
        controller = PlaybackController(self.events, self.clock)
        controller.play()
        self.clock.advance(250)
        controller.play()
        controller.play()
        self.clock.advance(250)
        emitted = controller.poll()
        self.assertEqual([event.t_ms for event in emitted], [0, 100, 500])
        self.assertEqual(controller.now_ms, 500)
        self.assertEqual(controller.poll(), ())
        self.clock.advance(1500)
        emitted = controller.poll()
        self.assertEqual([event.t_ms for event in emitted], [1000, 1800])
        self.assertEqual(controller.now_ms, 2000)

    def test_pause_between_polls_preserves_playing_elapsed_and_discards_pause_gap(self) -> None:
        controller = PlaybackController(self.events, self.clock)
        controller.play()
        self.clock.advance(500)
        controller.pause()  # no poll before pause
        self.clock.advance(1000)
        emitted = controller.poll()
        self.assertEqual([event.t_ms for event in emitted], [0, 100, 500])
        self.assertEqual(controller.now_ms, 500)
        self.assertEqual(controller.poll(), ())
        self.clock.advance(500)
        self.assertEqual(controller.poll(), ())
        self.assertEqual(controller.now_ms, 500)
        controller.resume()
        self.clock.advance(500)
        emitted = controller.poll()
        self.assertEqual([event.t_ms for event in emitted], [1000])
        self.assertEqual(controller.now_ms, 1000)

    def test_rate_change_between_ticks_splits_old_and_new_rates_once(self) -> None:
        controller = PlaybackController(self.events, self.clock)
        controller.play()
        self.clock.advance(1000)
        controller.set_speed(2)
        self.clock.advance(500)
        emitted = controller.poll()
        self.assertEqual([event.t_ms for event in emitted], [0, 100, 500, 1000, 1800])
        self.assertEqual(controller.now_ms, 2000)
        self.assertEqual(controller.poll(), ())
        self.assertEqual(controller.rate, 2)

    def test_rate_change_while_paused_does_not_consume_time(self) -> None:
        controller = PlaybackController(self.events, self.clock)
        controller.play()
        self.clock.advance(100)
        controller.pause()
        self.clock.advance(1000)
        controller.set_speed(2)
        self.assertEqual(controller.poll(), (self.events[0], self.events[1]))
        self.assertEqual(controller.now_ms, 100)
        self.clock.advance(500)
        self.assertEqual(controller.poll(), ())
        controller.resume()
        self.clock.advance(250)
        emitted = controller.poll()
        self.assertEqual([event.t_ms for event in emitted], [500])
        self.assertEqual(controller.now_ms, 600)

    def test_seek_and_restart_clear_stale_queued_events_and_state(self) -> None:
        adapter = PanelAdapter(preview_events=self.events, clock=self.clock)
        adapter.preview_play()
        self.clock.advance(500)
        adapter.preview_pause()  # queues elapsed events at timeline 500
        self.assertIsNone(adapter.preview_state)
        state = adapter.preview_seek(1000)
        self.assertEqual(state, State(True, 50, 2400))
        self.assertEqual(adapter.preview_state, state)
        self.assertEqual(adapter.poll_preview(), ())
        self.assertEqual(adapter.preview_state, state)

        adapter.preview_play()
        self.assertEqual(
            [event.t_ms for event in adapter.poll_preview()], []
        )
        self.clock.advance(500)
        adapter.preview_pause()
        adapter.preview_restart()
        self.assertIsNone(adapter.preview_state)
        self.assertEqual(adapter.preview_now_ms, 0)
        self.assertEqual(adapter.poll_preview(), ())
        self.assertIsNone(adapter.preview_state)

    def test_ui_pause_between_polls_flushes_elapsed_and_keeps_single_timer_rule(self) -> None:
        scheduler = FakeScheduler(self.clock)
        adapter = PanelAdapter(preview_events=self.events, clock=self.clock)
        updates = []
        ui = PreviewUiController(
            adapter, scheduler, lambda: updates.append(adapter.preview_state)
        )
        ui.play()
        self.assertEqual(len(scheduler.pending), 1)
        self.clock.advance(500)  # timer is pending but has not run yet
        ui.pause()
        self.assertEqual(scheduler.pending, {})
        self.assertEqual(adapter.preview_now_ms, 500)
        self.assertEqual(adapter.preview_state, State(True, 20, 1400))
        self.assertFalse(adapter.preview_playing)
        count = len(updates)
        self.clock.advance(1000)
        scheduler.advance(100)
        self.assertEqual(len(updates), count)
        self.assertEqual(adapter.preview_now_ms, 500)

        ui.play()
        self.assertEqual(len(scheduler.pending), 1)
        self.clock.advance(500)
        ui.set_rate(2)
        self.assertEqual(adapter.preview_now_ms, 1000)
        self.assertEqual(adapter.preview_state, State(True, 50, 2400))
        self.assertEqual(len(scheduler.pending), 1)
        self.assertTrue(adapter.preview_playing)
        ui.close()
        self.assertEqual(scheduler.pending, {})

    def test_invalid_rate_between_ticks_preserves_elapsed_accounting(self) -> None:
        controller = PlaybackController(self.events, self.clock)
        controller.play()
        self.clock.advance(250)
        with self.assertRaises(ValueError):
            controller.set_speed(3)
        self.clock.advance(250)
        emitted = controller.poll()
        self.assertEqual([event.t_ms for event in emitted], [0, 100, 500])
        self.assertEqual(controller.now_ms, 500)


if __name__ == "__main__":
    unittest.main()
