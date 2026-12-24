from sdk.host import replay
from simulation.vehicle.model import State, drive


def render(state: State) -> str:
    return f"Hello EntryNavLab | {state.speed_kmh} km/h | {state.rpm} rpm"


if __name__ == "__main__":
    print(*replay(drive(), render), sep="\n")
