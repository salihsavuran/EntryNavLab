from __future__ import annotations

import hashlib
import io
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path

from tools.display_video import (
    VIDEO_FPS_DEN,
    VIDEO_FPS_NUM,
    VIDEO_FRAME_COUNT,
    VIDEO_HEIGHT,
    VIDEO_WIDTH,
    DisplayVideoError,
    decode_clip_frames,
    generate_ffv1_clip,
    probe_clip,
    read_rgba_frames_from_stream,
    synthetic_video_frame,
    synthetic_video_frames,
    verify_decoded_against_reference,
    video_pixel_reference,
)

ROOT = Path(__file__).resolve().parents[1]


def make_script(directory: Path, name: str, body: str) -> Path:
    path = directory / name
    path.write_text(f"#!{sys.executable}\n" + body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


class DisplayVideoTests(unittest.TestCase):
    def test_synthetic_video_reference_matches_builder_and_is_asymmetric(self) -> None:
        self.assertEqual(VIDEO_WIDTH, 800)
        self.assertEqual(VIDEO_HEIGHT, 480)
        self.assertEqual(VIDEO_FRAME_COUNT, 3)
        self.assertEqual((VIDEO_FPS_NUM, VIDEO_FPS_DEN), (30, 1))
        for frame_index in range(3):
            frame = synthetic_video_frame(frame_index)
            self.assertEqual(len(frame), 800 * 480 * 4)
            for x, y in (
                (10, 10),
                (790, 10),
                (10, 470),
                (790, 470),
                (220, 50),
                (300, 128),
                (80 + frame_index * 250 + 5, 205),
                (650, 350),
            ):
                offset = (y * 800 + x) * 4
                expected = bytes(video_pixel_reference(x, y, frame_index))
                self.assertEqual(frame[offset : offset + 4], expected, (frame_index, x, y))
        frames = synthetic_video_frames()
        self.assertEqual(len(frames), 3)
        self.assertEqual(len({hashlib.sha256(f).hexdigest() for f in frames}), 3)
        self.assertEqual(
            frames[0][(10 * 800 + 10) * 4 : (10 * 800 + 10) * 4 + 4],
            bytes(video_pixel_reference(10, 10, 0)),
        )
        with self.assertRaises(DisplayVideoError):
            video_pixel_reference(0, 0, 3)
        with self.assertRaises(DisplayVideoError):
            synthetic_video_frames(2)

    def test_generate_probe_decode_lossless_and_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            first = generate_ffv1_clip(base, filename="first.mkv")
            second = generate_ffv1_clip(base, filename="second.mkv")
            self.assertTrue(first.path.is_file())
            self.assertEqual(first.file_bytes, 8415)
            self.assertEqual(first.container_sha256, second.container_sha256)
            self.assertEqual(first.path.read_bytes(), second.path.read_bytes())
            public = first.to_public_dict()
            self.assertEqual(public["schema"], "entrynav-display-video/v1")
            self.assertNotIn(str(base), json.dumps(public, sort_keys=True))
            self.assertNotIn("path", public)
            probe = probe_clip(first.path)
            self.assertEqual(probe["status"], "passed", probe)
            self.assertTrue(probe["ok"])
            self.assertEqual(probe["codec"], "ffv1")
            self.assertIn("matroska", probe["format_name"])
            self.assertEqual(probe["width"], 800)
            self.assertEqual(probe["height"], 480)
            self.assertEqual(probe["r_frame_rate"], "30/1")
            self.assertEqual(probe["avg_frame_rate"], "30/1")
            self.assertEqual(probe["frame_count"], 3)
            self.assertEqual(len(probe["timestamps"]), 3)
            self.assertEqual(probe["timestamps"][0]["pts_fraction"], "0")
            for index, ts in enumerate(probe["timestamps"]):
                self.assertEqual(ts["index"], index)
                self.assertLessEqual(ts["delta_seconds"], 0.001)
            failed_probe = probe_clip(first.path, expected_width=799)
            self.assertEqual(failed_probe["status"], "failed")
            self.assertIn("dimensions_mismatch", failed_probe["errors"])

            decoded = decode_clip_frames(first.path)
            self.assertEqual(decoded.frame_count, 3)
            self.assertEqual((decoded.width, decoded.height), (800, 480))
            self.assertEqual(decoded.stderr, "")
            self.assertFalse(decoded.stderr_truncated)
            self.assertIn(
                "host_ffmpeg_decode_only_not_arm_rendering",
                decoded.to_public_dict()["pipeline_stage"],
            )
            self.assertEqual(
                decoded.frame_hashes, list(first.reference_frame_sha256)
            )
            self.assertEqual(
                decoded.nominal_timestamps, ["0", "1/30", "1/15"]
            )
            verification = verify_decoded_against_reference(
                decoded, synthetic_video_frames()
            )
            self.assertTrue(verification["ok"])
            self.assertEqual(verification["status"], "passed")
            self.assertTrue(all(frame["exact_match"] for frame in verification["frames"]))
            self.assertIn(
                "host_ffmpeg_decode_not_arm_rendering",
                verification["pipeline_stage"],
            )

            with self.assertRaises(DisplayVideoError) as caught:
                generate_ffv1_clip(base, filename="first.mkv")
            self.assertEqual(caught.exception.code, "output_exists")
            with self.assertRaises(DisplayVideoError) as caught:
                generate_ffv1_clip(base, filename="missing.mkv", ffmpeg=str(base / "no-ffmpeg"))
            self.assertEqual(caught.exception.code, "missing_ffmpeg")
            with self.assertRaises(DisplayVideoError) as caught:
                probe_clip(base / "missing.mkv")
            self.assertEqual(caught.exception.code, "missing_clip")

    def test_bounded_rgba_stream_truncation_excess_and_early_eof(self) -> None:
        frame_a = bytes(range(8))
        frame_b = bytes(range(8, 16))
        self.assertEqual(
            read_rgba_frames_from_stream(
                io.BytesIO(frame_a + frame_b),
                width=2,
                height=1,
                max_frames=2,
                expected_frames=2,
            ),
            (frame_a, frame_b),
        )
        with self.assertRaises(DisplayVideoError) as caught:
            read_rgba_frames_from_stream(
                io.BytesIO(frame_a + frame_b[:3]),
                width=2,
                height=1,
                max_frames=2,
                expected_frames=2,
            )
        self.assertEqual(caught.exception.code, "truncated_frame")
        with self.assertRaises(DisplayVideoError) as caught:
            read_rgba_frames_from_stream(
                io.BytesIO(frame_a + frame_b),
                width=2,
                height=1,
                max_frames=1,
                expected_frames=1,
            )
        self.assertEqual(caught.exception.code, "excessive_frames")
        with self.assertRaises(DisplayVideoError) as caught:
            read_rgba_frames_from_stream(
                io.BytesIO(frame_a),
                width=2,
                height=1,
                max_frames=2,
                expected_frames=2,
            )
        self.assertEqual(caught.exception.code, "early_eof")
        with self.assertRaises(DisplayVideoError) as caught:
            read_rgba_frames_from_stream(
                io.BytesIO(b""), width=801, height=1, max_frames=1
            )
        self.assertEqual(caught.exception.code, "oversized")

    def test_fake_ffmpeg_truncated_early_backpressure_and_timeout(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            clip = base / "dummy.mkv"
            clip.write_bytes(b"placeholder")
            frame_a = bytes(range(8))
            truncated = make_script(
                base,
                "ffmpeg_truncated",
                "import sys\nsys.stdout.buffer.write(bytes(range(3)))\nsys.stdout.buffer.flush()\n",
            )
            with self.assertRaises(DisplayVideoError) as caught:
                decode_clip_frames(
                    clip, width=2, height=1, expected_frames=1, ffmpeg=str(truncated)
                )
            self.assertEqual(caught.exception.code, "truncated_frame")

            early = make_script(
                base,
                "ffmpeg_early",
                f"import sys\nsys.stdout.buffer.write(bytes.fromhex('{frame_a.hex()}'))\nsys.stdout.buffer.flush()\n",
            )
            with self.assertRaises(DisplayVideoError) as caught:
                decode_clip_frames(
                    clip, width=2, height=1, expected_frames=2, ffmpeg=str(early)
                )
            self.assertEqual(caught.exception.code, "early_eof")

            backpressure = make_script(
                base,
                "ffmpeg_stderr",
                f"import sys\nsys.stdout.buffer.write(bytes.fromhex('{frame_a.hex()}'))\nsys.stdout.buffer.flush()\nsys.stderr.buffer.write(b'X'*(256*1024))\nsys.stderr.buffer.flush()\n",
            )
            started = time.monotonic()
            decoded = decode_clip_frames(
                clip,
                width=2,
                height=1,
                expected_frames=1,
                max_stderr_bytes=1024,
                timeout_s=10.0,
                ffmpeg=str(backpressure),
            )
            self.assertLess(time.monotonic() - started, 5.0)
            self.assertEqual(decoded.frames, (frame_a,))
            self.assertTrue(decoded.stderr_truncated)
            self.assertEqual(len(decoded.stderr), 1024)

            hanging = make_script(
                base,
                "ffmpeg_hanging",
                "import time\ntime.sleep(30)\n",
            )
            started = time.monotonic()
            with self.assertRaises(DisplayVideoError) as caught:
                decode_clip_frames(
                    clip,
                    width=2,
                    height=1,
                    expected_frames=1,
                    timeout_s=0.25,
                    ffmpeg=str(hanging),
                )
            self.assertEqual(caught.exception.code, "decode_timeout")
            self.assertLess(time.monotonic() - started, 3.0)


if __name__ == "__main__":
    unittest.main()
