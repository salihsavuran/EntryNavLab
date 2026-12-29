"""Deterministic merge of synthetic vehicle and controller streams.

Tie rule: at equal timestamps, vehicle events precede controller events, and
relative input order within the controller stream is preserved stably.
No threads, sockets, sleeps or external I/O are used.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from simulation.controller.events import ControllerEvent, order_controller_events
from simulation.vehicle.scenario import ScenarioEvent
from simulation.vehicle.timeline import Timeline


@dataclass(frozen=True)
class MergedEvent:
    """One event in a deterministic merged vehicle/controller stream."""

    t_ms: int
    source: str
    event: ScenarioEvent | ControllerEvent


def merge_streams(
    vehicle: Iterable[ScenarioEvent] | None = None,
    controller: Iterable[ControllerEvent] | None = None,
) -> tuple[MergedEvent, ...]:
    """Merge optional vehicle and controller event streams by timestamp.

    Vehicle events must have strictly increasing timestamps and valid
    ``ScenarioEvent`` values. Controller events may share timestamps; their
    input order is preserved by a stable timestamp sort. At equal timestamps
    vehicle events come before controller events. Missing/``None`` streams are
    treated as empty.
    """
    vehicle_events = list(Timeline(vehicle or ()).events)
    controller_list: list[ControllerEvent] = []
    for index, event in enumerate(controller or ()):
        if not isinstance(event, ControllerEvent):
            raise ValueError(f"controller event {index}: expected ControllerEvent")
        controller_list.append(event)
    controller_events = list(order_controller_events(controller_list))

    merged: list[MergedEvent] = []
    i = 0
    j = 0
    while i < len(vehicle_events) and j < len(controller_events):
        v = vehicle_events[i]
        c = controller_events[j]
        if v.t_ms <= c.t_ms:
            merged.append(MergedEvent(v.t_ms, "vehicle", v))
            i += 1
        else:
            merged.append(MergedEvent(c.t_ms, "controller", c))
            j += 1
    while i < len(vehicle_events):
        v = vehicle_events[i]
        merged.append(MergedEvent(v.t_ms, "vehicle", v))
        i += 1
    while j < len(controller_events):
        c = controller_events[j]
        merged.append(MergedEvent(c.t_ms, "controller", c))
        j += 1
    return tuple(merged)
