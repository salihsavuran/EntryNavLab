from collections.abc import Callable, Iterable
from simulation.vehicle.model import State


def replay(events: Iterable[State], render: Callable[[State], str]) -> list[str]:
    return [render(event) for event in events]
