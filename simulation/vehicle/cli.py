"""Command-line validation and deterministic replay for local scenario fixtures.

Output is stable JSON Lines (one JSON object per line, sorted keys). No network,
wall-clock sleeps or vehicle access is performed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from simulation.vehicle.scenario import ScenarioEvent, parse_scenario
from simulation.vehicle.timeline import Timeline


def _json_line(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _read_events(path: str) -> tuple[ScenarioEvent, ...]:
    return parse_scenario(Path(path).read_text(encoding="utf-8"))


def _validate(path: str) -> dict[str, Any]:
    events = _read_events(path)
    timeline = Timeline(events)
    emitted = timeline.tick(0)
    if events[-1].t_ms:
        emitted += timeline.tick(events[-1].t_ms)
    if emitted != events or timeline.current_state is None:
        raise ValueError("timeline validation failed")
    final = timeline.current_state
    return {
        "command": "validate",
        "duration_ms": events[-1].t_ms - events[0].t_ms,
        "events": len(events),
        "final_state": {
            "ignition": final.ignition,
            "rpm": final.rpm,
            "speed_kmh": final.speed_kmh,
        },
        "path": path,
        "valid": True,
    }


def _replay_lines(path: str) -> list[dict[str, Any]]:
    events = _read_events(path)
    timeline = Timeline(events)
    emitted = timeline.tick(0)
    if events[-1].t_ms:
        emitted += timeline.tick(events[-1].t_ms)
    return [
        {
            "ignition": event.state.ignition,
            "rpm": event.state.rpm,
            "speed_kmh": event.state.speed_kmh,
            "t_ms": event.t_ms,
        }
        for event in emitted
    ]


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m simulation.vehicle.cli",
        description="Validate or replay synthetic scenario fixtures as JSON Lines.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("validate", "replay"):
        cmd = sub.add_parser(name)
        cmd.add_argument("paths", nargs="+", help="local synthetic JSON scenario fixture(s)")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "validate":
            lines = [_json_line(_validate(path)) for path in args.paths]
        else:
            lines = []
            for path in args.paths:
                lines.extend(_json_line(row) for row in _replay_lines(path))
        for line in lines:
            print(line)
        return 0
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
