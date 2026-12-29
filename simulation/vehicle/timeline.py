"""Deterministic millisecond event timeline for synthetic scenarios.

The timeline operates solely on :class:`ScenarioEvent` instances and integer
millisecond ticks. It performs no sleeping, wall-clock reads, threads or I/O.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Iterable

from simulation.vehicle.model import State
from simulation.vehicle.scenario import ScenarioEvent

_ALLOWED_RATES = frozenset({Fraction(1, 2), Fraction(1), Fraction(2), Fraction(4)})


class Timeline:
    """A deterministic, cursor-based event timeline with integer millisecond ticks.

    Events are emitted at most once, in strictly increasing timestamp order.
    The cursor starts at ``now_ms = 0``; the first tick (including ``tick(0)``)
    emits all events due at or before the current timeline position, including
    events at ``t=0``. Repeated ticks at the same position emit nothing.
    """

    def __init__(self, events: Iterable[ScenarioEvent]) -> None:
        ordered: list[ScenarioEvent] = []
        previous_t: int | None = None
        for index, event in enumerate(events):
            if not isinstance(event, ScenarioEvent):
                raise ValueError(f"event {index}: expected ScenarioEvent")
            t_ms = event.t_ms
            if isinstance(t_ms, bool) or not isinstance(t_ms, int) or t_ms < 0:
                raise ValueError(f"event {index}: invalid timestamp")
            if previous_t is not None and t_ms <= previous_t:
                raise ValueError(f"event {index}: timestamps must be strictly increasing")
            ordered.append(event)
            previous_t = t_ms
        self._events = tuple(ordered)
        self._now_ms = 0
        self._next_index = 0
        self._paused = False
        self._current_state: State | None = None
        self._rate = Fraction(1)
        self._fraction = Fraction(0)

    @property
    def rate(self) -> Fraction:
        """Current playback rate as an exact Fraction (0.5, 1, 2 or 4)."""
        return self._rate

    @property
    def fractional_carry(self) -> Fraction:
        """Unconsumed fractional timeline milliseconds from rate scaling."""
        return self._fraction

    def set_rate(self, rate: int | float | Fraction) -> None:
        """Set a supported playback rate (0.5x, 1x, 2x or 4x).

        Raises:
            ValueError: For booleans, non-numeric values, non-finite values or
                any rate outside the supported exact set.
        """
        if isinstance(rate, bool) or not isinstance(rate, (int, float, Fraction)):
            raise ValueError("rate must be one of 0.5, 1, 2, 4")
        try:
            candidate = Fraction(rate)
        except (TypeError, ValueError, OverflowError, ZeroDivisionError) as exc:
            raise ValueError("rate must be one of 0.5, 1, 2, 4") from exc
        if candidate not in _ALLOWED_RATES:
            raise ValueError("rate must be one of 0.5, 1, 2, 4")
        self._rate = candidate

    @property
    def paused(self) -> bool:
        """Whether ticking is currently paused."""
        return self._paused

    @property
    def ended(self) -> bool:
        """Whether every scenario event has been emitted."""
        return self._next_index >= len(self._events)

    @property
    def current_state(self) -> State | None:
        """Most recently emitted State, or ``None`` before any event."""
        return self._current_state

    def pause(self) -> None:
        """Pause advancement; subsequent ticks leave time/state unchanged."""
        self._paused = True

    def resume(self) -> None:
        """Resume normal ticking (idempotent)."""
        self._paused = False

    def restart(self) -> None:
        """Reset position, cursor, rate fraction, pause flag and emitted state."""
        self._now_ms = 0
        self._next_index = 0
        self._paused = False
        self._current_state = None
        self._fraction = Fraction(0)

    def seek(self, t_ms: int) -> State | None:
        """Position the timeline at an absolute timestamp.

        Events at or before ``t_ms`` are treated as already applied; the next
        tick/step continues with events strictly after the new position. The
        fractional rate carry is cleared and the paused flag is preserved.

        Returns:
            The synthetic State at the new position, or ``None`` if before the
            first event.

        Raises:
            ValueError: If ``t_ms`` is negative, boolean or not an integer.
        """
        if isinstance(t_ms, bool) or not isinstance(t_ms, int):
            raise ValueError("t_ms must be a non-negative integer")
        if t_ms < 0:
            raise ValueError("t_ms must be a non-negative integer")
        self._now_ms = t_ms
        self._fraction = Fraction(0)
        state: State | None = None
        next_index = 0
        for event in self._events:
            if event.t_ms <= t_ms:
                state = event.state
                next_index += 1
            else:
                break
        self._current_state = state
        self._next_index = next_index
        return state

    def step(self) -> ScenarioEvent | None:
        """Advance to and emit exactly the next pending event.

        Manual stepping is allowed while paused, clears any fractional carry
        and moves the absolute position to the event's timestamp. Returns the
        emitted event, or ``None`` when the timeline is already at its end.
        """
        if self._next_index >= len(self._events):
            return None
        event = self._events[self._next_index]
        self._now_ms = event.t_ms
        self._fraction = Fraction(0)
        self._next_index += 1
        self._current_state = event.state
        return event

    @property
    def events(self) -> tuple[ScenarioEvent, ...]:
        """Return the immutable input event sequence."""
        return self._events

    @property
    def now_ms(self) -> int:
        """Current absolute timeline position in integer milliseconds."""
        return self._now_ms

    @property
    def next_index(self) -> int:
        """Index of the next event that has not been emitted yet."""
        return self._next_index

    @property
    def pending_count(self) -> int:
        """Number of events not yet emitted."""
        return len(self._events) - self._next_index

    def tick(self, delta_ms: int = 0) -> tuple[ScenarioEvent, ...]:
        """Advance by ``delta_ms`` milliseconds and emit every event now due.

        Args:
            delta_ms: Non-negative integer milliseconds to advance. ``0`` is
                allowed to flush events at the current position (notably t=0).

        Returns:
            Tuple of due events in timestamp order; each event is returned once.

        Raises:
            ValueError: If ``delta_ms`` is negative, boolean or not an integer.
        """
        if isinstance(delta_ms, bool) or not isinstance(delta_ms, int):
            raise ValueError("delta_ms must be a non-negative integer")
        if delta_ms < 0:
            raise ValueError("delta_ms must be a non-negative integer")
        if self._paused:
            return ()
        scaled = Fraction(delta_ms) * self._rate + self._fraction
        advance_ms = scaled.numerator // scaled.denominator
        self._fraction = scaled - advance_ms
        self._now_ms += advance_ms
        due: list[ScenarioEvent] = []
        while self._next_index < len(self._events):
            event = self._events[self._next_index]
            if event.t_ms > self._now_ms:
                break
            due.append(event)
            self._current_state = event.state
            self._next_index += 1
        return tuple(due)
