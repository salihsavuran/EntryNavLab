"""Explicit opt-in vehicle-input forwarding to a host line transport.

Preview playback remains local unless a caller constructs a
``GuestForwarder`` (and optionally supplies it to ``PanelAdapter``).  Only one
request may be in flight; waits are bounded by ``timeout_s``; EOF/disconnect,
late non-matching replies and explicit guest errors are handled without
misattributing a reply to a new request.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Callable, Protocol

from sdk.vehicle_input import (
    ERROR_CODES,
    VehicleCommand,
    VehicleInput,
    encode_reset,
    encode_vehicle_frame,
)


class ForwardingError(RuntimeError):
    """Base class for opt-in guest forwarding failures."""


class ForwardingBusy(ForwardingError):
    """Raised when a second request is attempted while one is in flight."""


class ForwardingTimeout(ForwardingError):
    """Raised when the guest does not answer within the bounded timeout."""


class ForwardingDisconnected(ForwardingError):
    """Raised on EOF, closed stream or broken pipe/disconnect."""


class ForwardingProtocolError(ForwardingError):
    """Raised for malformed or unknown guest acknowledgement/state lines."""


class LineStream(Protocol):
    """Line-oriented stream used by ``GuestForwarder``.

    ``write_line`` writes one logical line (the stream adds the newline).
    ``read_line`` returns one line without its newline, raises ``TimeoutError``
    when ``timeout_s`` elapses, and raises ``EOFError`` on end-of-stream.
    ``close`` is idempotent.
    """

    def write_line(self, line: str) -> None: ...

    def read_line(self, timeout_s: float) -> str: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class ForwardingResponse:
    accepted: bool
    ack: str
    error_code: str | None
    state_line: str | None
    state_fields: tuple[int, ...] | None
    late_replies_discarded: int = 0


def _state_fields(line: str) -> tuple[int, ...] | None:
    if not line.startswith("STATE "):
        return None
    parts = line.split()
    if len(parts) != 10:
        return None
    try:
        values = tuple(int(part) for part in parts[1:])
    except ValueError:
        return None
    if any(value < 0 for value in values):
        return None
    return values


class GuestForwarder:
    """Synchronous one-request-at-a-time forwarder with bounded waits."""

    def __init__(
        self,
        stream: LineStream,
        *,
        timeout_s: float = 3.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)):
            raise ValueError("timeout_s must be a positive number")
        if timeout_s <= 0 or timeout_s != timeout_s or timeout_s == float("inf"):
            raise ValueError("timeout_s must be a positive finite number")
        if not callable(clock):
            raise ValueError("clock must be callable")
        self.stream = stream
        self.timeout_s = float(timeout_s)
        self._clock = clock
        self._in_flight = False
        self._closed = False

    @property
    def in_flight(self) -> bool:
        return self._in_flight

    @property
    def closed(self) -> bool:
        return self._closed

    def _disconnect(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                self.stream.close()
            except Exception:
                pass

    def _read_line(self, deadline: float) -> str:
        remaining = deadline - self._clock()
        if remaining <= 0:
            raise ForwardingTimeout("guest reply timed out")
        try:
            line = self.stream.read_line(remaining)
        except TimeoutError as exc:
            raise ForwardingTimeout("guest reply timed out") from exc
        except (EOFError, BrokenPipeError, ConnectionError, OSError) as exc:
            self._disconnect()
            raise ForwardingDisconnected("guest stream disconnected") from exc
        if not isinstance(line, str):
            raise ForwardingProtocolError("guest line is not text")
        return line.strip("\r\n")

    def _wait_for_ack(
        self,
        expected_ack: str,
        deadline: float,
        *,
        late_replies_discarded: int,
    ) -> ForwardingResponse:
        while True:
            line = self._read_line(deadline)
            if line.startswith("VEH ERROR "):
                code = line[len("VEH ERROR "):]
                if code not in ERROR_CODES:
                    self._disconnect()
                    raise ForwardingProtocolError(f"unknown guest error code: {code!r}")
                return ForwardingResponse(
                    accepted=False,
                    ack=line,
                    error_code=code,
                    state_line=None,
                    state_fields=None,
                    late_replies_discarded=late_replies_discarded,
                )
            if line.startswith("VEH OK "):
                if line == expected_ack:
                    state_line, state_fields = self._wait_for_state(
                        deadline, late_replies_discarded
                    )
                    return ForwardingResponse(
                        accepted=True,
                        ack=line,
                        error_code=None,
                        state_line=state_line,
                        state_fields=state_fields,
                        late_replies_discarded=late_replies_discarded,
                    )
                # A reply for a different/previous request: discard and wait
                # for the acknowledgement matching this request.
                late_replies_discarded += 1
                continue
            # Ignore boot/log/STATE/manual lines while waiting for the ack.

    def _wait_for_state(
        self, deadline: float, late_replies_discarded: int
    ) -> tuple[str, tuple[int, ...]]:
        while True:
            line = self._read_line(deadline)
            if line.startswith("STATE "):
                fields = _state_fields(line)
                if fields is None:
                    self._disconnect()
                    raise ForwardingProtocolError(f"malformed STATE line: {line!r}")
                return line, fields
            if line.startswith("VEH "):
                self._disconnect()
                raise ForwardingProtocolError(f"unexpected vehicle line after ack: {line!r}")
            # Ignore unrelated boot/log/diagnostic lines.

    def _forward_command(self, command: VehicleCommand, encoded: str) -> ForwardingResponse:
        if self._closed:
            raise ForwardingDisconnected("guest forwarder is disconnected")
        if self._in_flight:
            raise ForwardingBusy("a vehicle request is already in flight")
        line = encoded[:-1] if encoded.endswith("\n") else encoded
        if "\n" in line or "\r" in line:
            raise ValueError("forwarded line must be a single logical line")
        if command.kind == "frame":
            frame = command.frame
            if frame is None:
                raise ValueError("frame command is missing its frame")
            expected_ack = f"VEH OK {frame.t_ms} {frame.ignition} {frame.speed_kmh} {frame.rpm}"
        else:
            expected_ack = "VEH OK RESET"
        self._in_flight = True
        try:
            deadline = self._clock() + self.timeout_s
            try:
                self.stream.write_line(line)
            except (BrokenPipeError, ConnectionError, OSError, EOFError) as exc:
                self._disconnect()
                raise ForwardingDisconnected("guest stream write failed") from exc
            try:
                return self._wait_for_ack(
                    expected_ack, deadline, late_replies_discarded=0
                )
            except ForwardingTimeout:
                # Close on timeout so a later stale reply can never be read as
                # the response to a subsequent request.
                self._disconnect()
                raise
        finally:
            self._in_flight = False

    def send(self, frame: VehicleInput) -> ForwardingResponse:
        if not isinstance(frame, VehicleInput):
            raise ValueError("frame must be a VehicleInput")
        return self._forward_command(
            VehicleCommand(kind="frame", frame=frame),
            encode_vehicle_frame(frame),
        )

    def send_reset(self) -> ForwardingResponse:
        return self._forward_command(
            VehicleCommand(kind="reset", frame=None),
            encode_reset(),
        )

    def close(self) -> None:
        self._disconnect()
