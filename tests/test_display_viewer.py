from __future__ import annotations

import base64
import dataclasses
import hashlib
import json
import subprocess
import sys
import unittest
from pathlib import Path

from tools.display_player import BoundedFrameQueue, PlaybackPacer
from tools.display_stream import decode_display_stream, encode_display_record
from tools.display_viewer import (
    DisplayViewerController,
    DisplayViewerError,
    FrameImageAdapter,
    decode_png_for_test,
    rgba_to_png,
)

ROOT = Path(__file__).resolve().parents[1]


def make_record(sequence: int = 0, pts_num: int = 0, pts_den: int = 1, color: int = 10):
    pixels = bytes([color, color + 1, color + 2, 255] * 4)
    data = encode_display_record(
        2,
        2,
        pixels,
        sequence=0,
        pts_numerator=0,
        pts_denominator=1,
    )
    record = decode_display_stream(data)[0]
    return dataclasses.replace(
        record,
        sequence=sequence,
        pts_numerator=pts_num,
        pts_denominator=pts_den,
    )


class FakeImage:
    def __init__(self, counter: int, kwargs: dict) -> None:
        self.counter = counter
        self.kwargs = kwargs


class FakePhotoFactory:
    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.images: list[FakeImage] = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        image = FakeImage(len(self.images), kwargs)
        self.images.append(image)
        return image


class FakeImageArea:
    def __init__(self) -> None:
        self.images: list[FakeImage] = []

    def set_image(self, image) -> None:
        self.images.append(image)


class FakeText:
    def __init__(self, initial: str = "") -> None:
        self.text = initial
        self.history: list[str] = []

    def set_text(self, text: str) -> None:
        self.text = text
        self.history.append(text)


class DisplayViewerTests(unittest.TestCase):
    def test_png_adapter_is_deterministic_and_preserves_rgba(self) -> None:
        record0 = make_record(0, 0, 1, color=10)
        record1 = make_record(0, 0, 1, color=200)
        pixels = record0.pixels
        png = rgba_to_png(2, 2, pixels)
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
        self.assertEqual(png, rgba_to_png(2, 2, pixels))
        decoded = decode_png_for_test(png)
        self.assertEqual(decoded["width"], 2)
        self.assertEqual(decoded["height"], 2)
        self.assertEqual(decoded["pixels"], pixels)
        self.assertNotEqual(png, rgba_to_png(2, 2, record1.pixels))
        with self.assertRaises(DisplayViewerError):
            rgba_to_png(2, 2, bytes(15))
        with self.assertRaises(DisplayViewerError):
            rgba_to_png(801, 1, bytes(801 * 4))
        with self.assertRaises(DisplayViewerError):
            rgba_to_png(0, 1, b"")

        factory = FakePhotoFactory()
        adapter = FrameImageAdapter(factory)
        image = adapter.render(record0)
        self.assertIsInstance(image, FakeImage)
        self.assertEqual(adapter.rendered_count, 1)
        self.assertEqual(len(factory.calls), 1)
        call = factory.calls[0]
        self.assertEqual(call["format"], "png")
        self.assertEqual(base64.b64decode(call["data"]), png)
        self.assertEqual(adapter.current_image, image)
        self.assertEqual(adapter.last_png_sha256, hashlib.sha256(png).hexdigest())
        self.assertEqual(decode_png_for_test(base64.b64decode(adapter.encode_for_tk(record0)))["pixels"], pixels)
        with self.assertRaises(DisplayViewerError):
            adapter.render(object())

    def test_bounded_queue_and_fake_widgets_label_sources_and_drop_oldest(self) -> None:
        queue = BoundedFrameQueue(maxsize=2)
        factory = FakePhotoFactory()
        adapter = FrameImageAdapter(factory)
        image_area = FakeImageArea()
        status = FakeText()
        mode_label = FakeText()
        source_label = FakeText()
        controller = DisplayViewerController(
            queue,
            adapter,
            image_area=image_area,
            status_label=status,
            mode_label=mode_label,
            source_label=source_label,
            mode="probe",
        )
        self.assertIn("probe", mode_label.text)
        self.assertIn("synthetic", source_label.text)
        self.assertIn("ARM", source_label.text)
        self.assertIsNot(status, mode_label)
        self.assertIsNot(status, source_label)
        records = [make_record(0, 0, 1, 10), make_record(1, 1, 30, 40), make_record(2, 2, 30, 80)]
        self.assertEqual(queue.put(records[0])["queue_size"], 1)
        self.assertEqual(queue.put(records[1])["queue_size"], 2)
        self.assertTrue(queue.put(records[2])["dropped"])
        self.assertEqual(queue.total_dropped, 1)
        self.assertEqual(queue.peak_size, 2)
        self.assertTrue(controller.poll(timeout=0.0))
        self.assertEqual(controller.last_record.sequence, 1)
        self.assertTrue(controller.poll(timeout=0.0))
        self.assertEqual(controller.last_record.sequence, 2)
        self.assertFalse(controller.poll(timeout=0.0))
        self.assertEqual(controller.rendered_count, 2)
        self.assertEqual(controller.displayed_count, 2)
        self.assertEqual(len(image_area.images), 2)
        self.assertEqual(adapter.rendered_count, 2)
        self.assertIn("seq=2", status.text)
        self.assertIn("displayed=2", status.text)
        self.assertIn("top-left", status.text)
        self.assertEqual(factory.calls[0]["format"], "png")

    def test_video_mode_labels_and_controls_with_pacer_and_fake_widgets(self) -> None:
        factory = FakePhotoFactory()
        adapter = FrameImageAdapter(factory)
        image_area = FakeImageArea()
        status = FakeText()
        mode_label = FakeText()
        source_label = FakeText()
        queue = BoundedFrameQueue(maxsize=2)
        records = [make_record(0, 0, 30, 10), make_record(1, 1, 30, 50)]
        pacer = PlaybackPacer(records)
        controller = DisplayViewerController(
            queue,
            adapter,
            image_area=image_area,
            status_label=status,
            mode_label=mode_label,
            source_label=source_label,
            mode="video",
            pacer=pacer,
        )
        self.assertIn("video", mode_label.text)
        self.assertIn("FFV1", source_label.text)
        self.assertIn("synthetic", source_label.text)
        self.assertTrue(controller.play())
        self.assertIn("playing", status.text)
        controller.pause()
        self.assertIn("paused", status.text)
        self.assertTrue(controller.restart())
        self.assertIn("restart", status.text)
        frame = controller.single_step()
        self.assertEqual(frame.sequence, 0)
        self.assertEqual(controller.displayed_count, 1)
        self.assertIn("seq=0", status.text)
        self.assertTrue(controller.play())
        self.assertTrue(controller.pause())
        controller.close()
        self.assertTrue(controller.closed)
        self.assertEqual(pacer.state, "closed")
        self.assertTrue(queue.is_closed())
        self.assertIn("closed", status.text)
        with self.assertRaises(DisplayViewerError):
            DisplayViewerController(
                queue,
                adapter,
                image_area=image_area,
                status_label=status,
                mode_label=mode_label,
                source_label=source_label,
                mode="invalid",
            )

    def test_import_and_cli_do_not_open_display(self) -> None:
        imported = subprocess.run(
            [
                sys.executable,
                "-c",
                "import sys, tools.display_viewer as v; "
                "print('tkinter' in sys.modules); print(v.DISPLAY_WIDTH, v.DISPLAY_HEIGHT)",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(imported.returncode, 0, imported.stderr)
        self.assertEqual(imported.stdout.strip().splitlines(), ["False", "800 480"])
        help_run = subprocess.run(
            [sys.executable, "-m", "tools.display_viewer", "--help"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=20,
        )
        self.assertEqual(help_run.returncode, 0, help_run.stderr)
        self.assertIn("Host Tk viewer", help_run.stdout)
        source = (ROOT / "tools/display_viewer.py").read_text(encoding="utf-8")
        self.assertIn("width=DISPLAY_WIDTH", source)
        self.assertIn("height=DISPLAY_HEIGHT", source)
        self.assertTrue("parse_known_args" in source or "argparse" in source)
        self.assertIn("QueueStreamWorker", source)
        self.assertIn("BoundedFrameQueue", source)


if __name__ == "__main__":
    unittest.main()
