from __future__ import annotations

import unittest

from sdk.guest_transport import SUPPORTED_SERIAL_KEYS, UnsupportedGuestOperation
from sdk.vehicle_input import (
    VERSION,
    VehicleInput,
    VehicleInputError,
    VehicleInputSession,
    encode_reset,
    encode_vehicle_frame,
    format_vehicle_error,
    parse_vehicle_line,
)

VALID_LINE = "VEH 1 100,1,30,1800\n"


class VehicleInputProtocolTests(unittest.TestCase):
    def test_manual_keys_are_unchanged_and_vehicle_lines_are_separate(self) -> None:
        self.assertEqual(
            SUPPORTED_SERIAL_KEYS,
            frozenset({"left", "right", "enter", "back", "power", "tick", "quit"}),
        )
        with self.assertRaises(UnsupportedGuestOperation):
            from sdk.guest_transport import validate_serial_key

            validate_serial_key("VEH 1 100,1,30,1800")
        self.assertEqual(VERSION, 1)
        self.assertEqual(encode_vehicle_frame(VehicleInput(100, 1, 30, 1800)), VALID_LINE)
        self.assertEqual(encode_reset(), "VEH 1 RESET\n")

    def test_bounds_and_boundary_values(self) -> None:
        valid = [
            "VEH 1 0,0,0,0\n",
            "VEH 1 86400000,1,300,12000\n",
            "VEH 1 100,1,0,0\n",
            "VEH 1 100,0,0,0\n",
        ]
        for line in valid:
            with self.subTest(line=line):
                command = parse_vehicle_line(line)
                self.assertEqual(command.kind, "frame")
                self.assertIsNotNone(command.frame)
        bad_bounds = [
            "VEH 1 86400001,1,0,0\n",
            "VEH 1 100,2,0,0\n",
            "VEH 1 100,1,301,0\n",
            "VEH 1 100,1,0,12001\n",
            "VEH 1 100,1,999999999999999,0\n",
            "VEH 1 00000000001,1,0,0\n",
        ]
        for line in bad_bounds:
            with self.subTest(line=line):
                with self.assertRaises(VehicleInputError) as caught:
                    parse_vehicle_line(line)
                self.assertEqual(caught.exception.code, "bounds")

    def test_syntax_version_length_and_transition_rejections(self) -> None:
        cases = {
            "version": ["VEH 2 100,1,30,1800\n", "VEH 0 0,0,0,0\n", "VEH 2 RESET\n"],
            "syntax": [
                "",
                "VEH 1 100,1,30\n",
                "VEH 1 100,1,30,1800",
                "VEH 1 100,1,30,1800\r\n",
                "VEH 1 100,1,30,1800\n\n",
                "VEH 1 100,1,-1,1800\n",
                "VEH 1 a,1,30,1800\n",
                "VEH 1 100,1,30,1800,1\n",
                "VEH\n",
                "VEH 1 100,1,30,1800",
                "VEH 1 1" + "0" * 70 + ",1,0,0\n",
            ],
            "transition": ["VEH 1 100,0,1,0\n", "VEH 1 100,0,0,800\n"],
        }
        for code, lines in cases.items():
            for line in lines:
                with self.subTest(code=code, line=line[:24]):
                    with self.assertRaises(VehicleInputError) as caught:
                        parse_vehicle_line(line)
                    self.assertEqual(caught.exception.code, code)

    def test_session_timestamp_order_reset_and_atomic_rejection(self) -> None:
        session = VehicleInputSession()
        command, ack = session.submit("VEH 1 100,1,30,1800\n")
        self.assertEqual(command.kind, "frame")
        self.assertEqual(command.frame, VehicleInput(100, 1, 30, 1800))
        self.assertEqual(ack, "VEH OK 100 1 30 1800")
        self.assertEqual(session.last_t_ms, 100)

        for bad, code in [
            ("VEH 1 100,1,20,1400\n", "timestamp"),
            ("VEH 1 99,1,20,1400\n", "timestamp"),
            ("VEH 1 200,0,5,0\n", "transition"),
            ("VEH 1 200,1,301,0\n", "bounds"),
            ("VEH 1 200,1,0\n", "syntax"),
            ("VEH 7 200,1,0,0\n", "version"),
        ]:
            with self.subTest(bad=bad):
                with self.assertRaises(VehicleInputError) as caught:
                    session.submit(bad)
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(session.last_t_ms, 100)

        command, ack = session.submit("VEH 1 RESET\n")
        self.assertEqual(command.kind, "reset")
        self.assertIsNone(command.frame)
        self.assertEqual(ack, "VEH OK RESET")
        self.assertIsNone(session.last_t_ms)
        _, ack = session.submit("VEH 1 0,0,0,0\n")
        self.assertEqual(ack, "VEH OK 0 0 0 0")
        self.assertEqual(session.last_t_ms, 0)

        # Manual power remains unchanged and also resets timestamp baseline.
        session.manual_power()
        self.assertIsNone(session.last_t_ms)
        _, ack = session.submit("VEH 1 0,1,0,800\n")
        self.assertEqual(ack, "VEH OK 0 1 0 800")
        self.assertEqual(format_vehicle_error("bounds"), "VEH ERROR bounds")
        with self.assertRaises(ValueError):
            format_vehicle_error("other")


if __name__ == "__main__":
    unittest.main()
