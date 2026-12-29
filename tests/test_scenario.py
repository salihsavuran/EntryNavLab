from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest import mock

from sdk.host import replay as host_replay
from simulation.vehicle.model import State
from simulation.vehicle.scenario import ScenarioEvent, parse_scenario, replay_scenario

FIXTURE = Path("tests/fixtures/scenario_idle_acceleration_stop.json")


def _text(records: object) -> str:
    return json.dumps(records)


class ScenarioTests(unittest.TestCase):
    def test_valid_fixture_parse(self) -> None:
        events = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(
            events,
            (
                ScenarioEvent(0, State(False, 0, 0)),
                ScenarioEvent(100, State(True, 0, 800)),
                ScenarioEvent(500, State(True, 20, 1400)),
                ScenarioEvent(1000, State(True, 50, 2400)),
                ScenarioEvent(1800, State(True, 30, 1600)),
                ScenarioEvent(2600, State(True, 0, 800)),
                ScenarioEvent(3200, State(False, 0, 0)),
            ),
        )
        self.assertEqual([event.t_ms for event in events], [0, 100, 500, 1000, 1800, 2600, 3200])
        self.assertTrue(all(isinstance(event.state, State) for event in events))

    def test_valid_replay_twice_deterministically(self) -> None:
        events = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        first = replay_scenario(events)
        second = replay_scenario(events)
        self.assertEqual(first, second)
        self.assertEqual(
            first,
            (
                State(False, 0, 0),
                State(True, 0, 800),
                State(True, 20, 1400),
                State(True, 50, 2400),
                State(True, 30, 1600),
                State(True, 0, 800),
                State(False, 0, 0),
            ),
        )
        # A second parse is also identical; replay performs no wall-clock waits.
        reparsed = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(parse_scenario(FIXTURE.read_text(encoding="utf-8")), reparsed)
        with mock.patch("time.sleep", side_effect=AssertionError("sleep called")):
            self.assertEqual(replay_scenario(reparsed), first)

    def test_integration_with_sdk_host(self) -> None:
        events = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        states = replay_scenario(events)
        rendered = host_replay(
            states,
            lambda state: f"{int(state.ignition)}|{state.speed_kmh}|{state.rpm}",
        )
        self.assertEqual(
            rendered,
            [
                "0|0|0",
                "1|0|800",
                "1|20|1400",
                "1|50|2400",
                "1|30|1600",
                "1|0|800",
                "0|0|0",
            ],
        )

    def test_malformed_input(self) -> None:
        cases = [
            ("{", "invalid scenario JSON"),
            ("[]", "must not be empty"),
            ("{}", "must be a JSON array"),
            ('"text"', "must be a JSON array"),
            ("null", "must be a JSON array"),
            (_text([None]), "record 0"),
            (_text([{}]), "record 0: missing"),
            (
                _text([{"t_ms": 0, "ignition": True, "speed_kmh": 0}]),
                "record 0: missing rpm",
            ),
            (
                _text([{"t_ms": 0, "ignition": True, "speed_kmh": 0, "rpm": 0, "extra": 1}]),
                "record 0: extra extra",
            ),
            (_text([1, {"t_ms": 0, "ignition": True, "speed_kmh": 0, "rpm": 0}]), "record 0"),
        ]
        for text, fragment in cases:
            with self.subTest(text=text):
                with self.assertRaises(ValueError) as raised:
                    parse_scenario(text)
                self.assertIn(fragment, str(raised.exception))

    def test_record_index_in_missing_and_extra_keys(self) -> None:
        records = [
            {"t_ms": 0, "ignition": True, "speed_kmh": 0, "rpm": 0},
            {"t_ms": 100, "ignition": True, "speed_kmh": 1, "rpm": 900},
            {"t_ms": 200, "ignition": True, "speed_kmh": 2},
        ]
        with self.assertRaises(ValueError) as raised:
            parse_scenario(_text(records))
        self.assertIn("record 2", str(raised.exception))
        records[1]["unexpected"] = 1
        with self.assertRaises(ValueError) as raised:
            parse_scenario(_text(records[:2]))
        self.assertIn("record 1", str(raised.exception))
        self.assertIn("extra unexpected", str(raised.exception))

    def test_type_errors_exclude_booleans_and_require_strict_types(self) -> None:
        valid = {"t_ms": 0, "ignition": True, "speed_kmh": 0, "rpm": 800}
        bad_values = [
            ("t_ms", True),
            ("t_ms", False),
            ("t_ms", 1.0),
            ("t_ms", "0"),
            ("t_ms", None),
            ("ignition", 1),
            ("ignition", 0),
            ("ignition", "true"),
            ("ignition", None),
            ("speed_kmh", True),
            ("speed_kmh", 1.0),
            ("speed_kmh", "20"),
            ("rpm", False),
            ("rpm", 800.5),
            ("rpm", []),
        ]
        for key, value in bad_values:
            with self.subTest(key=key, value=value):
                record = dict(valid)
                record[key] = value
                with self.assertRaises(ValueError) as raised:
                    parse_scenario(_text([record]))
                self.assertIn("record 0", str(raised.exception))
        # A type error in a later record reports that record's index.
        record = dict(valid)
        record["t_ms"] = 100
        bad = dict(valid, t_ms=200, ignition="yes")
        with self.assertRaises(ValueError) as raised:
            parse_scenario(_text([record, bad]))
        self.assertIn("record 1", str(raised.exception))

    def test_negative_values(self) -> None:
        base = {"t_ms": 0, "ignition": True, "speed_kmh": 0, "rpm": 0}
        for key in ("t_ms", "speed_kmh", "rpm"):
            with self.subTest(key=key):
                record = dict(base)
                record[key] = -1
                with self.assertRaises(ValueError) as raised:
                    parse_scenario(_text([record]))
                self.assertIn("record 0", str(raised.exception))
                self.assertIn(key, str(raised.exception))

    def test_time_ordering_must_be_strictly_increasing(self) -> None:
        first = {"t_ms": 100, "ignition": True, "speed_kmh": 0, "rpm": 800}
        for second_t in (100, 99):
            with self.subTest(second_t=second_t):
                second = {"t_ms": second_t, "ignition": True, "speed_kmh": 1, "rpm": 900}
                with self.assertRaises(ValueError) as raised:
                    parse_scenario(_text([first, second]))
                self.assertIn("record 1", str(raised.exception))
                self.assertIn("strictly increasing", str(raised.exception))
        # Non-zero starting timestamp is allowed and preserved.
        events = parse_scenario(_text([first]))
        self.assertEqual(events[0].t_ms, 100)

    def test_duplicate_json_keys_rejected_with_record_index(self) -> None:
        duplicate_text = (
            '[{"t_ms": 0, "ignition": true, "speed_kmh": 0, "rpm": 0}, '
            '{"t_ms": 100, "ignition": true, "speed_kmh": 10, '
            '"rpm": 900, "rpm": 950}]'
        )
        with self.assertRaises(ValueError) as raised:
            parse_scenario(duplicate_text)
        message = str(raised.exception)
        self.assertIn("record 1", message)
        self.assertIn("duplicate JSON key", message)
        self.assertIn("rpm", message)
        nested_duplicate = (
            '[{"t_ms": 0, "ignition": true, "speed_kmh": 0, '
            '"rpm": {"a": 1, "a": 2}}]'
        )
        with self.assertRaises(ValueError) as raised:
            parse_scenario(nested_duplicate)
        self.assertIn("record 0", str(raised.exception))
        self.assertIn("duplicate JSON key", str(raised.exception))
        # The valid fixture remains accepted unchanged.
        self.assertEqual(
            parse_scenario(FIXTURE.read_text(encoding="utf-8"))[0],
            ScenarioEvent(0, State(False, 0, 0)),
        )

    def test_replay_rejects_invalid_event_inputs(self) -> None:
        with self.assertRaises(ValueError) as raised:
            replay_scenario([("not", "an event")])  # type: ignore[list-item]
        self.assertIn("event 0", str(raised.exception))
        good = ScenarioEvent(10, State(True, 0, 800))
        with self.assertRaises(ValueError) as raised:
            replay_scenario([ScenarioEvent(20, State(True, 0, 800)), good])
        self.assertIn("event 1", str(raised.exception))

    def test_return_type_annotations_are_documented(self) -> None:
        self.assertEqual(parse_scenario.__annotations__["return"], "tuple[ScenarioEvent, ...]")
        self.assertEqual(replay_scenario.__annotations__["return"], "tuple[State, ...]")


if __name__ == "__main__":
    unittest.main()
