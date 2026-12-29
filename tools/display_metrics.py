"""Display pipeline counters and separate headless/GUI metrics reports.

Nominal 30 fps source timing is kept separate from measured throughput.
Unavailable measurements (for example displayed frames in a headless run or an
unrun GUI check) are JSON null with explicit names.  No hardware extrapolation
is made.  Timing data is separate from deterministic evidence.
"""
from __future__ import annotations

import time
from fractions import Fraction
from typing import Any, Callable

METRICS_SCHEMA = "entrynav-display-metrics/v1"
COUNT_FIELDS = (
    "produced",
    "decoded",
    "submitted",
    "rendered",
    "displayed",
    "dropped",
)
TIMING_FIELDS = ("elapsed_s", "queue_peak", "measured_throughput_fps")


class DisplayMetricsError(ValueError):
    """Raised for invalid metrics configuration/counter calls."""


class DisplayMetrics:
    """Thread-safe-ish counter bundle for headless or GUI pipeline runs."""

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        source_fps: Fraction = Fraction(30, 1),
        display_available: bool = False,
    ) -> None:
        if not isinstance(source_fps, Fraction) or source_fps <= 0:
            raise DisplayMetricsError("source_fps must be a positive Fraction")
        self.clock = clock
        self.source_fps = source_fps
        self.display_available = bool(display_available)
        self._start = float(clock())
        self._stop: float | None = None
        self.counts: dict[str, int] = {field: 0 for field in COUNT_FIELDS}
        self.queue_peak = 0

    def _record(self, field: str, count: int = 1) -> None:
        if field not in COUNT_FIELDS:
            raise DisplayMetricsError(f"unknown metrics field {field}")
        if isinstance(count, bool) or not isinstance(count, int) or count < 0:
            raise DisplayMetricsError("count must be a non-negative integer")
        self.counts[field] += count

    def record_produced(self, count: int = 1) -> None:
        self._record("produced", count)

    def record_decoded(self, count: int = 1) -> None:
        self._record("decoded", count)

    def record_submitted(self, count: int = 1) -> None:
        self._record("submitted", count)

    def record_rendered(self, count: int = 1) -> None:
        self._record("rendered", count)

    def record_displayed(self, count: int = 1) -> None:
        self._record("displayed", count)

    def record_dropped(self, count: int = 1) -> None:
        self._record("dropped", count)

    def update_queue_peak(self, size: int) -> None:
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            raise DisplayMetricsError("queue size must be a non-negative integer")
        self.queue_peak = max(self.queue_peak, size)

    def stop(self) -> float:
        if self._stop is None:
            self._stop = float(self.clock())
        elapsed = self._stop - self._start
        if elapsed < 0:
            raise DisplayMetricsError("clock moved backwards")
        return elapsed

    def elapsed_s(self) -> float:
        if self._stop is not None:
            elapsed = self._stop - self._start
        else:
            elapsed = float(self.clock()) - self._start
        if elapsed < 0:
            raise DisplayMetricsError("clock moved backwards")
        return round(elapsed, 6)

    def snapshot(self) -> dict[str, Any]:
        elapsed = self.elapsed_s()
        counts: dict[str, int | None] = {
            field: self.counts[field] for field in COUNT_FIELDS
        }
        unavailable: list[str] = []
        if not self.display_available:
            counts["displayed"] = None
            unavailable.append("displayed")
        throughput: dict[str, float | None] = {}
        for field in ("produced", "decoded", "submitted", "rendered", "displayed"):
            value = counts.get(field)
            if value is None or elapsed <= 0:
                throughput[field] = None
            else:
                throughput[field] = round(value / elapsed, 6)
        return {
            "produced": counts["produced"],
            "decoded": counts["decoded"],
            "submitted": counts["submitted"],
            "rendered": counts["rendered"],
            "displayed": counts["displayed"],
            "dropped": counts["dropped"],
            "elapsed_s": elapsed,
            "queue_peak": self.queue_peak,
            "measured_throughput_fps": throughput,
            "source_timing_fps": f"{self.source_fps.numerator}/{self.source_fps.denominator}",
            "unavailable": sorted(unavailable),
            "display_available": self.display_available,
        }


def unavailable_gui_measurements(*, note: str = "GUI result not measured in headless run") -> dict[str, Any]:
    """Explicit null GUI record; no fabricated counts or timing."""
    return {
        "produced": None,
        "decoded": None,
        "submitted": None,
        "rendered": None,
        "displayed": None,
        "dropped": None,
        "elapsed_s": None,
        "queue_peak": None,
        "measured_throughput_fps": None,
        "source_timing_fps": None,
        "unavailable": [
            *COUNT_FIELDS,
            *TIMING_FIELDS,
        ],
        "display_available": False,
        "note": note,
    }


def build_metrics_report(
    headless: dict[str, Any],
    gui: dict[str, Any] | None = None,
    *,
    source_fps: Fraction = Fraction(30, 1),
) -> dict[str, Any]:
    """Combine separate headless/GUI snapshots with no hardware extrapolation."""
    if not isinstance(source_fps, Fraction) or source_fps <= 0:
        raise DisplayMetricsError("source_fps must be a positive Fraction")
    gui_record = (
        gui
        if gui is not None
        else unavailable_gui_measurements()
    )
    # Keep unavailable measured fields explicitly null if omitted in gui dict.
    normalized_gui: dict[str, Any] = {}
    for field in (*COUNT_FIELDS, *TIMING_FIELDS[:2]):
        normalized_gui[field] = gui_record.get(field)
    normalized_gui["measured_throughput_fps"] = gui_record.get(
        "measured_throughput_fps"
    )
    normalized_gui["source_timing_fps"] = gui_record.get("source_timing_fps")
    normalized_gui["unavailable"] = list(gui_record.get("unavailable", []))
    normalized_gui["display_available"] = bool(
        gui_record.get("display_available", False)
    )
    if "note" in gui_record:
        normalized_gui["note"] = gui_record["note"]
    return {
        "schema": METRICS_SCHEMA,
        "source_timing": {
            "nominal_fps": f"{source_fps.numerator}/{source_fps.denominator}",
            "basis": "source container/stream metadata; not measured throughput",
        },
        "headless": headless,
        "gui": normalized_gui,
        "timing_is_separate_from_deterministic_evidence": True,
        "hardware_extrapolation": False,
        "notes": [
            "Nominal 30 fps source timing is not evidence of measured throughput or hardware capability.",
            "Unavailable measurements are JSON null and listed in each section's unavailable array.",
            "Headless and GUI results are separate; no hardware extrapolation is performed.",
        ],
    }
