from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from tools.gfx_frame import encode_rgba_frame
from tools.gfx_reference import cpu_pattern_rgba
from tools.gfx_runner import (
    compare_frame_to_reference,
    run_cpu_experiment,
    run_output_cap_fixture,
    run_timeout_fixture,
    validate_cpu_output,
)


class GfxCpuRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.small = run_cpu_experiment(
            width=4,
            height=3,
            work_directory=Path(cls._tmp.name) / "small",
        )
        cls.large = run_cpu_experiment(
            width=800,
            height=480,
            work_directory=Path(cls._tmp.name) / "large",
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_small_qemu_run_matches_independent_reference_every_pixel(self) -> None:
        result = self.small
        self.assertEqual(result["schema"], "entrynav-gfx-cpu-run/v1")
        self.assertEqual(result["status"], "passed")
        self.assertIsNone(result["error_code"])
        self.assertEqual(result["dimensions"], {"width": 4, "height": 3})
        self.assertEqual(result["layout"]["stride"], 16)
        self.assertEqual(result["layout"]["origin_x"], 0)
        self.assertEqual(result["layout"]["origin_y"], 0)
        self.assertEqual(result["layout"]["frame_index"], 0)
        expected = cpu_pattern_rgba(4, 3)
        expected_sha = hashlib.sha256(expected).hexdigest()
        self.assertEqual(result["frame_sha256"], expected_sha)
        self.assertEqual(result["expected_sha256"], expected_sha)
        verification = result["verification"]
        self.assertTrue(verification["ok"])
        self.assertTrue(verification["layout_ok"])
        self.assertEqual(verification["mismatch_count"], 0)
        self.assertIsNone(verification["first_mismatch"])
        self.assertEqual(verification["verified_pixel_count"], 12)
        self.assertEqual(result["run"]["returncode"], 0)
        self.assertFalse(result["run"]["timed_out"])
        self.assertFalse(result["run"]["output_limit_exceeded"])
        self.assertEqual(result["run"]["stdout_length"], 36 + 4 * 3 * 4)
        self.assertEqual(len(result["probe"]["artifact_sha256"]), 64)
        self.assertNotIn(self._tmp.name, json.dumps(result, sort_keys=True))

    def test_800x480_lab_target_run_and_sha256(self) -> None:
        result = self.large
        self.assertEqual(result["status"], "passed")
        expected = cpu_pattern_rgba(800, 480)
        self.assertEqual(result["frame_sha256"], hashlib.sha256(expected).hexdigest())
        self.assertEqual(result["dimensions"], {"width": 800, "height": 480})
        self.assertEqual(result["run"]["stdout_length"], 36 + 800 * 480 * 4)
        self.assertEqual(result["verification"]["verified_pixel_count"], 384000)
        self.assertTrue(result["verification"]["ok"])
        self.assertFalse(result["run"]["output_limit_exceeded"])
        self.assertNotIn(self._tmp.name, json.dumps(result, sort_keys=True))

    def test_swapped_channels_inverted_rows_and_corrupted_pixel_fail(self) -> None:
        width, height = 4, 3
        expected = cpu_pattern_rgba(width, height)
        self.assertTrue(
            validate_cpu_output(encode_rgba_frame(width, height, expected), width, height)["ok"]
        )

        swapped = bytearray(expected)
        for offset in range(0, len(swapped), 4):
            swapped[offset], swapped[offset + 1] = swapped[offset + 1], swapped[offset]
        swapped_result = validate_cpu_output(
            encode_rgba_frame(width, height, bytes(swapped)), width, height
        )
        self.assertFalse(swapped_result["ok"])
        self.assertEqual(swapped_result["error_code"], "pixel_or_layout_mismatch")
        self.assertGreater(swapped_result["verification"]["mismatch_count"], 0)
        self.assertIsNotNone(swapped_result["verification"]["first_mismatch"])

        rows = [
            expected[row * width * 4 : (row + 1) * width * 4]
            for row in range(height)
        ]
        inverted = b"".join(reversed(rows))
        inverted_result = validate_cpu_output(
            encode_rgba_frame(width, height, inverted), width, height
        )
        self.assertFalse(inverted_result["ok"])
        self.assertGreater(inverted_result["verification"]["mismatch_count"], 0)

        corrupted = bytearray(expected)
        pixel_index = 5
        corrupted[pixel_index * 4 + 2] ^= 0x5A
        corrupted_result = validate_cpu_output(
            encode_rgba_frame(width, height, bytes(corrupted)), width, height
        )
        self.assertFalse(corrupted_result["ok"])
        self.assertEqual(corrupted_result["verification"]["mismatch_count"], 1)
        first = corrupted_result["verification"]["first_mismatch"]
        self.assertEqual(first["x"], pixel_index % width)
        self.assertEqual(first["y"], pixel_index // width)
        self.assertEqual(first["expected"], list(expected[pixel_index * 4 : pixel_index * 4 + 4]))
        self.assertEqual(first["actual"], list(corrupted[pixel_index * 4 : pixel_index * 4 + 4]))

        truncated = validate_cpu_output(
            encode_rgba_frame(width, height, expected)[:-1], width, height
        )
        self.assertFalse(truncated["ok"])
        self.assertEqual(truncated["error_code"], "truncated")
        trailing = validate_cpu_output(
            encode_rgba_frame(width, height, expected) + b"X", width, height
        )
        self.assertFalse(trailing["ok"])
        self.assertEqual(trailing["error_code"], "trailing_bytes")

    def test_output_cap_and_timeout_cleanup_on_original_probes(self) -> None:
        with tempfile.TemporaryDirectory() as temp_root:
            cap = run_output_cap_fixture(
                max_output_bytes=128, timeout_s=2.0, temp_root=temp_root
            )
            self.assertTrue(cap["output_limit_exceeded"])
            self.assertLessEqual(cap["stdout_length"], 128)
            self.assertEqual(list(Path(temp_root).iterdir()), [])

            timeout = run_timeout_fixture(timeout_s=0.2, temp_root=temp_root)
            self.assertTrue(timeout["timed_out"])
            self.assertNotEqual(timeout["returncode"], 0)
            self.assertEqual(timeout["stdout_length"], 0)
            self.assertGreaterEqual(timeout["elapsed_s"], 0.1)
            self.assertLess(timeout["elapsed_s"], 5.0)
            self.assertEqual(list(Path(temp_root).iterdir()), [])

    def test_reference_comparison_catches_layout_mismatch(self) -> None:
        expected = cpu_pattern_rgba(3, 2)
        from tools.gfx_frame import decode_frame

        frame = decode_frame(
            encode_rgba_frame(3, 2, expected, origin_x=1, origin_y=-1, stride=16)
        )
        result = compare_frame_to_reference(frame, expected, 3, 2)
        self.assertFalse(result["ok"])
        self.assertFalse(result["layout"]["origin_match"])
        self.assertFalse(result["layout"]["stride_match"])
        self.assertEqual(result["mismatch_count"], 0)
        self.assertTrue(result["layout_ok"] is False)


if __name__ == "__main__":
    unittest.main()
