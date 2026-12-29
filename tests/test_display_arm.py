from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from tools.display_arm import (
    EXPECTED_STDOUT_BYTES,
    build_display_probe,
    check_display_determinism,
    run_display_validation,
    validate_display_stdout,
)
from tools.display_reference import (
    DISPLAY_CORNERS,
    DISPLAY_FRAME_SPECS,
    DISPLAY_HEIGHT,
    DISPLAY_STRIDE,
    DISPLAY_WIDTH,
    display_marker_rect,
    expected_display_frame,
    expected_display_pixel,
    pixel_at,
    verify_display_records,
)
from tools.display_stream import decode_display_stream, encode_display_record

ROOT = Path(__file__).resolve().parents[1]


class DisplayArmTests(unittest.TestCase):
    def test_independent_reference_corners_markers_and_orientation(self) -> None:
        frame0 = expected_display_frame(0)
        frame1 = expected_display_frame(1)
        frame2 = expected_display_frame(2)
        self.assertEqual(len(frame0), 800 * 480 * 4)
        for _name, (x, y, rgba) in DISPLAY_CORNERS.items():
            self.assertEqual(pixel_at(frame0, x, y), rgba)
        self.assertEqual(expected_display_pixel(0, 0, 0), (255, 0, 0, 255))
        self.assertEqual(expected_display_pixel(0, 479, 0), (0, 0, 255, 255))
        self.assertEqual(expected_display_pixel(799, 0, 0), (0, 255, 0, 255))
        self.assertEqual(expected_display_pixel(799, 479, 0), (255, 255, 0, 255))
        # Vertical flip would exchange top/bottom corner colors.
        flipped = bytearray(frame0)
        row_bytes = DISPLAY_WIDTH * 4
        for y in range(DISPLAY_HEIGHT):
            source = (DISPLAY_HEIGHT - 1 - y) * row_bytes
            target = y * row_bytes
            flipped[target : target + row_bytes] = frame0[source : source + row_bytes]
        self.assertEqual(pixel_at(bytes(flipped), 0, 0), (0, 0, 255, 255))
        self.assertNotEqual(bytes(flipped), frame0)
        # Marker centers move and old marker location is restored to background.
        for frame_index, frame, marker_x in (
            (0, frame0, 100),
            (1, frame1, 400),
            (2, frame2, 700),
        ):
            self.assertEqual(pixel_at(frame, marker_x, 240), (255, 255, 255, 255))
            x0, y0, x1, y1 = display_marker_rect(marker_x)
            self.assertEqual((x1 - x0, y1 - y0), (48, 48))
            self.assertEqual(pixel_at(frame, x0, y0), (255, 255, 255, 255))
            self.assertEqual(
                pixel_at(frame, x0 - 1, y0),
                expected_display_pixel(x0 - 1, y0, frame_index),
            )
        self.assertEqual(pixel_at(frame1, 100, 240), expected_display_pixel(100, 240, 1))
        self.assertEqual(pixel_at(frame2, 400, 240), expected_display_pixel(400, 240, 2))
        self.assertEqual(
            [entry[3] for entry in DISPLAY_FRAME_SPECS], [100, 400, 700]
        )
        with self.assertRaises(ValueError):
            expected_display_pixel(0, 0, 3)

    def test_actual_arm_display_three_frames_complete_lengths_and_samples(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            result = run_display_validation(Path(folder) / "run")
            self.assertEqual(result["status"], "passed", result)
            self.assertIsNone(result["error_code"])
            self.assertEqual(result["build"]["status"], "built")
            self.assertTrue(result["probe_executed"])
            run = result["run"]
            self.assertEqual(run["returncode"], 0)
            self.assertFalse(run["timed_out"])
            self.assertFalse(run["output_limit_exceeded"])
            self.assertEqual(run["stdout_length"], EXPECTED_STDOUT_BYTES)
            self.assertEqual(run["expected_stdout_length"], EXPECTED_STDOUT_BYTES)
            verification = result["verification"]
            self.assertTrue(verification["ok"])
            self.assertEqual(verification["expected_frame_count"], 3)
            self.assertEqual(verification["actual_frame_count"], 3)
            self.assertEqual(verification["origin"], "top-left")
            self.assertEqual(verification["dimensions"], {"width": 800, "height": 480})
            self.assertEqual(verification["stride"], DISPLAY_STRIDE)
            frames = verification["frames"]
            self.assertEqual([frame["sequence"] for frame in frames], [0, 1, 2])
            self.assertEqual(
                [frame["pts_fraction"] for frame in frames], ["0", "1/2", "1"]
            )
            self.assertEqual(
                [frame["marker_center"][0] for frame in frames], [100, 400, 700]
            )
            for index, frame in enumerate(frames):
                self.assertTrue(frame["ok"])
                self.assertTrue(frame["layout_ok"])
                self.assertEqual(frame["mismatch_count"], 0)
                self.assertTrue(frame["corners_ok"])
                self.assertTrue(frame["old_marker_restored"])
                expected_sha = hashlib.sha256(expected_display_frame(index)).hexdigest()
                self.assertEqual(frame["frame_sha256"], expected_sha)
                self.assertEqual(frame["expected_sha256"], expected_sha)
                self.assertTrue(all(c["matches"] for c in frame["corner_checks"]))
                self.assertTrue(all(m["matches"] for m in frame["marker_checks"]))
            self.assertEqual(
                frames[0]["frame_sha256"],
                "da3868d2f232c64eb44b54c3c6f29a667581f0baa739e99adf5f1cb3b75f00e7",
            )
            serialized = json.dumps(result, sort_keys=True)
            self.assertNotIn(str(ROOT), serialized)
            self.assertNotIn(folder, serialized)

    def test_two_fresh_builds_and_runs_have_stable_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            result = check_display_determinism(temp_root=folder)
            self.assertEqual(result["status"], "passed", result)
            self.assertTrue(all(result["checks"].values()), result["checks"])
            self.assertEqual(result["first"]["status"], "passed")
            self.assertEqual(result["second"]["status"], "passed")
            self.assertEqual(len(result["first"]["frame_hashes"]), 3)
            self.assertEqual(
                result["first"]["frame_hashes"], result["second"]["frame_hashes"]
            )
            self.assertEqual(result["first"]["stdout_length"], EXPECTED_STDOUT_BYTES)
            self.assertEqual(result["second"]["stdout_length"], EXPECTED_STDOUT_BYTES)
            self.assertEqual(
                result["first"]["artifact_sha256"],
                result["second"]["artifact_sha256"],
            )
            self.assertEqual(list(Path(folder).iterdir()), [])

    def test_validator_rejects_corrupted_incomplete_and_inverted_frames(self) -> None:
        records = []
        for frame_index in (0, 1, 2):
            pts_num, pts_den = (
                (0, 1) if frame_index == 0 else (1, 2) if frame_index == 1 else (1, 1)
            )
            records.append(
                encode_display_record(
                    800,
                    480,
                    expected_display_frame(frame_index),
                    sequence=frame_index,
                    pts_numerator=pts_num,
                    pts_denominator=pts_den,
                )
            )
        stream = b"".join(records)
        self.assertEqual(len(stream), EXPECTED_STDOUT_BYTES)
        self.assertTrue(validate_display_stdout(stream)["ok"])
        self.assertFalse(validate_display_stdout(stream[:-1])["ok"])
        self.assertEqual(
            validate_display_stdout(stream[:-1])["error_code"],
            "incomplete_or_excess_output",
        )
        corrupted = bytearray(stream)
        corrupted[32 + 36 + 10] ^= 0x5A
        bad = validate_display_stdout(bytes(corrupted))
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["status"], "failed")
        self.assertGreater(bad["frames"][0]["mismatch_count"], 0)
        # Construct a vertically inverted frame that must fail orientation/corners.
        frame0 = expected_display_frame(0)
        flipped = bytearray(frame0)
        row_bytes = DISPLAY_WIDTH * 4
        for y in range(DISPLAY_HEIGHT):
            source = (DISPLAY_HEIGHT - 1 - y) * row_bytes
            target = y * row_bytes
            flipped[target : target + row_bytes] = frame0[source : source + row_bytes]
        inverted_stream = encode_display_record(
            800, 480, bytes(flipped), sequence=0, pts_numerator=0, pts_denominator=1
        )
        inverted = decode_display_stream(inverted_stream)
        result = verify_display_records(inverted)
        self.assertFalse(result["ok"])
        self.assertFalse(result["frames"][0]["corners_ok"])
        self.assertGreater(result["frames"][0]["mismatch_count"], 0)

    def test_missing_mesa_root_fails_without_cpu_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            missing_mesa = base / "no-mesa"
            missing_mesa.mkdir()
            built = build_display_probe(base / "build", mesa_root=missing_mesa)
            self.assertEqual(built.status, "failed")
            self.assertEqual(built.reason, "missing_mesa_prerequisites")
            self.assertIsNone(built.artifact_path)
            self.assertTrue(built.missing_prerequisites)
            run = run_display_validation(base / "run", mesa_root=missing_mesa)
            self.assertEqual(run["status"], "failed")
            self.assertEqual(run["error_code"], "missing_mesa_prerequisites")
            self.assertFalse(run["probe_executed"])
            self.assertIsNone(run["run"])
            self.assertIsNone(run["verification"])


if __name__ == "__main__":
    unittest.main()
