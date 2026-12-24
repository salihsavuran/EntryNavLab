"""Internal lab units only. No transport or vehicle identifiers."""
from dataclasses import dataclass


@dataclass(frozen=True)
class State:
    ignition: bool
    speed_kmh: int
    rpm: int

    def __post_init__(self) -> None:
        if min(self.speed_kmh, self.rpm) < 0:
            raise ValueError("Negative synthetic reading")


def drive() -> tuple[State, ...]:
    return (State(False, 0, 0), State(True, 0, 800), State(True, 30, 1800))
