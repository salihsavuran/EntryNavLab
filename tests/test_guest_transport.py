from __future__ import annotations

import inspect
import unittest
from pathlib import Path

from emulator.panel import Guest, State as PanelState
from sdk.guest_transport import (
    SUPPORTED_SERIAL_KEYS,
    UnsupportedGuestOperation,
    validate_serial_key,
)


class FakeGuestTransport:
    """Fake supporting only the documented line-key guest protocol."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.closed = False
        self.states = iter(
            [
                PanelState(0, 0, 0, 0, 5, 1, 0, 800, 0),
                PanelState(0, 1, 0, 0, 5, 1, 0, 800, 0),
            ]
        )

    def send(self, key: str) -> None:
        validate_serial_key(key)
        self.sent.append(key)

    def next_state(self, timeout: float = 60) -> PanelState:
        if self.closed:
            raise RuntimeError("transport closed")
        return next(self.states)

    def close(self) -> None:
        self.closed = True

    def _reject(self, operation: str):
        raise UnsupportedGuestOperation(f"unsupported guest operation: {operation}")

    def set_speed(self, speed_kmh: int) -> None:
        self._reject("set_speed")

    def seek(self, t_ms: int) -> None:
        self._reject("seek")

    def pause(self) -> None:
        self._reject("pause")

    def resume(self) -> None:
        self._reject("resume")

    def restart(self) -> None:
        self._reject("restart")

    def volume(self, direction: str) -> None:
        self._reject("volume")

    def track(self, direction: str) -> None:
        self._reject("track")

    def steering(self, button: str, phase: str) -> None:
        self._reject("steering")

    def send_raw_frame(self, frame: bytes) -> None:
        self._reject("send_raw_frame")


class GuestTransportTests(unittest.TestCase):
    def test_supported_inputs_match_panel_guest_protocol(self) -> None:
        self.assertEqual(
            SUPPORTED_SERIAL_KEYS,
            frozenset({"left", "right", "enter", "back", "power", "tick", "quit"}),
        )
        for key in sorted(SUPPORTED_SERIAL_KEYS):
            self.assertEqual(validate_serial_key(key), key)
        for unsupported in ("menu", "rotate", "select", "speed", "", None, 1, "quit\n"):
            with self.subTest(unsupported=unsupported):
                with self.assertRaises(UnsupportedGuestOperation):
                    validate_serial_key(unsupported)  # type: ignore[arg-type]

    def test_fake_transport_accepts_only_supported_operations(self) -> None:
        transport = FakeGuestTransport()
        transport.send("left")
        transport.send("enter")
        self.assertEqual(transport.sent, ["left", "enter"])
        state = transport.next_state()
        self.assertEqual(state, PanelState(0, 0, 0, 0, 5, 1, 0, 800, 0))
        self.assertEqual(transport.next_state().page, 1)
        with self.assertRaises(StopIteration):
            transport.next_state()
        with self.assertRaises(UnsupportedGuestOperation):
            transport.send("seek")
        unsupported = [
            lambda: transport.set_speed(40),
            lambda: transport.seek(1000),
            lambda: transport.pause(),
            lambda: transport.resume(),
            lambda: transport.restart(),
            lambda: transport.volume("up"),
            lambda: transport.track("next"),
            lambda: transport.steering("volume_up", "press"),
            lambda: transport.send_raw_frame(b"\x01\x02"),
        ]
        for call in unsupported:
            with self.subTest(call=call):
                with self.assertRaises(UnsupportedGuestOperation):
                    call()
        transport.close()
        self.assertTrue(transport.closed)
        with self.assertRaises(RuntimeError):
            transport.next_state()

    def test_panel_guest_sends_only_newline_key_text(self) -> None:
        source = inspect.getsource(Guest.send)
        self.assertIn("self.process.stdin.write(key + ", source)
        self.assertIn('self.send("quit")', inspect.getsource(Guest.close))
        # Guest transport is a subprocess pipe, not sockets/network.
        guest_source = inspect.getsource(Guest)
        self.assertIn("subprocess.Popen", guest_source)
        self.assertNotIn("socket", guest_source)

    def test_runtime_probe_is_glibc_only_and_has_no_input_protocol(self) -> None:
        runtime = Path("emulator/guest/runtime.c").read_text(encoding="utf-8")
        self.assertIn("gnu_get_libc_version", runtime)
        self.assertIn("write(1, \"GLIBC \"", runtime)
        self.assertIn("_exit(0)", runtime)
        for protocol_term in ("read(", "STATE ", "key", "stdin", "frame"):
            with self.subTest(term=protocol_term):
                self.assertNotIn(protocol_term, runtime)


if __name__ == "__main__":
    unittest.main()
