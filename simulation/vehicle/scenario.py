"""Deterministic synthetic vehicle scenario parsing and replay.

The module works only on in-memory JSON records and the existing synthetic
``State`` model.  It performs no transport, vehicle I/O, wall-clock sleeps or
external requests.
"""
from __future__ import annotations

import json
from typing import Any, Iterable, NamedTuple

from simulation.vehicle.model import State

_REQUIRED_KEYS = frozenset({"t_ms", "ignition", "speed_kmh", "rpm"})


class _ParsedObject(dict):
    """JSON object that remembers any duplicate keys encountered by the parser."""

    def __init__(self, pairs: list[tuple[str, Any]]) -> None:
        super().__init__()
        self.duplicates: list[str] = []
        seen: set[str] = set()
        for key, value in pairs:
            if key in seen:
                self.duplicates.append(key)
            seen.add(key)
            self[key] = value


def _parse_object(pairs: list[tuple[str, Any]]) -> _ParsedObject:
    return _ParsedObject(pairs)


def _duplicate_keys(value: Any) -> list[str]:
    found: list[str] = []
    if isinstance(value, _ParsedObject):
        found.extend(value.duplicates)
        children = value.values()
    elif isinstance(value, dict):
        children = value.values()
    elif isinstance(value, list):
        children = value
    else:
        return found
    for child in children:
        if isinstance(child, (dict, list, _ParsedObject)):
            found.extend(_duplicate_keys(child))
    return found


class ScenarioEvent(NamedTuple):
    """One timestamped synthetic state from a scenario.

    Attributes:
        t_ms: Non-negative monotonic timestamp in milliseconds.
        state: Existing :class:`simulation.vehicle.model.State` instance.
    """

    t_ms: int
    state: State


def _nonnegative_int(value: Any, key: str, index: int) -> int:
    # bool is a subclass of int in Python; explicitly exclude it as required.
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"record {index}: {key} must be a non-negative integer")
    if value < 0:
        raise ValueError(f"record {index}: {key} must be a non-negative integer")
    return value


def parse_scenario(text: str) -> tuple[ScenarioEvent, ...]:
    """Parse a JSON array of synthetic scenario records into typed events.

    The input must be a JSON array of objects with exactly the keys ``t_ms``,
    ``ignition``, ``speed_kmh`` and ``rpm``. Numeric fields must be
    non-negative integers (booleans are rejected); ``ignition`` must be a
    strict boolean and timestamps must be strictly increasing.

    Args:
        text: JSON document as text.

    Returns:
        An immutable tuple of :class:`ScenarioEvent` in input/time order.
        Each event preserves its timestamp and wraps the existing
        :class:`State` model.

    Raises:
        TypeError: If ``text`` is not a string.
        ValueError: For malformed JSON, a non-array/empty array, missing or
            extra keys, invalid field types, negative numeric values or
            non-increasing timestamps. Record-specific errors include the
            zero-based record index.
    """
    if not isinstance(text, str):
        raise TypeError("scenario text must be a string")
    try:
        raw = json.loads(text, object_pairs_hook=_parse_object)
    except json.JSONDecodeError as exc:
        raise ValueError(
            f"invalid scenario JSON at line {exc.lineno} column {exc.colno}: {exc.msg}"
        ) from exc
    if not isinstance(raw, list):
        raise ValueError("scenario must be a JSON array")
    if not raw:
        raise ValueError("scenario array must not be empty")

    events: list[ScenarioEvent] = []
    previous_t: int | None = None
    for index, record in enumerate(raw):
        if not isinstance(record, dict):
            raise ValueError(f"record {index}: expected an object")
        duplicates = _duplicate_keys(record)
        if duplicates:
            unique = list(dict.fromkeys(duplicates))
            raise ValueError(
                f"record {index}: duplicate JSON key(s): {', '.join(unique)}"
            )
        keys = set(record)
        missing = sorted(_REQUIRED_KEYS - keys)
        extra = sorted(keys - _REQUIRED_KEYS)
        if missing or extra:
            details = []
            if missing:
                details.append("missing " + ", ".join(missing))
            if extra:
                details.append("extra " + ", ".join(extra))
            raise ValueError(f"record {index}: " + "; ".join(details))

        t_ms = _nonnegative_int(record["t_ms"], "t_ms", index)
        ignition = record["ignition"]
        if not isinstance(ignition, bool):
            raise ValueError(f"record {index}: ignition must be a boolean")
        speed_kmh = _nonnegative_int(record["speed_kmh"], "speed_kmh", index)
        rpm = _nonnegative_int(record["rpm"], "rpm", index)
        if previous_t is not None and t_ms <= previous_t:
            raise ValueError(
                f"record {index}: t_ms must be strictly increasing "
                f"(got {t_ms} after {previous_t})"
            )
        state = State(
            ignition=ignition,
            speed_kmh=speed_kmh,
            rpm=rpm,
        )
        events.append(ScenarioEvent(t_ms=t_ms, state=state))
        previous_t = t_ms
    return tuple(events)


def replay_scenario(events: Iterable[ScenarioEvent]) -> tuple[State, ...]:
    """Replay parsed scenario events deterministically as synthetic States.

    Timestamps remain available on the input :class:`ScenarioEvent` instances;
    this function maps them in strictly increasing timestamp order to the
    existing :class:`State` type for consumers such as :func:`sdk.host.replay`.
    It never sleeps or reads a wall clock.

    Args:
        events: Iterable of :class:`ScenarioEvent` values, normally the output
            of :func:`parse_scenario`.

    Returns:
        Tuple of existing :class:`State` objects in event order.

    Raises:
        ValueError: If an item is not a valid ScenarioEvent/state pair or its
            timestamps are not strictly increasing (with event index).
    """
    states: list[State] = []
    previous_t: int | None = None
    for index, event in enumerate(events):
        if isinstance(event, ScenarioEvent):
            t_ms = event.t_ms
            state = event.state
        else:
            raise ValueError(f"event {index}: expected ScenarioEvent")
        if (
            isinstance(t_ms, bool)
            or not isinstance(t_ms, int)
            or t_ms < 0
            or not isinstance(state, State)
        ):
            raise ValueError(f"event {index}: invalid ScenarioEvent")
        if previous_t is not None and t_ms <= previous_t:
            raise ValueError(
                f"event {index}: timestamps must be strictly increasing "
                f"(got {t_ms} after {previous_t})"
            )
        states.append(state)
        previous_t = t_ms
    return tuple(states)
