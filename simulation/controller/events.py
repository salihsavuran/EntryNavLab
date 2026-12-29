"""Synthetic controller event model and deterministic reducer.

No transport, CAN, sockets or vehicle identifiers are involved. Events carry
integer millisecond timestamps and are ordered stably so equal timestamps keep
their original input order.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Iterable

_BASE_ACTIONS = frozenset({"rotate", "select", "back", "menu"})
_ALLOWED_ACTIONS = _BASE_ACTIONS | frozenset({"steering", "volume", "track"})
_STEERING_VALUES = frozenset({"volume_up", "volume_down", "track_next", "track_prev"})
_VOLUME_VALUES = frozenset({"up", "down"})
_TRACK_VALUES = frozenset({"next", "prev"})
_BUTTON_PHASES = frozenset({"press", "release"})


@dataclass(frozen=True)
class ControllerEvent:
    """One synthetic controller input event.

    Attributes:
        t_ms: Non-negative integer timestamp in milliseconds.
        action: Supported controller action name.
        value: Action-specific value (for rotate: ``left`` or ``right``).
        phase: Reserved button phase (``press``/``release``) for steering
            button actions added in DS-12; base actions require ``None``.
    """

    t_ms: int
    action: str
    value: str | None = None
    phase: str | None = None

    def __post_init__(self) -> None:
        if isinstance(self.t_ms, bool) or not isinstance(self.t_ms, int) or self.t_ms < 0:
            raise ValueError("t_ms must be a non-negative integer")
        if not isinstance(self.action, str) or self.action not in _ALLOWED_ACTIONS:
            raise ValueError(f"unknown controller action: {self.action!r}")
        if self.action == "rotate":
            if self.value not in ("left", "right"):
                raise ValueError("rotate value must be 'left' or 'right'")
        elif self.action == "steering":
            if self.value not in _STEERING_VALUES:
                raise ValueError(
                    "steering value must be one of " + ", ".join(sorted(_STEERING_VALUES))
                )
            if self.phase not in _BUTTON_PHASES:
                raise ValueError("steering phase must be 'press' or 'release'")
            return
        elif self.action == "volume":
            if self.value not in _VOLUME_VALUES:
                raise ValueError("volume value must be 'up' or 'down'")
        elif self.action == "track":
            if self.value not in _TRACK_VALUES:
                raise ValueError("track value must be 'next' or 'prev'")
        elif self.value is not None:
            raise ValueError(f"{self.action} action does not accept a value")
        if self.phase is not None:
            raise ValueError(f"{self.action} action does not accept a phase")


@dataclass(frozen=True)
class ControllerState:
    """Synthetic controller UI state.

    ``volume`` is bounded to 0..10, ``track_index`` to 0..track_count-1, and
    ``selection`` wraps over ``menu_items``. Held steering buttons are stored
    in ``held_buttons`` for DS-12.
    """

    menu_open: bool = False
    selection: int = 0
    menu_items: int = 7
    volume: int = 5
    track_index: int = 0
    track_count: int = 3
    last_selected: int | None = None
    held_buttons: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        if isinstance(self.menu_items, bool) or not isinstance(self.menu_items, int) or self.menu_items < 1:
            raise ValueError("menu_items must be a positive integer")
        if not 0 <= self.selection < self.menu_items:
            raise ValueError("selection out of range")
        if isinstance(self.volume, bool) or not isinstance(self.volume, int) or not 0 <= self.volume <= 10:
            raise ValueError("volume must be in 0..10")
        if isinstance(self.track_count, bool) or not isinstance(self.track_count, int) or self.track_count < 1:
            raise ValueError("track_count must be a positive integer")
        if not 0 <= self.track_index < self.track_count:
            raise ValueError("track_index out of range")
        if not isinstance(self.held_buttons, frozenset) or not all(
            isinstance(name, str) and name in _STEERING_VALUES for name in self.held_buttons
        ):
            raise ValueError("held_buttons must contain supported steering button names")


def _apply_feature(state: ControllerState, feature: str) -> ControllerState:
    if feature == "volume_up":
        return replace(state, volume=min(10, state.volume + 1))
    if feature == "volume_down":
        return replace(state, volume=max(0, state.volume - 1))
    if feature == "track_next":
        return replace(state, track_index=min(state.track_count - 1, state.track_index + 1))
    if feature == "track_prev":
        return replace(state, track_index=max(0, state.track_index - 1))
    raise ValueError(f"unsupported feature: {feature!r}")


def apply_controller_event(state: ControllerState, event: ControllerEvent) -> ControllerState:
    """Apply one validated controller event and return a new state."""
    if not isinstance(state, ControllerState):
        raise ValueError("state must be ControllerState")
    if not isinstance(event, ControllerEvent):
        raise ValueError("event must be ControllerEvent")
    if event.action == "menu":
        return replace(state, menu_open=not state.menu_open)
    if event.action == "back":
        return replace(state, menu_open=False)
    if event.action == "select":
        return replace(state, last_selected=state.selection)
    if event.action == "rotate":
        delta = -1 if event.value == "left" else 1
        selection = (state.selection + delta) % state.menu_items
        return replace(state, selection=selection)
    if event.action == "volume":
        return _apply_feature(state, "volume_up" if event.value == "up" else "volume_down")
    if event.action == "track":
        return _apply_feature(state, "track_next" if event.value == "next" else "track_prev")
    if event.action == "steering":
        assert isinstance(event.value, str)
        assert event.phase in _BUTTON_PHASES
        held = set(state.held_buttons)
        if event.phase == "release":
            held.discard(event.value)
            return replace(state, held_buttons=frozenset(held))
        if event.value in held:
            return state
        held.add(event.value)
        pressed_state = replace(state, held_buttons=frozenset(held))
        return _apply_feature(pressed_state, event.value)
    raise ValueError(f"unsupported controller action: {event.action!r}")


def reduce_controller_events(
    state: ControllerState, events: Iterable[ControllerEvent]
) -> ControllerState:
    """Apply events in given order to a controller state."""
    current = state
    for event in events:
        current = apply_controller_event(current, event)
    return current


def order_controller_events(events: Iterable[ControllerEvent]) -> tuple[ControllerEvent, ...]:
    """Sort events by timestamp with stable preservation of equal-time order."""
    ordered: list[ControllerEvent] = []
    for index, event in enumerate(events):
        if not isinstance(event, ControllerEvent):
            raise ValueError(f"event {index}: expected ControllerEvent")
        ordered.append(event)
    return tuple(sorted(ordered, key=lambda item: item.t_ms))
