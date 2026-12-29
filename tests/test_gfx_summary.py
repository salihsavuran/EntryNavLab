from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from tools.gfx_summary import (
    SUMMARY_SCHEMA,
    build_summary,
    collect_tool_versions,
    generate_live_summary,
    render_json,
    render_markdown,
    sanitize_private_paths,
)

ROOT = Path(__file__).resolve().parents[1]
ACTUAL_SYSROOT = ROOT / ".lab/guest/sysroot"


class GfxSummaryTests(unittest.TestCase):
    def test_live_summary_contains_required_facts_and_is_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as temp_root:
            summary = generate_live_summary(
                sysroot=ACTUAL_SYSROOT, temp_root=temp_root, egl_timeout_s=1.0
            )
            self.assertEqual(summary["schema"], SUMMARY_SCHEMA)
            self.assertTrue(summary["deterministic"])
            self.assertEqual(list(summary["tool_versions"]), sorted(summary["tool_versions"]))
            for tool in ("clang", "ld_lld", "qemu_arm", "readelf", "python", "pyelftools"):
                self.assertIn(tool, summary["tool_versions"])
                self.assertTrue(summary["tool_versions"][tool])
                self.assertNotEqual(summary["tool_versions"][tool], "unknown")
            flags = summary["build_flags"]
            self.assertIn("--target=armv7-linux-gnueabihf", flags["cpu_probe_compile"])
            self.assertIn("-mfloat-abi=hard", flags["cpu_probe_compile"])
            self.assertEqual(flags["cpu_probe_link"], ["-static", "--build-id=sha1", "--entry=_start"])
            self.assertIn("-Wall", flags["gles2_shader_compile"])
            self.assertIn("--dynamic-linker=/lib/ld-linux-armhf.so.3", flags["gles2_shader_link"])
            self.assertEqual(
                summary["dimensions"]["cpu_probe"],
                {
                    "width": 4,
                    "height": 3,
                    "stride": 16,
                    "origin": [0, 0],
                    "pixel_format": "RGBA8888",
                },
            )
            self.assertEqual(summary["dimensions"]["scene"]["width"], 16)
            self.assertEqual(summary["dimensions"]["scene"]["height"], 12)
            self.assertEqual(summary["dimensions"]["scene"]["stride"], 64)
            self.assertEqual(summary["dimensions"]["scene"]["frame_count"], 3)
            self.assertEqual(summary["dimensions"]["shader_target"]["samples"], 5)
            results = summary["results"]
            self.assertEqual(results["cpu_pixels"]["status"], "passed")
            self.assertTrue(results["cpu_pixels"]["verification"]["ok"])
            self.assertEqual(len(results["cpu_pixels"]["frame_sha256"]), 64)
            self.assertEqual(results["diagnostic_scene"]["status"], "passed")
            self.assertEqual(len(results["diagnostic_scene"]["frames"]), 3)
            self.assertTrue(all(frame["ok"] for frame in results["diagnostic_scene"]["frames"]))
            self.assertEqual(results["determinism"]["status"], "passed")
            self.assertEqual(results["prerequisites"]["available"], False)
            self.assertEqual(results["optional_egl"]["status"], "skipped")
            self.assertEqual(results["optional_egl"]["error_code"], "missing_prerequisites")
            self.assertFalse(results["optional_egl"]["execution"]["probe_executed"])
            verification = summary["verification"]
            self.assertTrue(verification["cpu_pixels_ok"])
            self.assertTrue(verification["scene_frames_ok"])
            self.assertTrue(verification["determinism_ok"])
            self.assertEqual(verification["optional_egl_status"], "skipped")
            self.assertTrue(verification["required_cpu_path_ok"])
            self.assertIn("header:EGL/egl.h:missing", summary["blockers"])
            self.assertIn("mesa_software_driver", summary["blockers"])
            self.assertEqual(
                summary["inferences"],
                {
                    "gpu_acceleration": False,
                    "bmw_compatibility": False,
                    "original_hmi_executed": False,
                },
            )
            self.assertTrue(summary["private_paths_excluded"])
            json_text = render_json(summary)
            markdown = render_markdown(summary)
            self.assertEqual(json.loads(json_text), summary)
            self.assertEqual(render_json(summary), json_text)
            self.assertEqual(render_markdown(summary), markdown)
            self.assertEqual(
                render_json(json.loads(json_text)), json_text
            )
            for token in (
                "# EntryNavLab offline graphics summary",
                "## Build flags",
                "## Tool versions",
                "## Dimensions",
                "## Verification results",
                "## Hashes",
                "## Blockers",
                "## Limitations",
                "GPU acceleration inferred: no",
                "BMW compatibility inferred: no",
                "Original HMI executed: no",
                "cpu_pixels_ok",
                "optional_egl_status",
                "skipped",
                "EGL/egl.h",
            ):
                self.assertIn(token, markdown)
            for path_check in (str(ROOT), temp_root, "/home/"):
                self.assertNotIn(path_check, json_text)
                self.assertNotIn(path_check, markdown)
            self.assertEqual(list(Path(temp_root).iterdir()), [])

    def test_stable_order_and_markdown_json_escaping_of_hostile_fixture_text(self) -> None:
        cpu_fixture = {
            "status": "passed",
            "error_code": None,
            "dimensions": {"width": 2, "height": 1},
            "layout": {
                "pixel_format": "RGBA8888",
                "origin": "top-left",
                "row_order": "top-to-bottom",
                "stride": 8,
                "origin_x": 0,
                "origin_y": 0,
                "frame_index": 0,
            },
            "frame_sha256": "a" * 64,
            "expected_sha256": "a" * 64,
            "probe": {"artifact_sha256": "b" * 64},
            "run": {"returncode": 0, "timed_out": False, "output_limit_exceeded": False},
            "verification": {
                "ok": True,
                "layout_ok": True,
                "mismatch_count": 0,
                "verified_pixel_count": 2,
                "expected_pixel_count": 2,
                "expected_sha256": "a" * 64,
                "actual_sha256": "a" * 64,
            },
        }
        hostile_blocker = (
            "z-<tag>|x\nnext \\ /home/alice/secret/file /tmp/private-x "
            "`backtick` & quote=\"q\""
        )
        prereq_fixture = {
            "status": "unavailable",
            "available": False,
            "blockers": [
                hostile_blocker,
                "a-simple",
                hostile_blocker,
            ],
            "rejections": [],
            "x11_required_for_surfaceless": False,
            "rendering_tested": False,
        }
        versions_a = {
            "clang": "clang & <script> | x\nline \\ `tick` /home/bob/tool",
            "qemu_arm": "qemu /tmp/abc --flag|value",
            "readelf": "readelf \"quoted\"",
        }
        versions_b = {key: versions_a[key] for key in reversed(list(versions_a))}
        summary_a = build_summary(
            cpu_result=cpu_fixture,
            prereq_report=prereq_fixture,
            tool_versions=versions_a,
            project_root=ROOT,
        )
        summary_b = build_summary(
            cpu_result=cpu_fixture,
            prereq_report=copy.deepcopy(prereq_fixture),
            tool_versions=versions_b,
            project_root=ROOT,
        )
        self.assertEqual(summary_a["blockers"], summary_b["blockers"])
        self.assertEqual(len(summary_a["blockers"]), 2)
        self.assertEqual(summary_a["blockers"][0], "a-simple")
        self.assertIn("<private-path>", summary_a["blockers"][1])
        self.assertIn("<temporary-path>", summary_a["blockers"][1])
        json_a = render_json(summary_a)
        json_b = render_json(summary_b)
        md_a = render_markdown(summary_a)
        md_b = render_markdown(summary_b)
        self.assertEqual(json_a, json_b)
        self.assertEqual(md_a, md_b)
        self.assertEqual(json.loads(json_a)["blockers"], summary_a["blockers"])
        for private in ("/home/alice/secret", "/tmp/private-x", "/home/bob/tool", "/tmp/abc"):
            self.assertNotIn(private, json_a)
            self.assertNotIn(private, md_a)
        self.assertIn("&lt;script&gt;", md_a)
        self.assertIn("\\|", md_a)
        self.assertIn("&#10;", md_a)
        self.assertIn("\\\\", md_a)
        self.assertIn("\\`", md_a)
        blocker_lines = [line for line in md_a.splitlines() if "z-&lt;tag&gt;" in line]
        self.assertEqual(len(blocker_lines), 1)
        self.assertTrue(blocker_lines[0].startswith("- z-&lt;tag&gt;"))
        self.assertIn("\\|x&#10;next", blocker_lines[0])
        self.assertIn("&amp;", blocker_lines[0])
        self.assertFalse(summary_a["inferences"]["gpu_acceleration"])
        self.assertFalse(summary_a["inferences"]["bmw_compatibility"])

    def test_private_path_sanitizer_and_fixture_egl_pass_never_infers_gpu(self) -> None:
        sanitized = sanitize_private_paths(
            {
                "nested": [
                    "/home/user/private/file",
                    "/tmp/entrynav-build/out",
                    f"{ROOT}/docs/gfx.md",
                    "plain text",
                ],
                "bytes": b"\x00\x01",
            },
            ROOT,
        )
        self.assertEqual(
            sanitized["nested"],
            [
                "<private-path>",
                "<temporary-path>",
                "<project-root>/docs/gfx.md",
                "plain text",
            ],
        )
        self.assertEqual(sanitized["bytes"], "0001")
        egl_fixture = {
            "status": "passed",
            "reason": "observable offscreen shader evidence",
            "error_code": None,
            "execution": {
                "source": "fixture",
                "probe_executed": False,
                "real_execution": False,
            },
            "missing_prerequisites": [],
            "build": {
                "status": "built",
                "reason": None,
                "artifact_sha256": "c" * 64,
                "compile_flags": ["--target=armv7-linux-gnueabihf"],
                "link_flags": ["-pie"],
                "diagnostics": {},
            },
            "run": {"returncode": 0, "timed_out": False, "output_limit_exceeded": False},
            "evidence": {
                "offscreen": "egl_gles2",
                "width": 16,
                "height": 16,
                "samples": 5,
                "pattern": "asymmetric_quadrants_v1",
                "checksum": "288f79c5",
                "checksum_value": 0x288F79C5,
                "checksum_matches_reference": True,
            },
            "shader_error": None,
        }
        summary = build_summary(
            egl_result=egl_fixture,
            tool_versions={"clang": "fixture-version"},
            project_root=ROOT,
        )
        self.assertEqual(summary["verification"]["optional_egl_status"], "passed")
        self.assertFalse(summary["inferences"]["gpu_acceleration"])
        self.assertFalse(summary["inferences"]["bmw_compatibility"])
        self.assertFalse(summary["inferences"]["original_hmi_executed"])
        markdown = render_markdown(summary)
        self.assertIn("No GPU acceleration is inferred", markdown)
        self.assertIn("BMW compatibility", markdown)
        self.assertIn("fixture", json.dumps(summary))
        versions = collect_tool_versions(ROOT)
        self.assertIn("clang", versions)
        self.assertNotIn(str(ROOT), json.dumps(versions))


if __name__ == "__main__":
    unittest.main()
