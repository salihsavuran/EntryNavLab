"""Versioned, lab-only synthetic vehicle input protocol for guest stdin.

Wire format (ASCII, newline-terminated, maximum 64 bytes including ``\\n``)::

    VEH 1 <t_ms>,<ignition:0|1>,<speed_kmh>,<rpm>\\n
    VEH 1 RESET\\n

This is an additional line-oriented lab protocol on the synthetic guest stdin
stream. Existing manual keys (left/right/enter/back/power/tick/quit) and
``usb:...`` commands remain unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

VERSION = 1
PREFIX = "VEH 1 "
RESET_LINE = "VEH 1 RESET\n"
MAX_FRAME_BYTES = 64
MAX_T_MS = 86_400_000
MAX_SPEED_KMH = 300
MAX_RPM = 12_000

ERROR_CODES = ("version", "syntax", "bounds", "timestamp", "transition")


class VehicleInputError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        if code not in ERROR_CODES:
            raise ValueError(f"unknown vehicle input error code: {code!r}")
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class VehicleInput:
    t_ms: int
    ignition: int
    speed_kmh: int
    rpm: int

    def __post_init__(self) -> None:
        for name, value, maximum in (
            ("t_ms", self.t_ms, MAX_T_MS),
            ("ignition", self.ignition, 1),
            ("speed_kmh", self.speed_kmh, MAX_SPEED_KMH),
            ("rpm", self.rpm, MAX_RPM),
        ):
            if isinstance(value, bool) or not isinstance(value, int):
                raise ValueError(f"{name} must be an integer")
            if value < 0 or value > maximum:
                raise ValueError(f"{name} is out of bounds")
        if self.ignition == 0 and (self.speed_kmh != 0 or self.rpm != 0):
            raise ValueError("ignition=0 requires speed_kmh=0 and rpm=0")


@dataclass(frozen=True)
class VehicleCommand:
    kind: Literal["frame", "reset"]
    frame: VehicleInput | None = None


def encode_vehicle_frame(frame: VehicleInput) -> str:
    if not isinstance(frame, VehicleInput):
        raise ValueError("frame must be VehicleInput")
    line = f"{PREFIX}{frame.t_ms},{frame.ignition},{frame.speed_kmh},{frame.rpm}\n"
    if len(line.encode("ascii")) > MAX_FRAME_BYTES:
        raise ValueError("encoded frame exceeds 64 bytes")
    return line


def encode_reset() -> str:
    return RESET_LINE


def _uint_field(text: str, label: str, maximum: int) -> int:
    if not text or any(ch < "0" or ch > "9" for ch in text):
        raise VehicleInputError("syntax", f"{label} must contain decimal digits only")
    if len(text) > 10:
        raise VehicleInputError("bounds", f"{label} overflows bounds")
    value = int(text, 10)
    if value > maximum:
        raise VehicleInputError("bounds", f"{label} exceeds {maximum}")
    return value


def parse_vehicle_line(line: str | bytes) -> VehicleCommand:
    """Parse one complete wire line (must end with a single newline).

    Raises ``VehicleInputError`` with one of ``version``, ``syntax``, ``bounds``,
    ``timestamp`` (used by session ordering) or ``transition``.
    """
    if isinstance(line, bytes):
        try:
            text = line.decode("ascii")
        except UnicodeDecodeError as exc:
            raise VehicleInputError("syntax", "frame is not ASCII") from exc
    elif isinstance(line, str):
        text = line
        try:
            text.encode("ascii")
        except UnicodeEncodeError as exc:
            raise VehicleInputError("syntax", "frame is not ASCII") from exc
    else:
        raise VehicleInputError("syntax", "frame must be text or bytes")
    if len(text.encode("ascii")) > MAX_FRAME_BYTES:
        raise VehicleInputError("syntax", "frame exceeds 64 bytes")
    if not text.endswith("\n") or "\r" in text or text.count("\n") != 1:
        raise VehicleInputError("syntax", "frame must end with exactly one newline")
    body = text[:-1]
    if not body.startswith("VEH "):
        raise VehicleInputError("syntax", "frame must start with 'VEH '")
    after_veh = body[4:]
    if not after_veh:
        raise VehicleInputError("version", "missing protocol version")
    version, separator, payload = after_veh.partition(" ")
    if not separator:
        raise VehicleInputError("syntax", "missing payload separator")
    if version != "1":
        raise VehicleInputError("version", f"unsupported vehicle protocol version: {version!r}")
    if payload == "RESET":
        return VehicleCommand(kind="reset", frame=None)
    if not payload:
        raise VehicleInputError("syntax", "missing vehicle frame fields")
    fields = payload.split(",")
    if len(fields) != 4:
        raise VehicleInputError("syntax", "expected four comma-separated fields")
    t_text, ignition_text, speed_text, rpm_text = fields
    t_ms = _uint_field(t_text, "t_ms", MAX_T_MS)
    ignition = _uint_field(ignition_text, "ignition", 1)
    speed = _uint_field(speed_text, "speed_kmh", MAX_SPEED_KMH)
    rpm = _uint_field(rpm_text, "rpm", MAX_RPM)
    if ignition == 0 and (speed != 0 or rpm != 0):
        raise VehicleInputError(
            "transition", "ignition=0 requires speed_kmh=0 and rpm=0"
        )
    return VehicleCommand(
        kind="frame",
        frame=VehicleInput(t_ms=t_ms, ignition=ignition, speed_kmh=speed, rpm=rpm),
    )


class VehicleInputSession:
    """Host-side model of timestamps and reset/transition rules."""

    def __init__(self) -> None:
        self.last_t_ms: int | None = None

    def reset(self) -> None:
        """Reset only the timestamp baseline; current guest state is unchanged."""
        self.last_t_ms = None

    def manual_power(self) -> None:
        """Manual power key remains unchanged and also resets the timestamp."""
        self.last_t_ms = None

    def submit(self, line: str | bytes) -> tuple[VehicleCommand, str]:
        """Validate one line and return (command, acknowledgement body line).

        Accepted frames return ``VEH OK <t_ms> <ignition> <speed_kmh> <rpm>``.
        Accepted reset returns ``VEH OK RESET``. Errors raise
        ``VehicleInputError`` and do not change session state.
        """
        command = parse_vehicle_line(line)
        if command.kind == "reset":
            self.reset()
            return command, "VEH OK RESET"
        frame = command.frame
        assert frame is not None
        if self.last_t_ms is not None and frame.t_ms <= self.last_t_ms:
            raise VehicleInputError(
                "timestamp",
                f"t_ms must increase: got {frame.t_ms}, previous {self.last_t_ms}",
            )
        self.last_t_ms = frame.t_ms
        return command, (
            f"VEH OK {frame.t_ms} {frame.ignition} {frame.speed_kmh} {frame.rpm}"
        )


def format_vehicle_error(code: str) -> str:
    if code not in ERROR_CODES:
        raise ValueError(f"unknown vehicle input error code: {code!r}")
    return f"VEH ERROR {code}"
