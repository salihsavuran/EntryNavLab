from __future__ import annotations

import json
import unittest
from pathlib import Path

from simulation.controller.events import ControllerEvent
from simulation.recording import (
    RECORDING_VERSION,
    Recording,
    decode_recording,
    encode_recording,
)
from simulation.vehicle.scenario import parse_scenario

FIXTURE = Path("tests/fixtures/scenario_idle_acceleration_stop.json")


class RecordingTests(unittest.TestCase):
    def _sample(self) -> Recording:
        vehicle = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        controller = (
            ControllerEvent(0, "menu"),
            ControllerEvent(100, "rotate", "right"),
            ControllerEvent(100, "select"),
            ControllerEvent(500, "steering", "volume_up", "press"),
            ControllerEvent(600, "steering", "volume_up", "release"),
        )
        return Recording(vehicle=vehicle, controller=controller)

    def test_round_trip_and_canonical_byte_equality(self) -> None:
        recording = self._sample()
        canonical = encode_recording(recording)
        self.assertIsInstance(canonical, bytes)
        self.assertTrue(canonical.startswith(b'{"controller":'))
        self.assertNotIn(b"\n", canonical)
        self.assertNotIn(b" ", canonical)
        decoded = decode_recording(canonical)
        self.assertEqual(decoded, recording)
        self.assertEqual(encode_recording(decoded), canonical)
        self.assertEqual(decode_recording(canonical.decode("ascii")), recording)
        # Re-encode is idempotent across repeated calls.
        self.assertEqual(encode_recording(recording), canonical)
        self.assertEqual(json.loads(canonical)["version"], RECORDING_VERSION)

    def test_empty_recording_round_trip(self) -> None:
        recording = Recording()
        data = encode_recording(recording)
        self.assertEqual(data, b'{"controller":[],"vehicle":[],"version":1}')
        self.assertEqual(decode_recording(data), recording)
        self.assertEqual(encode_recording(decode_recording(data)), data)

    def test_vehicle_only_and_controller_only(self) -> None:
        vehicle = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        for recording in (
            Recording(vehicle=vehicle),
            Recording(controller=(ControllerEvent(0, "back"),)),
        ):
            with self.subTest(recording=recording):
                data = encode_recording(recording)
                self.assertEqual(encode_recording(decode_recording(data)), data)

    def test_unknown_versions_and_malformed_inputs_rejected(self) -> None:
        valid = encode_recording(self._sample()).decode("ascii")
        for version in (0, 2, "1", True, None):
            with self.subTest(version=version):
                payload = json.dumps({"version": version, "vehicle": [], "controller": []})
                with self.assertRaises(ValueError):
                    decode_recording(payload)
        bad_inputs = [
            b"\xff",
            b"{",
            b"[]",
            b'{"version":1,"vehicle":[]}',
            b'{"version":1,"vehicle":[],"controller":[],"extra":0}',
            b'{"version":1,"vehicle":{},"controller":[]}',
            b'{"version":1,"vehicle":[],"controller":[{"t_ms":0,"action":"bad","value":null,"phase":null}]}',
            b'{"version":1,"vehicle":[],"controller":[{"t_ms":0,"action":"menu"}]}',
            b'{"version":1,"vehicle":[{"t_ms":0,"ignition":true,"speed_kmh":0,"rpm":0}],"controller":[{"t_ms":0,"action":"menu","value":"x","phase":null}]}',
        ]
        for data in bad_inputs:
            with self.subTest(data=data):
                with self.assertRaises(ValueError):
                    decode_recording(data)
        # Ensure the fixture-based valid document still decodes after edits.
        self.assertEqual(encode_recording(decode_recording(valid)).decode("ascii"), valid)

    def test_invalid_recording_and_controller_inputs_rejected(self) -> None:
        with self.assertRaises(ValueError):
            Recording(version=2)
        with self.assertRaises(ValueError):
            encode_recording("not-a-recording")  # type: ignore[arg-type]
        with self.assertRaises(ValueError):
            Recording(controller=[("bad",)])  # type: ignore[list-item]
        with self.assertRaises(ValueError):
            decode_recording(123)  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
