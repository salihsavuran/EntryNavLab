from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tools.gfx_determinism import (
    DETERMINISM_SCHEMA,
    PIXEL_LAYOUT,
    determinism_projection,
    run_determinism_check,
)
from tools.gfx_frame import GfxFrameError, decode_frame, decode_stream
from tools.gfx_runner import run_timeout_fixture

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests/fixtures/gfx"


class GfxDeterminismTests(unittest.TestCase):
    def test_two_fresh_cpu_and_scene_builds_runs_match_and_pin_layout(self) -> None:
        with tempfile.TemporaryDirectory() as temp_root:
            result = run_determinism_check(temp_root=temp_root)
            self.assertEqual(result["schema"], DETERMINISM_SCHEMA)
            self.assertEqual(result["status"], "passed")
            self.assertTrue(all(result["checks"].values()), result["checks"])
            self.assertEqual(result["fresh_runs"], 2)
            self.assertEqual(result["pixel_layout"], PIXEL_LAYOUT)
            cpu_hashes = result["hashes"]["cpu"]
            self.assertEqual(len(set(cpu_hashes["artifact_runs"])), 1)
            self.assertEqual(cpu_hashes["frame_runs"][0], cpu_hashes["frame_runs"][1])
            self.assertEqual(cpu_hashes["frame_runs"][0], cpu_hashes["expected"])
            self.assertEqual(cpu_hashes["frame_runs"][0], cpu_hashes["reference"])
            scene_hashes = result["hashes"]["scene"]
            self.assertEqual(len(set(scene_hashes["artifact_runs"])), 1)
            self.assertEqual(scene_hashes["frame_runs"][0], scene_hashes["frame_runs"][1])
            self.assertEqual(len(scene_hashes["frame_runs"][0]), 3)
            self.assertTrue(result["comparisons"]["cpu_projection_equal"])
            self.assertTrue(result["comparisons"]["scene_projection_equal"])
            self.assertTrue(result["comparisons"]["temporary_paths_excluded"])
            serialized = json.dumps(result, sort_keys=True)
            self.assertNotIn(temp_root, serialized)
            self.assertNotIn("elapsed_s", serialized)
            self.assertNotIn("timestamp_ms", serialized)
            self.assertEqual(list(Path(temp_root).iterdir()), [])
            fixture_layout = json.loads(
                (FIXTURES / "pixel_layout.json").read_text(encoding="utf-8")
            )
            self.assertEqual(fixture_layout, PIXEL_LAYOUT)
            self.assertEqual(PIXEL_LAYOUT["channel_order"], ["R", "G", "B", "A"])
            self.assertEqual(PIXEL_LAYOUT["cpu_probe"]["stride"], 16)
            self.assertEqual(PIXEL_LAYOUT["scene"]["stride"], 64)

    def test_local_malformed_stream_fixtures_fail_with_expected_codes(self) -> None:
        manifest = json.loads(
            (FIXTURES / "malformed_cases.json").read_text(encoding="utf-8")
        )
        self.assertEqual(manifest["schema"], "entrynav-gfx-malformed-fixtures/v1")
        self.assertEqual(len(manifest["cases"]), 7)
        covered = set()
        for case in manifest["cases"]:
            with self.subTest(file=case["file"]):
                data = bytes.fromhex(case["hex"])
                self.assertEqual(len(data), case["bytes"])
                with self.assertRaises(GfxFrameError) as caught:
                    if case["decoder"] == "decode_frame":
                        decode_frame(data)
                    else:
                        decode_stream(data)
                self.assertEqual(caught.exception.code, case["expected_error_code"])
                covered.add(caught.exception.code)
        self.assertTrue(
            {"truncated", "overflow", "oversized", "invalid_stride", "trailing_bytes", "invalid_order"}
            <= covered
        )

    def test_local_timeout_fixture_bounds_child_and_cleans_temp(self) -> None:
        fixture = json.loads(
            (FIXTURES / "timeout_fixture.json").read_text(encoding="utf-8")
        )
        self.assertEqual(fixture["schema"], "entrynav-gfx-timeout-fixture/v1")
        self.assertTrue((ROOT / fixture["probe_source"]).is_file())
        with tempfile.TemporaryDirectory() as temp_root:
            result = run_timeout_fixture(
                project_root=ROOT,
                timeout_s=fixture["timeout_s"],
                temp_root=temp_root,
            )
            self.assertTrue(result["timed_out"])
            self.assertTrue(fixture["expect"]["timed_out"])
            self.assertEqual(result["stdout_length"], fixture["expect"]["stdout_length"])
            self.assertNotEqual(result["returncode"], 0)
            self.assertLess(
                result["elapsed_s"], fixture["expect"]["elapsed_below_s"]
            )
            self.assertNotIn(temp_root, json.dumps(result, sort_keys=True))
            self.assertEqual(list(Path(temp_root).iterdir()), [])

    def test_projection_excludes_volatile_fields_and_redacts_paths(self) -> None:
        original = {
            "status": "passed",
            "elapsed_s": 1.25,
            "timestamp_ms": 100,
            "outer": {
                "timestamps_ms": [0, 100, 200],
                "nested": {"time_stamp": 1, "value": 7},
                "work_directory": "/tmp/example",
            },
            "stderr": "noise",
            "note": "artifact at /tmp/private/work/file",
            "hashes": ["a", "b"],
        }
        projected = determinism_projection(
            original, omitted_paths=("/tmp/private/work",)
        )
        self.assertEqual(
            projected,
            {
                "hashes": ["a", "b"],
                "note": "artifact at <temporary-path>/file",
                "outer": {"nested": {"value": 7}},
                "status": "passed",
            },
        )
        # Ordering is deterministic regardless of input insertion order.
        reordered = {key: original[key] for key in reversed(list(original))}
        self.assertEqual(
            json.dumps(
                determinism_projection(reordered, omitted_paths=("/tmp/private/work",)),
                sort_keys=True,
            ),
            json.dumps(projected, sort_keys=True),
        )


if __name__ == "__main__":
    unittest.main()
