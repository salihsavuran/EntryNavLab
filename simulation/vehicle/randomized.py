"""Seeded synthetic schedule generators for deterministic testing.

All schedules are synthetic lab inputs (no vehicle identifiers, network or
external randomness). The same seed always produces identical records/text.
"""
from __future__ import annotations

import json
import random
from typing import Any

_MALFORMED_KINDS = 10


def valid_records(seed: int, count: int = 100) -> list[dict[str, Any]]:
    """Generate deterministic valid scenario records for ``seed`` and count."""
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    if isinstance(count, bool) or not isinstance(count, int) or count < 1:
        raise ValueError("count must be a positive integer")
    rng = random.Random(seed)
    records: list[dict[str, Any]] = []
    t_ms = rng.randrange(0, 25)
    for index in range(count):
        if index:
            t_ms += rng.randrange(1, 500)
        ignition = bool(rng.randrange(0, 2))
        if ignition:
            speed = rng.randrange(0, 161)
            rpm = rng.randrange(800, 5001)
        else:
            speed = 0
            rpm = 0
        records.append(
            {
                "t_ms": t_ms,
                "ignition": ignition,
                "speed_kmh": speed,
                "rpm": rpm,
            }
        )
    return records


def generate_valid_json(seed: int, count: int = 100) -> str:
    """Return canonical-ish JSON text for a deterministic valid schedule."""
    return json.dumps(valid_records(seed, count), separators=(",", ":"), sort_keys=True)


def malformed_kind(seed: int) -> int:
    return seed % _MALFORMED_KINDS


def generate_malformed_json(seed: int) -> str:
    """Return deterministic malformed scenario JSON for ``seed``."""
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    kind = malformed_kind(seed)
    base = {"t_ms": 10, "ignition": True, "speed_kmh": 20, "rpm": 1200}
    if kind == 0:
        return "["
    if kind == 1:
        return "[]"
    if kind == 2:
        record = dict(base)
        del record["rpm"]
        return json.dumps([record])
    if kind == 3:
        record = dict(base, extra=1)
        return json.dumps([record])
    if kind == 4:
        record = dict(base, ignition=1)
        return json.dumps([record])
    if kind == 5:
        record = dict(base, speed_kmh=-1)
        return json.dumps([record])
    if kind == 6:
        return json.dumps([base, dict(base)])
    if kind == 7:
        return '[{"t_ms":10,"ignition":true,"speed_kmh":20,"rpm":1200,"rpm":1300}]'
    if kind == 8:
        return json.dumps(base)
    record = dict(base, t_ms=True)
    return json.dumps([record])
