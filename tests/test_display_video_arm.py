from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from tools.display_arm import (
    EXPECTED_STDOUT_BYTES,
    run_video_validation,
    validate_video_stdout,
)
from tools.display_stream import encode_display_record
from tools.display_video import (
    VIDEO_HEIGHT,
    VIDEO_WIDTH,
    synthetic_video_frames,
)

ROOT = Path(__file__).resolve().parents[1]


def build_stream(frames, *, swap_channels=False, flip_second=False, corrupt_last=False) -> bytes:
    records = []
    for index, frame in enumerate(frames):
        pixels = bytearray(frame)
        if swap_channels and index == 0:
            for offset in range(0, len(pixels), 4):
                pixels[offset], pixels[offset + 2] = pixels[offset + 2], pixels[offset]
        if flip_second and index == 1:
            row_bytes = VIDEO_WIDTH * 4
            flipped = bytearray(len(pixels))
            for y in range(VIDEO_HEIGHT):
                source = (VIDEO_HEIGHT - 1 - y) * row_bytes
                target = y * row_bytes
                flipped[target : target + row_bytes] = pixels[source : source + row_bytes]
            pixels = flipped
        if corrupt_last and index == 2:
            pixels[100] ^= 0xFF
        records.append(
            encode_display_record(
                VIDEO_WIDTH,
                VIDEO_HEIGHT,
                bytes(pixels),
                sequence=index,
                pts_numerator=index,
                pts_denominator=30,
            )
        )
    return b"".join(records)


class DisplayVideoArmTests(unittest.TestCase):
    def test_actual_arm_texture_upload_three_frames_samples_and_final(self) -> None:
        frames = synthetic_video_frames()
        with tempfile.TemporaryDirectory() as folder:
            result = run_video_validation(Path(folder) / "run", input_frames=frames)
            self.assertEqual(result["status"], "passed", result)
            self.assertIsNone(result["error_code"])
            self.assertEqual(result["pipeline_stage"], "arm_gles2_texture_render")
            self.assertEqual(result["build"]["status"], "built")
            self.assertTrue(result["probe_executed"])
            run = result["run"]
            self.assertEqual(run["returncode"], 0)
            self.assertFalse(run["timed_out"])
            self.assertFalse(run["output_limit_exceeded"])
            self.assertEqual(run["stdout_length"], EXPECTED_STDOUT_BYTES)
            self.assertEqual(run["input_bytes"], len(b"".join(frames)))
            verification = result["verification"]
            self.assertTrue(verification["ok"])
            self.assertEqual(verification["texture_filter"], "GL_NEAREST")
            self.assertEqual(verification["frame_count"], 3)
            self.assertEqual(verification["expected_frame_count"], 3)
            self.assertTrue(verification["final_frame_match"])
            expected_hashes = [hashlib.sha256(frame).hexdigest() for frame in frames]
            self.assertEqual(
                [frame["frame_sha256"] for frame in verification["frames"]],
                expected_hashes,
            )
            self.assertEqual(
                [frame["expected_sha256"] for frame in verification["frames"]],
                expected_hashes,
            )
            self.assertEqual(
                [frame["pts_rational"] for frame in verification["frames"]],
                ["0/30", "1/30", "2/30"],
            )
            for frame in verification["frames"]:
                self.assertTrue(frame["ok"])
                self.assertTrue(frame["exact_match"])
                self.assertTrue(frame["channel_order_ok"])
                self.assertTrue(frame["orientation_ok"])
                self.assertTrue(frame["stride_ok"])
                self.assertTrue(frame["samples_ok"])
                self.assertEqual(len(frame["samples"]), 11)
                self.assertTrue(all(sample["matches"] for sample in frame["samples"]))
            serialized = json.dumps(result, sort_keys=True)
            self.assertNotIn(str(ROOT), serialized)
            self.assertNotIn(folder, serialized)

    def test_validator_rejects_channel_swap_vertical_flip_final_corruption_and_truncation(self) -> None:
        frames = synthetic_video_frames()
        valid_stream = build_stream(frames)
        self.assertEqual(len(valid_stream), EXPECTED_STDOUT_BYTES)
        good = validate_video_stdout(valid_stream, frames)
        self.assertTrue(good["ok"])
        self.assertEqual(good["status"], "passed")

        swapped = validate_video_stdout(
            build_stream(frames, swap_channels=True), frames
        )
        self.assertFalse(swapped["ok"])
        self.assertFalse(swapped["frames"][0]["exact_match"])
        self.assertFalse(swapped["frames"][0]["channel_order_ok"])
        flipped = validate_video_stdout(
            build_stream(frames, flip_second=True), frames
        )
        self.assertFalse(flipped["ok"])
        self.assertFalse(flipped["frames"][1]["exact_match"])
        self.assertFalse(flipped["frames"][1]["orientation_ok"])
        corrupted = validate_video_stdout(
            build_stream(frames, corrupt_last=True), frames
        )
        self.assertFalse(corrupted["ok"])
        self.assertFalse(corrupted["final_frame_match"])
        self.assertFalse(corrupted["frames"][2]["exact_match"])
        truncated = validate_video_stdout(valid_stream[:-1], frames)
        self.assertFalse(truncated["ok"])
        self.assertEqual(truncated["error_code"], "incomplete_or_excess_output")
        extra = validate_video_stdout(valid_stream + b"X", frames)
        self.assertFalse(extra["ok"])

    def test_missing_mesa_fails_video_probe_without_cpu_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            missing = base / "no-mesa"
            missing.mkdir()
            result = run_video_validation(base / "run", mesa_root=missing)
            self.assertEqual(result["status"], "failed")
            self.assertEqual(result["error_code"], "missing_mesa_prerequisites")
            self.assertFalse(result["probe_executed"])
            self.assertIsNone(result["run"])
            self.assertIsNone(result["verification"])


if __name__ == "__main__":
    unittest.main()
