"""Timestamped SDK callback adapter for synthetic scenario events.

This module complements the unchanged :func:`sdk.host.replay` API. It invokes
an existing State renderer plus an optional timestamped callback for every
event in deterministic order, without sleeping or reading a wall clock.
"""
from __future__ import annotations

from typing import Callable, Iterable, NamedTuple

from simulation.vehicle.model import State
from simulation.vehicle.scenario import ScenarioEvent
from simulation.vehicle.timeline import Timeline


class TimedOutput(NamedTuple):
    """One rendered event with its synthetic timestamp and State."""

    t_ms: int
    state: State
    output: str


def replay_timestamped(
    events: Iterable[ScenarioEvent],
    render: Callable[[State], str],
    on_event: Callable[[int, State, str], None] | None = None,
) -> list[TimedOutput]:
    """Render events and notify a timestamped callback in deterministic order.

    Args:
        events: Strictly timestamped :class:`ScenarioEvent` sequence.
        render: Existing SDK renderer signature ``State -> str`` (for example
            the Hello World renderer).
        on_event: Optional callback receiving ``(t_ms, state, rendered)`` for
            each event immediately after rendering.

    Returns:
        List of :class:`TimedOutput` records in event/timestamp order.

    Raises:
        ValueError: If any event is invalid or timestamps are not strictly
            increasing.
    """
    ordered = Timeline(events).events
    results: list[TimedOutput] = []
    for event in ordered:
        output = render(event.state)
        results.append(TimedOutput(event.t_ms, event.state, output))
        if on_event is not None:
            on_event(event.t_ms, event.state, output)
    return results
