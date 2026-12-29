from __future__ import annotations

from fractions import Fraction
import unittest
from pathlib import Path

from simulation.vehicle.model import State
from simulation.vehicle.scenario import ScenarioEvent, parse_scenario, replay_scenario
from simulation.vehicle.timeline import Timeline

FIXTURE = Path("tests/fixtures/scenario_idle_acceleration_stop.json")
ADDITIONAL_FIXTURES = {
    "city": (
        Path("tests/fixtures/scenario_city.json"),
        12_000,
        State(True, 0, 800),
    ),
    "stop_and_go": (
        Path("tests/fixtures/scenario_stop_and_go.json"),
        6_000,
        State(True, 0, 800),
    ),
    "stationary": (
        Path("tests/fixtures/scenario_stationary.json"),
        5_000,
        State(True, 0, 800),
    ),
}


def _events() -> tuple[ScenarioEvent, ...]:
    return parse_scenario(FIXTURE.read_text(encoding="utf-8"))


class TimelineTests(unittest.TestCase):
    def test_tick_zero_emits_t0_once_and_repeated_ticks_do_not_duplicate(self) -> None:
        timeline = Timeline(_events())
        first = timeline.tick(0)
        self.assertEqual(first, (ScenarioEvent(0, State(False, 0, 0)),))
        self.assertEqual(timeline.now_ms, 0)
        self.assertEqual(timeline.tick(0), ())
        self.assertEqual(timeline.tick(0), ())
        self.assertEqual(timeline.pending_count, 6)

    def test_repeated_small_ticks_emit_each_event_once(self) -> None:
        timeline = Timeline(_events())
        emitted: list[ScenarioEvent] = []
        emitted.extend(timeline.tick(0))
        emitted.extend(timeline.tick(99))
        self.assertEqual(timeline.now_ms, 99)
        self.assertEqual(emitted, [ScenarioEvent(0, State(False, 0, 0))])
        emitted.extend(timeline.tick(1))
        self.assertEqual(timeline.now_ms, 100)
        self.assertEqual(emitted[-1], ScenarioEvent(100, State(True, 0, 800)))
        emitted.extend(timeline.tick(400))
        self.assertEqual(emitted[-1], ScenarioEvent(500, State(True, 20, 1400)))
        emitted.extend(timeline.tick(100))
        emitted.extend(timeline.tick(100))
        emitted.extend(timeline.tick(100))
        emitted.extend(timeline.tick(100))
        emitted.extend(timeline.tick(100))
        self.assertEqual([event.t_ms for event in emitted], [0, 100, 500, 1000])
        self.assertEqual(timeline.now_ms, 1000)
        self.assertEqual(timeline.tick(0), ())

    def test_large_jump_emits_all_due_events_once(self) -> None:
        events = _events()
        timeline = Timeline(events)
        jumped = timeline.tick(10_000)
        self.assertEqual(jumped, events)
        self.assertEqual(timeline.now_ms, 10_000)
        self.assertEqual(timeline.pending_count, 0)
        self.assertEqual(timeline.tick(500), ())
        self.assertEqual(timeline.pending_count, 0)

    def test_split_ticks_equal_one_jump(self) -> None:
        events = _events()
        split = Timeline(events)
        collected: list[ScenarioEvent] = []
        for delta in (0, 100, 400, 500, 800, 800, 600, 50):
            collected.extend(split.tick(delta))
        single = Timeline(events)
        jumped = single.tick(sum((0, 100, 400, 500, 800, 800, 600, 50)))
        self.assertEqual(tuple(collected), jumped)
        self.assertEqual(split.now_ms, single.now_ms)
        self.assertEqual(split.now_ms, 3250)
        self.assertEqual(split.tick(0), ())

    def test_empty_timeline_and_invalid_tick_values(self) -> None:
        empty = Timeline(())
        self.assertEqual(empty.tick(0), ())
        self.assertEqual(empty.tick(250), ())
        self.assertEqual(empty.now_ms, 250)
        timeline = Timeline(_events())
        for bad in (-1, True, False, 1.5, "10", None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    timeline.tick(bad)  # type: ignore[arg-type]
        self.assertEqual(timeline.now_ms, 0)

    def test_constructor_rejects_invalid_event_order_and_types(self) -> None:
        with self.assertRaises(ValueError):
            Timeline([ScenarioEvent(10, State(True, 0, 800)), ScenarioEvent(10, State(True, 1, 900))])
        with self.assertRaises(ValueError):
            Timeline([ScenarioEvent(20, State(True, 0, 800)), ScenarioEvent(10, State(True, 1, 900))])
        with self.assertRaises(ValueError):
            Timeline([ScenarioEvent(True, State(True, 0, 800))])  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            Timeline([("bad", State(True, 0, 800))])  # type: ignore[list-item]

    def test_pause_resume_restart_and_stable_end_state_with_fake_clock(self) -> None:
        events = _events()

        class FakeClock:
            """Deterministic manual clock: no sleeps, explicit millisecond advances."""

            def __init__(self) -> None:
                self.now_ms = 0

            def advance_ms(self, delta_ms: int) -> int:
                self.now_ms += delta_ms
                return delta_ms

        clock = FakeClock()
        timeline = Timeline(events)
        self.assertFalse(timeline.paused)
        self.assertFalse(timeline.ended)
        self.assertIsNone(timeline.current_state)
        timeline.pause()
        self.assertTrue(timeline.paused)
        self.assertEqual(timeline.tick(clock.advance_ms(0)), ())
        self.assertEqual(timeline.tick(clock.advance_ms(500)), ())
        self.assertEqual(timeline.now_ms, 0)
        self.assertIsNone(timeline.current_state)
        timeline.pause()  # idempotent
        timeline.resume()
        self.assertFalse(timeline.paused)
        emitted = timeline.tick(clock.advance_ms(0))
        self.assertEqual(emitted, (events[0],))
        emitted += timeline.tick(clock.advance_ms(500))
        self.assertEqual([event.t_ms for event in emitted], [0, 100, 500])
        self.assertEqual(timeline.current_state, State(True, 20, 1400))
        # Jump past all remaining events; end state stays stable across ticks/pauses.
        end_events = timeline.tick(clock.advance_ms(10_000))
        self.assertEqual([event.t_ms for event in end_events], [1000, 1800, 2600, 3200])
        self.assertTrue(timeline.ended)
        self.assertEqual(timeline.current_state, State(False, 0, 0))
        self.assertEqual(timeline.tick(1), ())
        timeline.pause()
        timeline.resume()
        self.assertEqual(timeline.tick(1000), ())
        self.assertEqual(timeline.current_state, State(False, 0, 0))
        self.assertTrue(timeline.ended)
        # Restart resets playhead, cursor, pause and emitted state.
        timeline.pause()
        timeline.restart()
        self.assertEqual(timeline.now_ms, 0)
        self.assertEqual(timeline.next_index, 0)
        self.assertFalse(timeline.paused)
        self.assertFalse(timeline.ended)
        self.assertIsNone(timeline.current_state)
        first_again = timeline.tick(0)
        self.assertEqual(first_again, (events[0],))
        self.assertEqual(timeline.current_state, State(False, 0, 0))
        # Empty timeline is ended immediately and has no current state.
        empty = Timeline(())
        self.assertTrue(empty.ended)
        self.assertIsNone(empty.current_state)
        self.assertEqual(empty.tick(10), ())

    def test_rates_fractional_carry_and_split_tick_equivalence(self) -> None:
        events = (
            ScenarioEvent(0, State(False, 0, 0)),
            ScenarioEvent(1, State(True, 0, 800)),
            ScenarioEvent(3, State(True, 10, 1200)),
            ScenarioEvent(10, State(True, 20, 1600)),
        )
        for rate in (0.5, 1, 2, 4):
            with self.subTest(rate=rate):
                split = Timeline(events)
                split.set_rate(rate)
                self.assertEqual(split.rate, rate)
                emitted: list[ScenarioEvent] = []
                segments = (1, 1, 2, 3, 2, 1)
                for delta in segments:
                    emitted.extend(split.tick(delta))
                single = Timeline(events)
                single.set_rate(rate)
                jumped = single.tick(sum(segments))
                self.assertEqual(tuple(emitted), jumped)
                self.assertEqual(split.now_ms, single.now_ms)
                self.assertEqual(split.fractional_carry, single.fractional_carry)
                self.assertEqual(split.current_state, single.current_state)
                self.assertEqual(split.ended, single.ended)
        # Explicit fractional carry at 0.5x: 1 real ms -> 0.5 timeline ms.
        half = Timeline(events)
        half.set_rate(0.5)
        self.assertEqual(half.tick(1), (events[0],))
        self.assertEqual(half.now_ms, 0)
        self.assertEqual(half.fractional_carry, Fraction(1, 2))
        self.assertEqual(half.tick(1), (events[1],))
        self.assertEqual(half.now_ms, 1)
        self.assertEqual(half.fractional_carry, Fraction(0))
        self.assertEqual(half.tick(4), (events[2],))
        self.assertEqual(half.now_ms, 3)
        # Pause does not accumulate rate fractions; restart clears the carry.
        paused = Timeline(events)
        paused.set_rate(0.5)
        paused.tick(1)
        self.assertEqual(paused.fractional_carry, Fraction(1, 2))
        paused.pause()
        self.assertEqual(paused.tick(1), ())
        self.assertEqual(paused.fractional_carry, Fraction(1, 2))
        paused.resume()
        self.assertEqual(paused.tick(1), (events[1],))
        self.assertEqual(paused.now_ms, 1)
        paused.tick(1)
        self.assertEqual(paused.fractional_carry, Fraction(1, 2))
        paused.restart()
        self.assertEqual(paused.fractional_carry, Fraction(0))
        self.assertEqual(paused.rate, Fraction(1, 2))

    def test_invalid_rates_rejected(self) -> None:
        timeline = Timeline(_events())
        for bad in (0, -1, 0.25, 0.5 + 0.1, 3, 8, True, False, "2", None, float("nan"), float("inf")):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    timeline.set_rate(bad)  # type: ignore[arg-type]
        self.assertEqual(timeline.rate, 1)

    def test_seek_and_step_boundaries(self) -> None:
        events = (
            ScenarioEvent(100, State(True, 0, 800)),
            ScenarioEvent(200, State(True, 20, 1400)),
            ScenarioEvent(300, State(False, 0, 0)),
        )
        timeline = Timeline(events)
        self.assertIsNone(timeline.seek(0))
        self.assertEqual(timeline.now_ms, 0)
        self.assertEqual(timeline.next_index, 0)
        self.assertFalse(timeline.ended)
        self.assertEqual(timeline.tick(0), ())
        self.assertEqual(timeline.step(), events[0])
        self.assertEqual(timeline.now_ms, 100)
        self.assertEqual(timeline.current_state, events[0].state)
        # Seek between events restores the prior state and positions the cursor.
        self.assertEqual(timeline.seek(150), events[0].state)
        self.assertEqual(timeline.now_ms, 150)
        self.assertEqual(timeline.next_index, 1)
        self.assertFalse(timeline.ended)
        self.assertEqual(timeline.tick(50), (events[1],))
        # End boundary seek and step return the stable final state / None.
        self.assertEqual(timeline.seek(300), events[2].state)
        self.assertTrue(timeline.ended)
        self.assertIsNone(timeline.step())
        self.assertEqual(timeline.seek(10_000), events[2].state)
        self.assertEqual(timeline.now_ms, 10_000)
        self.assertTrue(timeline.ended)
        self.assertIsNone(timeline.step())
        # Backward seek re-exposes future events without re-emitting past ones.
        self.assertIsNone(timeline.seek(50))
        self.assertFalse(timeline.ended)
        self.assertEqual(timeline.next_index, 0)
        self.assertEqual(timeline.tick(50), (events[0],))
        self.assertEqual(timeline.now_ms, 100)
        # Seek preserves pause and clears fractional rate carry.
        timeline.set_rate(0.5)
        timeline.tick(1)
        self.assertNotEqual(timeline.fractional_carry, 0)
        timeline.pause()
        self.assertEqual(timeline.seek(200), events[1].state)
        self.assertTrue(timeline.paused)
        self.assertEqual(timeline.fractional_carry, 0)
        self.assertEqual(timeline.tick(1000), ())
        timeline.resume()
        self.assertEqual(timeline.step(), events[2])
        self.assertTrue(timeline.ended)
        # Invalid seeks are rejected before mutation.
        fresh = Timeline(events)
        for bad in (-1, True, False, 1.0, "100", None):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    fresh.seek(bad)  # type: ignore[arg-type]
        self.assertEqual(fresh.now_ms, 0)
        self.assertEqual(fresh.next_index, 0)

    def test_city_stop_and_go_and_stationary_fixtures(self) -> None:
        for name, (path, duration_ms, final_state) in ADDITIONAL_FIXTURES.items():
            with self.subTest(fixture=name):
                events = parse_scenario(path.read_text(encoding="utf-8"))
                self.assertGreater(len(events), 0)
                self.assertEqual(events[0].t_ms, 0)
                self.assertEqual(events[-1].t_ms, duration_ms)
                self.assertEqual(events[-1].t_ms - events[0].t_ms, duration_ms)
                self.assertEqual(events[-1].state, final_state)
                timeline = Timeline(events)
                emitted = timeline.tick(duration_ms)
                self.assertEqual(emitted, events)
                self.assertEqual(timeline.now_ms, duration_ms)
                self.assertEqual(timeline.current_state, final_state)
                self.assertTrue(timeline.ended)
                self.assertEqual(timeline.tick(1), ())
                self.assertEqual(timeline.current_state, final_state)
                self.assertEqual(replay_scenario(events)[-1], final_state)
        stationary = parse_scenario(
            ADDITIONAL_FIXTURES["stationary"][0].read_text(encoding="utf-8")
        )
        self.assertTrue(all(event.state.speed_kmh == 0 for event in stationary))
        stop_and_go = parse_scenario(
            ADDITIONAL_FIXTURES["stop_and_go"][0].read_text(encoding="utf-8")
        )
        self.assertGreater(max(event.state.speed_kmh for event in stop_and_go), 0)
        self.assertEqual(stop_and_go[-1].state.speed_kmh, 0)
        city = parse_scenario(ADDITIONAL_FIXTURES["city"][0].read_text(encoding="utf-8"))
        self.assertGreater(max(event.state.speed_kmh for event in city), 0)
        self.assertEqual(city[-1].state.speed_kmh, 0)


if __name__ == "__main__":
    unittest.main()
