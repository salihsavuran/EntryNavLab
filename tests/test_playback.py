from __future__ import annotations

import unittest
from fractions import Fraction
from pathlib import Path
from unittest import mock

from sdk.playback import PlaybackController
from simulation.vehicle.model import State
from simulation.vehicle.scenario import parse_scenario

FIXTURE = Path("tests/fixtures/scenario_idle_acceleration_stop.json")


class FakeClock:
    def __init__(self, start: int = 0) -> None:
        self.now_ms = start

    def __call__(self) -> int:
        return self.now_ms

    def advance(self, delta_ms: int) -> None:
        self.now_ms += delta_ms


class PlaybackTests(unittest.TestCase):
    def setUp(self) -> None:
        self.events = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        self.clock = FakeClock()

    def test_play_pause_resume_headlessly(self) -> None:
        controller = PlaybackController(self.events, self.clock)
        self.assertFalse(controller.playing)
        self.assertTrue(controller.paused)
        self.assertEqual(controller.poll(), ())
        controller.play()
        self.assertTrue(controller.playing)
        self.assertEqual(controller.poll(), (self.events[0],))
        self.clock.advance(500)
        emitted = controller.poll()
        self.assertEqual(emitted, self.events[1:3])
        self.assertEqual(controller.now_ms, 500)
        controller.pause()
        self.assertFalse(controller.playing)
        self.clock.advance(5000)
        self.assertEqual(controller.poll(), ())
        self.assertEqual(controller.now_ms, 500)
        controller.resume()
        self.clock.advance(500)
        emitted = controller.poll()
        self.assertEqual([event.t_ms for event in emitted], [1000])
        self.assertEqual(controller.now_ms, 1000)
        # No sleeps are used by polling or transitions.
        with mock.patch("time.sleep", side_effect=AssertionError("sleep called")):
            self.clock.advance(3000)
            rest = controller.poll()
        self.assertEqual([event.t_ms for event in rest], [1800, 2600, 3200])
        self.assertTrue(controller.ended)
        self.assertFalse(controller.playing)
        self.assertEqual(controller.current_state, State(False, 0, 0))
        self.assertEqual(controller.poll(), ())
        self.assertEqual(controller.current_state, State(False, 0, 0))

    def test_restart_and_seek(self) -> None:
        controller = PlaybackController(self.events, self.clock)
        controller.play()
        controller.poll()
        self.clock.advance(500)
        controller.poll()
        self.assertEqual(controller.now_ms, 500)
        self.assertEqual(controller.current_state, State(True, 20, 1400))
        # Seek rebases the clock; no paused duration leak.
        clock_before = self.clock.now_ms
        controller.seek(1000)
        self.assertEqual(controller.now_ms, 1000)
        self.assertEqual(controller.current_state, State(True, 50, 2400))
        self.assertEqual(self.clock.now_ms, clock_before)
        self.clock.advance(800)
        self.assertEqual([event.t_ms for event in controller.poll()], [1800])
        self.assertEqual(controller.now_ms, 1800)
        # Restart resets timeline/state and emits t=0 again on next poll.
        controller.restart()
        self.assertEqual(controller.now_ms, 0)
        self.assertIsNone(controller.current_state)
        self.assertFalse(controller.ended)
        self.assertEqual(controller.poll(), (self.events[0],))
        self.clock.advance(100)
        self.assertEqual(controller.poll(), (self.events[1],))

    def test_speed_rates_and_fractional_carry(self) -> None:
        controller = PlaybackController(self.events, self.clock)
        self.assertEqual(controller.rate, 1)
        controller.play()
        controller.set_speed(2)
        self.assertEqual(controller.rate, 2)
        controller.poll()
        self.clock.advance(100)
        self.assertEqual([event.t_ms for event in controller.poll()], [100])
        self.assertEqual(controller.now_ms, 200)
        controller.restart()
        controller.set_speed(0.5)
        controller.play()
        controller.poll()
        self.clock.advance(1)
        self.assertEqual(controller.poll(), ())
        self.assertEqual(controller.now_ms, 0)
        self.assertEqual(controller.timeline.fractional_carry, Fraction(1, 2))
        self.clock.advance(199)
        self.assertEqual([event.t_ms for event in controller.poll()], [100])
        self.assertEqual(controller.now_ms, 100)
        for rate in (0.5, 1, 2, 4):
            with self.subTest(rate=rate):
                controller.restart()
                controller.set_speed(rate)
                self.assertEqual(controller.rate, rate)
                with self.assertRaises(ValueError):
                    controller.set_speed(3)

    def test_invalid_clock_and_backward_clock_rejected(self) -> None:
        with self.assertRaises(ValueError):
            PlaybackController(self.events, "not-clock")  # type: ignore[arg-type]
        bad_clock = FakeClock(-1)
        with self.assertRaises(ValueError):
            PlaybackController(self.events, bad_clock)
        bool_clock = lambda: True  # noqa: E731
        with self.assertRaises(ValueError):
            PlaybackController(self.events, bool_clock)
        clock = FakeClock(10)
        controller = PlaybackController(self.events, clock)
        controller.play()
        clock.now_ms = 5
        with self.assertRaises(ValueError):
            controller.poll()
        with self.assertRaises(ValueError):
            controller.seek(-1)
        self.assertEqual(controller.now_ms, 0)


if __name__ == "__main__":
    unittest.main()
