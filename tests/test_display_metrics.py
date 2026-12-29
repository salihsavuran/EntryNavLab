from __future__ import annotations

import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from tools.display_metrics import (
    METRICS_SCHEMA,
    DisplayMetrics,
    DisplayMetricsError,
    build_metrics_report,
    unavailable_gui_measurements,
)
from tools.display_player import BoundedFrameQueue, QueueStreamWorker
from tools.display_stream import decode_display_stream, encode_display_record
from tools.display_viewer import DisplayViewerController, FrameImageAdapter


class FakeClock:
    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class FakeImageArea:
    def __init__(self) -> None:
        self.images = []

    def set_image(self, image) -> None:
        self.images.append(image)


class FakeText:
    def __init__(self) -> None:
        self.text = ""

    def set_text(self, text: str) -> None:
        self.text = text


class FakePhotoFactory:
    def __call__(self, **kwargs):
        return kwargs


class DisplayMetricsTests(unittest.TestCase):
    def test_headless_counts_elapsed_queue_peak_and_null_displayed(self) -> None:
        clock = FakeClock(10.0)
        metrics = DisplayMetrics(
            clock=clock, source_fps=Fraction(30, 1), display_available=False
        )
        metrics.record_produced(3)
        metrics.record_decoded(3)
        metrics.record_submitted(3)
        metrics.record_rendered(3)
        metrics.record_dropped(1)
        metrics.record_displayed(3)
        metrics.update_queue_peak(2)
        metrics.update_queue_peak(1)
        clock.now = 12.5
        self.assertEqual(metrics.stop(), 2.5)
        snapshot = metrics.snapshot()
        self.assertEqual(snapshot["produced"], 3)
        self.assertEqual(snapshot["decoded"], 3)
        self.assertEqual(snapshot["submitted"], 3)
        self.assertEqual(snapshot["rendered"], 3)
        self.assertIsNone(snapshot["displayed"])
        self.assertEqual(snapshot["dropped"], 1)
        self.assertEqual(snapshot["elapsed_s"], 2.5)
        self.assertEqual(snapshot["queue_peak"], 2)
        self.assertEqual(snapshot["unavailable"], ["displayed"])
        self.assertEqual(snapshot["source_timing_fps"], "30/1")
        self.assertEqual(snapshot["measured_throughput_fps"]["produced"], 1.2)
        self.assertIsNone(snapshot["measured_throughput_fps"]["displayed"])

        report = build_metrics_report(snapshot)
        self.assertEqual(report["schema"], METRICS_SCHEMA)
        self.assertEqual(report["source_timing"]["nominal_fps"], "30/1")
        self.assertIn("not measured throughput", report["source_timing"]["basis"])
        self.assertEqual(report["headless"]["produced"], 3)
        self.assertIsNone(report["headless"]["displayed"])
        for field in (
            "produced",
            "decoded",
            "submitted",
            "rendered",
            "displayed",
            "dropped",
            "elapsed_s",
            "queue_peak",
            "measured_throughput_fps",
        ):
            self.assertIsNone(report["gui"][field])
        self.assertIn("displayed", report["gui"]["unavailable"])
        self.assertTrue(report["timing_is_separate_from_deterministic_evidence"])
        self.assertFalse(report["hardware_extrapolation"])

    def test_gui_metrics_separate_and_source_timing_not_measured_throughput(self) -> None:
        headless_clock = FakeClock(0.0)
        headless = DisplayMetrics(clock=headless_clock, display_available=False)
        headless.record_produced(3)
        headless_clock.now = 3.0
        headless.stop()
        gui_clock = FakeClock(100.0)
        gui = DisplayMetrics(
            clock=gui_clock, source_fps=Fraction(30, 1), display_available=True
        )
        gui.record_produced(3)
        gui.record_decoded(3)
        gui.record_submitted(3)
        gui.record_rendered(3)
        gui.record_displayed(3)
        gui.record_dropped(0)
        gui.update_queue_peak(1)
        gui_clock.now = 102.0
        gui.stop()
        gui_snapshot = gui.snapshot()
        self.assertEqual(gui_snapshot["displayed"], 3)
        self.assertEqual(gui_snapshot["unavailable"], [])
        self.assertEqual(gui_snapshot["elapsed_s"], 2.0)
        self.assertEqual(gui_snapshot["measured_throughput_fps"]["displayed"], 1.5)
        self.assertEqual(gui_snapshot["source_timing_fps"], "30/1")
        self.assertNotEqual(
            gui_snapshot["measured_throughput_fps"]["displayed"], 30.0
        )
        report = build_metrics_report(headless.snapshot(), gui_snapshot)
        self.assertEqual(report["headless"]["produced"], 3)
        self.assertEqual(report["gui"]["produced"], 3)
        self.assertEqual(report["gui"]["displayed"], 3)
        self.assertEqual(report["gui"]["measured_throughput_fps"]["displayed"], 1.5)
        self.assertFalse(report["hardware_extrapolation"])
        unavailable = unavailable_gui_measurements(note="not run")
        self.assertEqual(unavailable["note"], "not run")
        self.assertTrue(all(unavailable[field] is None for field in ("produced", "displayed", "elapsed_s")))

    def test_metrics_input_validation_and_backwards_clock(self) -> None:
        with self.assertRaises(DisplayMetricsError):
            DisplayMetrics(source_fps=Fraction(0, 1))
        metrics = DisplayMetrics(clock=FakeClock(5.0))
        with self.assertRaises(DisplayMetricsError):
            metrics.record_produced(-1)
        with self.assertRaises(DisplayMetricsError):
            metrics.update_queue_peak(-1)
        clock = FakeClock(5.0)
        bad = DisplayMetrics(clock=clock)
        clock.now = 4.0
        with self.assertRaises(DisplayMetricsError):
            bad.elapsed_s()
        with self.assertRaises(DisplayMetricsError):
            build_metrics_report(metrics.snapshot(), source_fps=Fraction(0, 1))

    def test_controller_and_worker_collect_metrics(self) -> None:
        clock = FakeClock(0.0)
        gui_metrics = DisplayMetrics(clock=clock, display_available=True)
        queue = BoundedFrameQueue(maxsize=1)
        adapter = FrameImageAdapter(FakePhotoFactory())
        record = decode_display_stream(
            encode_display_record(2, 2, bytes(range(16)), sequence=0)
        )[0]
        controller = DisplayViewerController(
            queue,
            adapter,
            image_area=FakeImageArea(),
            status_label=FakeText(),
            mode_label=FakeText(),
            source_label=FakeText(),
            metrics=gui_metrics,
        )
        self.assertTrue(controller.display_record(record))
        self.assertEqual(gui_metrics.counts["rendered"], 1)
        self.assertEqual(gui_metrics.counts["displayed"], 1)

        script_record = encode_display_record(2, 2, bytes(range(16)), sequence=0)
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "one.py"
            script.write_text(
                "import sys\n"
                f"sys.stdout.buffer.write(bytes.fromhex('{script_record.hex()}'))\n"
                "sys.stdout.buffer.flush()\n",
                encoding="utf-8",
            )
            worker_metrics = DisplayMetrics(clock=FakeClock(0.0), display_available=False)
            worker_queue = BoundedFrameQueue(maxsize=1)
            worker = QueueStreamWorker(
                [sys.executable, str(script)],
                queue=worker_queue,
                expected_frames=1,
                timeout_s=5.0,
                metrics=worker_metrics,
            )
            worker.start()
            self.assertTrue(worker.wait_closed(timeout=4.0))
            worker.close()
            snapshot = worker_metrics.snapshot()
            self.assertEqual(snapshot["produced"], 1)
            self.assertEqual(snapshot["decoded"], 1)
            self.assertEqual(snapshot["submitted"], 1)
            self.assertEqual(snapshot["dropped"], 0)
            self.assertEqual(snapshot["queue_peak"], 1)
            self.assertIsNone(snapshot["displayed"])


if __name__ == "__main__":
    unittest.main()
