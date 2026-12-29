from __future__ import annotations

import sys
import tempfile
import time
import unittest
from pathlib import Path

from tools.display_player import (
    BoundedFrameQueue,
    DisplayPlayerError,
    PlaybackPacer,
    QueueStreamWorker,
)
from tools.display_stream import encode_display_record


class Frame:
    def __init__(self, sequence: int, pts_seconds: float) -> None:
        self.sequence = sequence
        self.pts_seconds = pts_seconds


class FakeClock:
    def __init__(self, now: float = 0.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


class DisplayPlayerTests(unittest.TestCase):
    def test_repeated_pause_resume_fake_clock_and_controls(self) -> None:
        clock = FakeClock(10.0)
        frames = [Frame(index, index / 30.0) for index in range(3)]
        pacer = PlaybackPacer(frames, clock=clock)
        self.assertEqual(pacer.state, "paused")
        self.assertTrue(pacer.play())
        self.assertFalse(pacer.play())  # repeat play is harmless
        self.assertEqual([f.sequence for f in pacer.advance(10.0)], [0])
        clock.now = 10.01
        self.assertEqual(pacer.advance(), [])
        self.assertTrue(pacer.pause())
        self.assertFalse(pacer.pause())  # repeated pause is harmless
        self.assertAlmostEqual(pacer.paused_pts, 0.01, places=6)
        clock.now = 25.0
        self.assertEqual(pacer.advance(), [])
        self.assertTrue(pacer.play())  # resume uses current fake clock
        clock.now = 25.0 + 0.022
        self.assertEqual(pacer.advance(), [])
        clock.now = 25.0 + 0.024
        self.assertEqual([f.sequence for f in pacer.advance()], [1])
        clock.now = 25.0 + 0.04
        self.assertTrue(pacer.pause())
        self.assertAlmostEqual(pacer.paused_pts, 0.01 + 0.04, places=6)
        self.assertTrue(pacer.play())
        clock.now = 25.0 + 0.04 + 0.024
        self.assertEqual([f.sequence for f in pacer.advance()], [2])
        self.assertTrue(pacer.eof)
        self.assertEqual(pacer.state, "eof")
        self.assertEqual(pacer.late_dropped, 0)
        self.assertEqual(pacer.delivered_count, 3)
        self.assertFalse(pacer.play())
        self.assertIsNone(pacer.step(30.0))

        # Single-step and restart semantics on a fresh paused pacer.
        pacer2 = PlaybackPacer(frames, clock=FakeClock(0.0))
        self.assertEqual(pacer2.step(0.0).sequence, 0)
        self.assertEqual(pacer2.step(0.0).sequence, 1)
        self.assertEqual(pacer2.step(0.0).sequence, 2)
        self.assertIsNone(pacer2.step(0.0))
        self.assertTrue(pacer2.eof)
        self.assertTrue(pacer2.restart(0.0))
        self.assertFalse(pacer2.eof)
        self.assertEqual(pacer2.state, "paused")
        self.assertEqual(pacer2.restart_count, 1)
        self.assertEqual(pacer2.step(0.0).sequence, 0)
        pacer2.close()
        self.assertEqual(pacer2.state, "closed")
        self.assertFalse(pacer2.play())
        self.assertIsNone(pacer2.step())
        self.assertFalse(pacer2.restart())
        with self.assertRaises(DisplayPlayerError):
            PlaybackPacer(frames, max_late_seconds=-1)

    def test_bounded_late_catchup_and_stale_drop(self) -> None:
        frames = [Frame(index, index / 30.0) for index in range(5)]
        pacer = PlaybackPacer(frames, max_late_seconds=0.5)
        self.assertTrue(pacer.play(0.0))
        delivered = pacer.advance(0.2)
        self.assertEqual([frame.sequence for frame in delivered], [4])
        self.assertEqual(pacer.late_dropped, 4)
        self.assertTrue(pacer.eof)
        stale = PlaybackPacer(frames, max_late_seconds=0.05)
        self.assertTrue(stale.play(0.0))
        self.assertEqual(stale.advance(0.5), [])
        self.assertEqual(stale.late_dropped, 5)
        self.assertTrue(stale.eof)
        bounded = PlaybackPacer(frames, max_late_seconds=0.5)
        self.assertTrue(bounded.play(0.0))
        self.assertEqual([f.sequence for f in bounded.advance(0.0)], [0])
        # Only one frame is ever returned per advance tick.
        self.assertEqual([f.sequence for f in bounded.advance(0.2)], [4])

    def test_bounded_queue_drop_blocking_timeout_and_close(self) -> None:
        queue = BoundedFrameQueue(maxsize=2)
        self.assertEqual(queue.put("a")["queue_size"], 1)
        self.assertEqual(queue.put("b")["queue_size"], 2)
        dropped = queue.put("c")
        self.assertTrue(dropped["dropped"])
        self.assertEqual(dropped["total_dropped"], 1)
        self.assertEqual(queue.peak_size, 2)
        self.assertEqual(queue.get(), "b")
        self.assertEqual(queue.get(), "c")
        self.assertIsNone(queue.get(timeout=0.01))
        self.assertTrue(queue.put_blocking("d", timeout=0.01))
        queue.close()
        self.assertTrue(queue.is_closed())
        with self.assertRaises(DisplayPlayerError):
            queue.put("late")
        self.assertEqual(queue.get(timeout=0.01), "d")
        self.assertIsNone(queue.get(timeout=0.01))
        discarding = BoundedFrameQueue(maxsize=1)
        discarding.put("x")
        discarding.close(discard=True)
        self.assertEqual(discarding.qsize(), 0)
        self.assertIsNone(discarding.get(timeout=0.01))
        with self.assertRaises(DisplayPlayerError):
            BoundedFrameQueue(0)

    def test_worker_early_eof_and_stderr_backpressure(self) -> None:
        record = encode_display_record(
            2, 2, bytes(range(16)), sequence=0, pts_numerator=0, pts_denominator=1
        )
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "early.py"
            script.write_text(
                "import sys\n"
                f"sys.stdout.buffer.write(bytes.fromhex('{record.hex()}'))\n"
                "sys.stdout.buffer.flush()\n"
                "sys.stderr.buffer.write(b'E' * (256 * 1024))\n"
                "sys.stderr.buffer.flush()\n",
                encoding="utf-8",
            )
            queue = BoundedFrameQueue(maxsize=4)
            worker = QueueStreamWorker(
                [sys.executable, str(script)],
                queue=queue,
                expected_frames=3,
                timeout_s=5.0,
                max_stderr_bytes=1024,
            )
            worker.start()
            self.assertTrue(worker.wait_closed(timeout=4.0))
            status = worker.status()
            self.assertEqual(status["state"], "early_eof")
            self.assertTrue(status["early_eof"])
            self.assertFalse(status["timed_out"])
            self.assertEqual(status["decoded"], 1)
            self.assertTrue(status["stderr_truncated"])
            self.assertEqual(status["stderr_bytes"], 1024)
            self.assertEqual(status["returncode"], 0)
            first = queue.get(timeout=1.0)
            self.assertEqual(first.sequence, 0)
            self.assertIsNone(queue.get(timeout=0.1))
            worker.close()
            final = worker.status()
            self.assertTrue(final["closed"])
            self.assertEqual(final["returncode"], 0)

    def test_worker_child_timeout_and_cleanup(self) -> None:
        queue = BoundedFrameQueue(maxsize=2)
        worker = QueueStreamWorker(
            [sys.executable, "-c", "import time; time.sleep(30)"],
            queue=queue,
            expected_frames=1,
            timeout_s=0.25,
        )
        started = time.monotonic()
        worker.start()
        self.assertTrue(worker.wait_closed(timeout=3.0))
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 3.0)
        status = worker.status()
        self.assertTrue(status["timed_out"])
        self.assertEqual(status["state"], "timeout")
        self.assertEqual(status["error_code"], "timeout")
        worker.close()
        final = worker.status()
        self.assertTrue(final["closed"])
        self.assertIsNotNone(final["returncode"])
        self.assertLess(time.monotonic() - started, 3.0)

    def test_close_while_queue_is_full_is_bounded_and_cleans_child(self) -> None:
        record = encode_display_record(
            2, 2, bytes(range(16)), sequence=0, pts_numerator=0, pts_denominator=1
        )
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "hold.py"
            script.write_text(
                "import sys, time\n"
                f"sys.stdout.buffer.write(bytes.fromhex('{record.hex()}'))\n"
                "sys.stdout.buffer.flush()\n"
                "time.sleep(30)\n",
                encoding="utf-8",
            )
            queue = BoundedFrameQueue(maxsize=1)
            worker = QueueStreamWorker(
                [sys.executable, str(script)],
                queue=queue,
                expected_frames=1,
                timeout_s=10.0,
            )
            worker.start()
            deadline = time.monotonic() + 3.0
            while queue.qsize() < 1 and time.monotonic() < deadline:
                time.sleep(0.01)
            self.assertEqual(queue.qsize(), 1)
            started = time.monotonic()
            worker.close()
            self.assertLess(time.monotonic() - started, 2.5)
            status = worker.status()
            self.assertTrue(status["closed"])
            self.assertEqual(queue.qsize(), 0)
            self.assertIsNotNone(status["returncode"])
            self.assertEqual(status["state"], "closed")


if __name__ == "__main__":
    unittest.main()
