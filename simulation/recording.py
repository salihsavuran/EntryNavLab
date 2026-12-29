"""Versioned canonical JSON encoding/decoding for synthetic recordings.

The recording format intentionally contains only synthetic lab fields: a
format version, vehicle state events and controller events. Canonical bytes use
compact UTF-8 ASCII JSON with sorted object keys and no trailing newline.
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from simulation.controller.events import ControllerEvent
from simulation.vehicle.scenario import ScenarioEvent, parse_scenario
from simulation.vehicle.timeline import Timeline

RECORDING_VERSION = 1
_TOP_KEYS = frozenset({"version", "vehicle", "controller"})
_CONTROLLER_KEYS = frozenset({"t_ms", "action", "value", "phase"})


@dataclass(frozen=True)
class Recording:
    """Validated synthetic recording with vehicle and controller event streams."""

    vehicle: tuple[ScenarioEvent, ...] = ()
    controller: tuple[ControllerEvent, ...] = ()
    version: int = RECORDING_VERSION

    def __post_init__(self) -> None:
        if isinstance(self.version, bool) or self.version != RECORDING_VERSION:
            raise ValueError(f"unsupported recording version: {self.version!r}")
        vehicle_events = Timeline(self.vehicle).events
        controller_events: list[ControllerEvent] = []
        for index, event in enumerate(self.controller):
            if not isinstance(event, ControllerEvent):
                raise ValueError(f"controller event {index}: expected ControllerEvent")
            controller_events.append(event)
        object.__setattr__(self, "vehicle", vehicle_events)
        object.__setattr__(self, "controller", tuple(controller_events))


def _vehicle_record(event: ScenarioEvent) -> dict[str, Any]:
    return {
        "ignition": event.state.ignition,
        "rpm": event.state.rpm,
        "speed_kmh": event.state.speed_kmh,
        "t_ms": event.t_ms,
    }


def _controller_record(event: ControllerEvent) -> dict[str, Any]:
    return {
        "action": event.action,
        "phase": event.phase,
        "t_ms": event.t_ms,
        "value": event.value,
    }


def encode_recording(recording: Recording) -> bytes:
    """Encode a recording into canonical, deterministic JSON bytes.

    Object keys are sorted, separators are compact, non-ASCII is escaped and
    no trailing newline is emitted. Encoding a decoded recording yields the
    exact same bytes.
    """
    if not isinstance(recording, Recording):
        raise ValueError("recording must be a Recording")
    payload = {
        "controller": [_controller_record(event) for event in recording.controller],
        "vehicle": [_vehicle_record(event) for event in recording.vehicle],
        "version": recording.version,
    }
    return json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
    ).encode("ascii")


def decode_recording(data: bytes | str) -> Recording:
    """Decode and validate a versioned recording from JSON bytes/text.

    Raises:
        ValueError: For invalid UTF-8, invalid JSON, unknown recording versions,
            missing/extra keys or invalid vehicle/controller event records.
    """
    if isinstance(data, bytes):
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("recording is not valid UTF-8") from exc
    elif isinstance(data, str):
        text = data
    else:
        raise ValueError("recording must be bytes or text")
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"invalid recording JSON: {exc.msg}") from exc
    if not isinstance(raw, dict):
        raise ValueError("recording must be a JSON object")
    keys = set(raw)
    if keys != _TOP_KEYS:
        missing = sorted(_TOP_KEYS - keys)
        extra = sorted(keys - _TOP_KEYS)
        details = []
        if missing:
            details.append("missing " + ", ".join(missing))
        if extra:
            details.append("extra " + ", ".join(extra))
        raise ValueError("recording: " + "; ".join(details))
    version = raw["version"]
    if isinstance(version, bool) or not isinstance(version, int):
        raise ValueError(f"unsupported recording version: {version!r}")
    if version != RECORDING_VERSION:
        raise ValueError(f"unsupported recording version: {version!r}")
    vehicle_raw = raw["vehicle"]
    controller_raw = raw["controller"]
    if not isinstance(vehicle_raw, list) or not isinstance(controller_raw, list):
        raise ValueError("recording vehicle/controller must be arrays")
    # Reuse the strict scenario parser for exact vehicle record validation.
    vehicle_events = (
        parse_scenario(json.dumps(vehicle_raw, ensure_ascii=True))
        if vehicle_raw
        else ()
    )
    controller_events: list[ControllerEvent] = []
    for index, record in enumerate(controller_raw):
        if not isinstance(record, dict):
            raise ValueError(f"controller event {index}: expected an object")
        if set(record) != _CONTROLLER_KEYS:
            raise ValueError(f"controller event {index}: invalid keys")
        controller_events.append(
            ControllerEvent(
                record["t_ms"],
                record["action"],
                record["value"],
                record["phase"],
            )
        )
    return Recording(
        vehicle=vehicle_events,
        controller=tuple(controller_events),
        version=version,
    )
