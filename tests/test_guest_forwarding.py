from __future__ import annotations

import queue
import unittest
from collections import deque
from pathlib import Path

from emulator.panel import Guest, PanelAdapter
from sdk.forwarding import (
    ForwardingBusy,
    ForwardingDisconnected,
    ForwardingProtocolError,
    ForwardingTimeout,
    GuestForwarder,
)
from sdk.vehicle_input import VehicleInput
from simulation.vehicle.scenario import parse_scenario

FIXTURE = Path("tests/fixtures/scenario_idle_acceleration_stop.json")


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, delta: float) -> None:
        self.now += delta


class FakeStream:
    def __init__(self, clock: FakeClock, script=()) -> None:
        self.clock = clock
        self.script = deque(script)
        self.written: list[str] = []
        self.closed = 0
        self.on_write = None

    def write_line(self, line: str) -> None:
        if self.closed:
            raise BrokenPipeError("closed")
        self.written.append(line)
        if self.on_write is not None:
            self.on_write(line)

    def read_line(self, timeout_s: float) -> str:
        if self.closed:
            raise EOFError("closed")
        if not self.script:
            raise EOFError("eof")
        item = self.script.popleft()
        if item == "EOF":
            raise EOFError("eof")
        if isinstance(item, tuple) and item[0] == "delay":
            self.clock.advance(item[1])
            if item[2] == "timeout":
                raise TimeoutError("timed out")
            return item[3]
        if isinstance(item, tuple) and item[0] == "timeout":
            self.clock.advance(item[1])
            raise TimeoutError("timed out")
        return item

    def close(self) -> None:
        self.closed += 1
        self.script.clear()


class FakeForwarder:
    def __init__(self) -> None:
        self.sent: list[VehicleInput] = []

    def send(self, frame: VehicleInput):
        self.sent.append(frame)
        return f"ack-{len(self.sent)}"


class GuestForwardingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()

    def test_accepted_frame_reset_and_noise_handling(self) -> None:
        stream = FakeStream(
            self.clock,
            [
                "BOOT armv7l 6.1 2 1024",
                "GLIBC 2.36",
                "STATE 0 0 0 0 5 1 0 800 0",
                "VEH OK 100 1 30 1800",
                "STATE 0 0 0 0 5 1 30 1800 0",
                "VEH OK RESET",
                "STATE 0 0 0 0 5 1 30 1800 0",
            ],
        )
        forwarder = GuestForwarder(stream, timeout_s=1.0)
        response = forwarder.send(VehicleInput(100, 1, 30, 1800))
        self.assertTrue(response.accepted)
        self.assertEqual(response.ack, "VEH OK 100 1 30 1800")
        self.assertIsNone(response.error_code)
        self.assertEqual(response.state_fields, (0, 0, 0, 0, 5, 1, 30, 1800, 0))
        self.assertEqual(stream.written, ["VEH 1 100,1,30,1800"])
        self.assertFalse(forwarder.in_flight)
        reset = forwarder.send_reset()
        self.assertTrue(reset.accepted)
        self.assertEqual(reset.ack, "VEH OK RESET")
        self.assertEqual(reset.state_fields, (0, 0, 0, 0, 5, 1, 30, 1800, 0))
        self.assertEqual(stream.written[-1], "VEH 1 RESET")
        self.assertFalse(forwarder.closed)

    def test_timeout_is_bounded_closes_stream_and_discards_late_replies(self) -> None:
        stream = FakeStream(
            self.clock,
            [
                ("timeout", 5.0),
                "VEH OK 100 1 30 1800",
                "STATE 0 0 0 0 5 1 30 1800 0",
            ],
        )
        forwarder = GuestForwarder(stream, timeout_s=1.0, clock=self.clock)
        with self.assertRaises(ForwardingTimeout):
            forwarder.send(VehicleInput(100, 1, 30, 1800))
        self.assertEqual(stream.closed, 1)
        self.assertTrue(forwarder.closed)
        self.assertFalse(forwarder.in_flight)
        self.assertEqual(list(stream.script), [])  # late lines were discarded
        with self.assertRaises(ForwardingDisconnected):
            forwarder.send_reset()

    def test_eof_broken_pipe_and_write_errors_are_disconnect(self) -> None:
        stream = FakeStream(self.clock, ["EOF"])
        forwarder = GuestForwarder(stream, timeout_s=1.0, clock=self.clock)
        with self.assertRaises(ForwardingDisconnected):
            forwarder.send(VehicleInput(1, 1, 0, 0))
        self.assertTrue(forwarder.closed)
        self.assertEqual(stream.closed, 1)
        with self.assertRaises(ForwardingDisconnected):
            forwarder.send_reset()

        class BrokenWriteStream(FakeStream):
            def write_line(self, line: str) -> None:
                raise BrokenPipeError("pipe")

        broken = BrokenWriteStream(self.clock)
        forwarder2 = GuestForwarder(broken, timeout_s=1.0, clock=self.clock)
        with self.assertRaises(ForwardingDisconnected):
            forwarder2.send(VehicleInput(1, 1, 0, 0))
        self.assertTrue(forwarder2.closed)
        self.assertEqual(broken.closed, 1)

    def test_late_nonmatching_ack_is_discarded_not_misattributed(self) -> None:
        stream = FakeStream(
            self.clock,
            [
                "VEH OK 50 1 10 1000",
                "STATE 0 0 0 0 5 1 10 1000 0",
                "VEH OK 100 1 30 1800",
                "STATE 0 0 0 0 5 1 30 1800 0",
            ],
        )
        forwarder = GuestForwarder(stream, timeout_s=1.0, clock=self.clock)
        response = forwarder.send(VehicleInput(100, 1, 30, 1800))
        self.assertTrue(response.accepted)
        self.assertEqual(response.late_replies_discarded, 1)
        self.assertEqual(response.ack, "VEH OK 100 1 30 1800")
        self.assertEqual(response.state_fields, (0, 0, 0, 0, 5, 1, 30, 1800, 0))

    def test_guest_errors_are_explicit_and_protocol_errors_stop_safely(self) -> None:
        stream = FakeStream(
            self.clock,
            [
                "VEH ERROR bounds",
                "VEH OK 100 1 30 1800",
                "STATE 0 0 0 0 5 1 30 1800 0",
            ],
        )
        forwarder = GuestForwarder(stream, timeout_s=1.0, clock=self.clock)
        rejected = forwarder.send(VehicleInput(200, 1, 300, 1800))
        self.assertFalse(rejected.accepted)
        self.assertEqual(rejected.error_code, "bounds")
        self.assertEqual(rejected.ack, "VEH ERROR bounds")
        self.assertIsNone(rejected.state_fields)
        self.assertFalse(forwarder.closed)
        self.assertFalse(forwarder.in_flight)
        accepted = forwarder.send(VehicleInput(100, 1, 30, 1800))
        self.assertTrue(accepted.accepted)

        malformed = FakeStream(self.clock, ["VEH ERROR mystery"])
        forwarder2 = GuestForwarder(malformed, timeout_s=1.0, clock=self.clock)
        with self.assertRaises(ForwardingProtocolError):
            forwarder2.send(VehicleInput(1, 1, 0, 0))
        self.assertTrue(forwarder2.closed)

        bad_state = FakeStream(
            self.clock, ["VEH OK 100 1 30 1800", "STATE not-a-state"]
        )
        forwarder3 = GuestForwarder(bad_state, timeout_s=1.0, clock=self.clock)
        with self.assertRaises(ForwardingProtocolError):
            forwarder3.send(VehicleInput(100, 1, 30, 1800))
        self.assertTrue(forwarder3.closed)

    def test_one_in_flight_request_rejects_reentrant_forwarding(self) -> None:
        stream = FakeStream(
            self.clock,
            ["VEH OK 100 1 30 1800", "STATE 0 0 0 0 5 1 30 1800 0"],
        )
        forwarder = GuestForwarder(stream, timeout_s=1.0, clock=self.clock)
        busy: list[ForwardingBusy] = []

        def on_write(line: str) -> None:
            try:
                forwarder.send(VehicleInput(1, 1, 0, 0))
            except ForwardingBusy as exc:
                busy.append(exc)

        stream.on_write = on_write
        response = forwarder.send(VehicleInput(100, 1, 30, 1800))
        self.assertTrue(response.accepted)
        self.assertEqual(len(busy), 1)
        self.assertEqual(stream.written, ["VEH 1 100,1,30,1800"])
        self.assertFalse(forwarder.in_flight)

    def test_preview_is_local_by_default_and_forwarding_is_explicit_opt_in(self) -> None:
        events = parse_scenario(FIXTURE.read_text(encoding="utf-8"))
        clock = FakeClock()
        local = PanelAdapter(preview_events=events, clock=lambda: int(clock.now))
        self.assertFalse(local.forwarding_enabled)
        local.preview_play()
        emitted = local.poll_preview()
        self.assertEqual(emitted[0], events[0])
        self.assertEqual(local.forwarded_responses, [])

        clock.now = 0
        forwarder = FakeForwarder()
        opted_in = PanelAdapter(
            preview_events=events,
            clock=lambda: int(clock.now),
            forwarder=forwarder,
        )
        self.assertTrue(opted_in.forwarding_enabled)
        opted_in.preview_play()
        opted_in.poll_preview()
        clock.now = 500
        opted_in.poll_preview()
        self.assertEqual(
            forwarder.sent,
            [
                VehicleInput(0, 0, 0, 0),
                VehicleInput(100, 1, 0, 800),
                VehicleInput(500, 1, 20, 1400),
            ],
        )
        self.assertEqual(
            opted_in.forwarded_responses, ["ack-1", "ack-2", "ack-3"]
        )
        self.assertEqual(opted_in.preview_state, events[2].state)

    def test_guest_line_stream_adapter_methods(self) -> None:
        class FakeStdin:
            def __init__(self) -> None:
                self.lines: list[str] = []

            def write(self, text: str) -> None:
                self.lines.append(text)

            def flush(self) -> None:
                pass

        guest = Guest.__new__(Guest)
        guest.events = queue.Queue()
        guest.log = []
        guest.process = type("Proc", (), {"stdin": FakeStdin()})()
        guest.events.put("STATE 0 0 0 0 5 1 0 800 0")
        self.assertEqual(
            guest.read_line(0.1), "STATE 0 0 0 0 5 1 0 800 0"
        )
        self.assertEqual(guest.log[-1], "STATE 0 0 0 0 5 1 0 800 0")
        guest.write_line("VEH 1 100,1,30,1800")
        self.assertEqual(
            guest.process.stdin.lines[-1], "VEH 1 100,1,30,1800\n"
        )
        with self.assertRaises(ValueError):
            guest.write_line("bad\nline")
        with self.assertRaises(TimeoutError):
            guest.read_line(0.001)
        guest.events.put(None)
        with self.assertRaises(EOFError):
            guest.read_line(0.1)


if __name__ == "__main__":
    unittest.main()
