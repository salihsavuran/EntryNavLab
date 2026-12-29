"""Deterministic synthetic scenario metrics.

Hold convention: each event's State is held constant over the interval
``[t_i, t_{i+1})`` until the next event timestamp. The final event has no
following interval. Duration is ``t_last - t_first`` in milliseconds and
distance is integrated from the held speed over each interval.
"""
from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from typing import Iterable

from simulation.vehicle.scenario import ScenarioEvent
from simulation.vehicle.timeline import Timeline

_MS_PER_HOUR = 3_600_000


@dataclass(frozen=True)
class ScenarioMetrics:
    """Summary metrics for a finite synthetic scenario.

    Attributes:
        duration_ms: Time from first to last event timestamp in milliseconds.
        peak_speed_kmh: Maximum held speed across events.
        peak_rpm: Maximum held RPM across events.
        distance_km: Integrated distance in kilometres using the hold convention.
    """

    duration_ms: int
    peak_speed_kmh: int
    peak_rpm: int
    distance_km: float


def compute_metrics(events: Iterable[ScenarioEvent]) -> ScenarioMetrics:
    """Compute duration, peak speed/RPM and distance for synthetic events.

    The state at event ``i`` is held over ``[t_i, t_{i+1})``; the last state
    has zero duration. Speed is interpreted as kilometres per hour and time as
    milliseconds, so each interval contributes
    ``speed_kmh * delta_ms / 3_600_000`` kilometres. Exact rational arithmetic
    is used internally and converted once to float.

    Raises:
        ValueError: If the event sequence is empty, invalid, or timestamps are
            not strictly increasing.
    """
    ordered = Timeline(events).events
    if not ordered:
        raise ValueError("metrics require at least one scenario event")
    duration_ms = ordered[-1].t_ms - ordered[0].t_ms
    peak_speed = max(event.state.speed_kmh for event in ordered)
    peak_rpm = max(event.state.rpm for event in ordered)
    distance = Fraction(0)
    for current, following in zip(ordered, ordered[1:]):
        delta_ms = following.t_ms - current.t_ms
        distance += Fraction(current.state.speed_kmh * delta_ms, _MS_PER_HOUR)
    return ScenarioMetrics(
        duration_ms=duration_ms,
        peak_speed_kmh=peak_speed,
        peak_rpm=peak_rpm,
        distance_km=float(distance),
    )
