from __future__ import annotations

import random
import unittest

from simulation.vehicle.randomized import (
    generate_malformed_json,
    generate_valid_json,
    malformed_kind,
    valid_records,
)
from simulation.vehicle.scenario import parse_scenario, replay_scenario
from simulation.vehicle.timeline import Timeline


class RandomizedScheduleTests(unittest.TestCase):
    def test_valid_schedules_are_seed_repeatable_and_parseable(self) -> None:
        for seed in (0, 1, 42, 12345):
            with self.subTest(seed=seed):
                first_text = generate_valid_json(seed, count=75)
                second_text = generate_valid_json(seed, count=75)
                self.assertEqual(first_text, second_text)
                self.assertEqual(valid_records(seed, count=75), valid_records(seed, count=75))
                events = parse_scenario(first_text)
                self.assertEqual(len(events), 75)
                self.assertEqual(len({event.t_ms for event in events}), 75)
                self.assertTrue(all(a.t_ms < b.t_ms for a, b in zip(events, events[1:])))
                # Different seeds produce a different schedule.
                self.assertNotEqual(first_text, generate_valid_json(seed + 1, count=75))
                # Two replays are identical and complete.
                self.assertEqual(replay_scenario(events), replay_scenario(events))
                self.assertEqual(len(replay_scenario(events)), 75)

    def test_no_lost_or_repeated_events_across_tick_patterns(self) -> None:
        for seed in (7, 99, 2026):
            with self.subTest(seed=seed):
                events = parse_scenario(generate_valid_json(seed, count=120))
                timeline = Timeline(events)
                rng = random.Random(seed)
                emitted = []
                emitted.extend(timeline.tick(0))
                remaining = events[-1].t_ms
                while timeline.now_ms < remaining:
                    step = min(rng.randrange(1, 400), remaining - timeline.now_ms)
                    emitted.extend(timeline.tick(step))
                self.assertEqual(tuple(emitted), events)
                self.assertEqual(len({event.t_ms for event in emitted}), len(events))
                self.assertEqual(timeline.tick(0), ())
                # A single large jump emits the same complete sequence.
                jump = Timeline(events)
                self.assertEqual(jump.tick(events[-1].t_ms + 100), events)

    def test_malformed_schedules_are_seed_repeatable_and_rejected(self) -> None:
        seen_kinds = set()
        for seed in range(30):
            with self.subTest(seed=seed):
                first = generate_malformed_json(seed)
                second = generate_malformed_json(seed)
                self.assertEqual(first, second)
                kind = malformed_kind(seed)
                seen_kinds.add(kind)
                with self.assertRaises(ValueError) as first_error:
                    parse_scenario(first)
                with self.assertRaises(ValueError) as second_error:
                    parse_scenario(second)
                self.assertEqual(str(first_error.exception), str(second_error.exception))
                if kind not in (0, 1, 8):
                    self.assertIn("record", str(first_error.exception))
        self.assertEqual(seen_kinds, set(range(10)))

    def test_generator_argument_validation(self) -> None:
        for bad_seed in (True, 1.5, "1", None):
            with self.subTest(seed=bad_seed):
                with self.assertRaises(ValueError):
                    valid_records(bad_seed)  # type: ignore[arg-type]
                with self.assertRaises(ValueError):
                    generate_malformed_json(bad_seed)  # type: ignore[arg-type]
        for bad_count in (0, -1, True, 1.5, "1", None):
            with self.subTest(count=bad_count):
                with self.assertRaises(ValueError):
                    valid_records(1, bad_count)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
