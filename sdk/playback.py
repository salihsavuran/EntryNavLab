"""Optional headless host playback controller for synthetic scenarios.

The controller uses an injected millisecond clock and an underlying Timeline;
it never sleeps, reads the wall clock, spawns threads or performs I/O.
"""
from __future__ import annotations

from fractions import Fraction
from typing import Callable, Iterable

from simulation.vehicle.model import State
from simulation.vehicle.scenario import ScenarioEvent
from simulation.vehicle.timeline import Timeline

_ALLOWED_RATES = frozenset({Fraction(1, 2), Fraction(1), Fraction(2), Fraction(4)})


class PlaybackController:
    """Headless play/pause/restart/seek/speed controller with injected clock."""

    def __init__(
        self,
        events: Iterable[ScenarioEvent] | Timeline,
        clock: Callable[[], int],
    ) -> None:
        if not callable(clock):
            raise ValueError("clock must be callable returning integer milliseconds")
        self._timeline = events if isinstance(events, Timeline) else Timeline(events)
        self._clock = clock
        initial = self._clock()
        self._validate_clock(initial)
        self._last_clock_ms = initial
        self._playing = False
        self._pending_events: list[ScenarioEvent] = []

    @staticmethod
    def _validate_clock(value: object) -> int:
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError("clock must return a non-negative integer millisecond value")
        return value

    @staticmethod
    def _validate_rate(rate: object) -> Fraction:
        if isinstance(rate, bool) or not isinstance(rate, (int, float, Fraction)):
            raise ValueError("rate must be one of 0.5, 1, 2, 4")
        try:
            candidate = Fraction(rate)
        except (TypeError, ValueError, OverflowError, ZeroDivisionError) as exc:
            raise ValueError("rate must be one of 0.5, 1, 2, 4") from exc
        if candidate not in _ALLOWED_RATES:
            raise ValueError("rate must be one of 0.5, 1, 2, 4")
        return candidate

    def _capture_elapsed(self, now_ms: int) -> None:
        delta = now_ms - self._last_clock_ms
        if delta < 0:
            raise ValueError("injected clock moved backwards")
        self._last_clock_ms = now_ms
        emitted = self._timeline.tick(delta)
        if emitted:
            self._pending_events.extend(emitted)
        if self._timeline.ended and self._playing:
            self._playing = False

    @property
    def timeline(self) -> Timeline:
        return self._timeline

    @property
    def playing(self) -> bool:
        return self._playing

    @property
    def paused(self) -> bool:
        return not self._playing

    @property
    def ended(self) -> bool:
        return self._timeline.ended

    @property
    def now_ms(self) -> int:
        return self._timeline.now_ms

    @property
    def current_state(self) -> State | None:
        return self._timeline.current_state

    @property
    def rate(self):
        return self._timeline.rate

    def play(self) -> None:
        """Start/resume playback from the current position using the current clock.

        Repeated play calls while already playing are idempotent and do not
        reset the elapsed-time baseline.
        """
        if self._playing:
            return
        now = self._validate_clock(self._clock())
        self._last_clock_ms = now
        self._playing = True

    def resume(self) -> None:
        """Alias for play() after a pause."""
        self.play()

    def pause(self) -> None:
        """Pause playback, capturing any elapsed playing time for the next poll."""
        if not self._playing:
            return
        now = self._validate_clock(self._clock())
        self._capture_elapsed(now)
        self._playing = False

    def discard_pending_events(self) -> None:
        """Drop events captured at a pause/rate change but not yet polled."""
        self._pending_events.clear()

    def restart(self) -> None:
        """Reset timeline, pending events and clock baseline to the beginning."""
        now = self._validate_clock(self._clock())
        self._timeline.restart()
        self._pending_events.clear()
        self._last_clock_ms = now

    def seek(self, t_ms: int) -> State | None:
        """Seek absolute timeline position, clearing stale pending events."""
        now = self._validate_clock(self._clock())
        state = self._timeline.seek(t_ms)
        self._pending_events.clear()
        self._last_clock_ms = now
        return state

    def set_speed(self, rate: int | float) -> None:
        """Set supported playback rate, capturing elapsed time at the old rate."""
        self._validate_rate(rate)
        if self._playing:
            now = self._validate_clock(self._clock())
            self._capture_elapsed(now)
        self._timeline.set_rate(rate)

    def poll(self) -> tuple[ScenarioEvent, ...]:
        """Read injected clock once and return events due since the last poll.

        When paused, the clock baseline advances without advancing the timeline.
        Elapsed playing time captured before a pause/rate change is returned
        exactly once on the next poll. Reaching the end stops playing while
        preserving the stable final state.
        """
        now = self._validate_clock(self._clock())
        if not self._playing:
            pending = tuple(self._pending_events)
            self._pending_events.clear()
            self._last_clock_ms = now
            return pending
        delta = now - self._last_clock_ms
        if delta < 0:
            raise ValueError("injected clock moved backwards")
        self._last_clock_ms = now
        emitted = list(self._pending_events)
        self._pending_events.clear()
        emitted.extend(self._timeline.tick(delta))
        if self._timeline.ended:
            self._playing = False
        return tuple(emitted)

    def tick(self) -> tuple[ScenarioEvent, ...]:
        """Alias for :meth:`poll` usable by host loops."""
        return self.poll()
