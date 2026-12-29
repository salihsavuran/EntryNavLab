from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.gfx_egl import (
    DEFAULT_MAX_OUTPUT_BYTES,
    EGL_RUN_SCHEMA,
    SOFTWARE_RENDERING_ENV,
    classify_gate_outcome,
    prerequisite_names,
    run_optional_egl,
)
from tools.gfx_shader import expected_shader_checksum

ROOT = Path(__file__).resolve().parents[1]
ACTUAL_SYSROOT = ROOT / ".lab/guest/sysroot"
FIXTURE = ROOT / "tests/fixtures/gfx/egl_gate_cases.json"


class GfxEglGateTests(unittest.TestCase):
    def test_fixture_status_handling_is_explicitly_distinct_from_real_execution(self) -> None:
        data = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.assertEqual(data["schema"], "entrynav-gfx-egl-gate-fixtures/v1")
        self.assertIn("no ARM binary", data["note"])
        self.assertEqual(
            data["cases"][-1]["stdout"].split("checksum=")[1].split()[0],
            f"{expected_shader_checksum():08x}",
        )
        seen: set[str] = set()
        for case in data["cases"]:
            with self.subTest(case=case["name"]):
                prereq = case["prereq"]
                if isinstance(prereq, str):
                    prereq = data[prereq]
                build = case["build"]
                if isinstance(build, str):
                    build = data[build]
                result = classify_gate_outcome(
                    prereq,
                    build_result=build,
                    capture=case["capture"],
                    stdout=case["stdout"],
                    stderr=case["stderr"],
                    source="fixture",
                    probe_executed=False,
                )
                self.assertEqual(result["schema"], EGL_RUN_SCHEMA)
                self.assertEqual(result["status"], case["expect"]["status"])
                self.assertEqual(result["error_code"], case["expect"]["error_code"])
                self.assertEqual(result["execution"]["source"], "fixture")
                self.assertFalse(result["execution"]["probe_executed"])
                self.assertFalse(result["execution"]["real_execution"])
                if "missing_prerequisites" in case["expect"]:
                    self.assertEqual(
                        result["missing_prerequisites"],
                        case["expect"]["missing_prerequisites"],
                    )
                if "shader_error" in case["expect"]:
                    self.assertEqual(
                        result["shader_error"]["error"],
                        case["expect"]["shader_error"],
                    )
                if "evidence_checksum" in case["expect"]:
                    self.assertEqual(
                        result["evidence"]["checksum"],
                        case["expect"]["evidence_checksum"],
                    )
                if case["name"] in {"compile_error_fails", "link_error_fails"}:
                    self.assertEqual(result["build"]["status"].split("_")[0] + "_failed", result["build"]["status"])
                    self.assertIsNone(result["evidence"])
                seen.add(result["status"])
        self.assertEqual(seen, {"skipped", "failed", "passed"})
        with self.assertRaises(ValueError):
            classify_gate_outcome(
                data["prerequisites_available"], source="not-valid"
            )

    def test_real_missing_prerequisites_skip_with_names_and_no_build_or_run(self) -> None:
        with tempfile.TemporaryDirectory() as temp_root:
            result = run_optional_egl(
                ACTUAL_SYSROOT, temp_root=temp_root, run_timeout_s=1.0
            )
            self.assertEqual(result["schema"], EGL_RUN_SCHEMA)
            self.assertEqual(result["status"], "skipped")
            self.assertEqual(result["error_code"], "missing_prerequisites")
            self.assertEqual(result["execution"]["source"], "real")
            self.assertFalse(result["execution"]["probe_executed"])
            self.assertFalse(result["execution"]["real_execution"])
            self.assertIsNone(result["build"])
            self.assertIsNone(result["run"])
            self.assertIsNone(result["evidence"])
            missing = result["missing_prerequisites"]
            for name in (
                "EGL/egl.h",
                "GLES2/gl2.h",
                "libEGL.so",
                "libGLESv2.so",
                "libEGL.so.1",
                "libGLESv2.so.2",
                "transitives:EGL",
                "transitives:GLESv2",
                "mesa_software_driver",
            ):
                self.assertIn(name, missing)
            self.assertEqual(list(Path(temp_root).iterdir()), [])
            self.assertNotIn(str(ROOT), json.dumps(result, sort_keys=True))
            self.assertNotIn(temp_root, json.dumps(result, sort_keys=True))
            self.assertFalse(result["prerequisites"]["x11_required_for_surfaceless"])
            self.assertTrue(result["prerequisites"]["rendering_tested"] is False)

    def test_rejected_prerequisites_skip_with_rejection_names(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            sysroot = base / "sysroot"
            header_dir = sysroot / "usr/include/EGL"
            header_dir.mkdir(parents=True)
            outside = base / "outside.h"
            outside.write_text("#define OUTSIDE 1\n", encoding="utf-8")
            os.symlink("../../../../outside.h", header_dir / "egl.h")
            report = run_optional_egl(
                sysroot, temp_root=base / "tmp", run_timeout_s=1.0
            )
            self.assertEqual(report["status"], "skipped")
            self.assertEqual(report["error_code"], "prerequisites_rejected")
            self.assertEqual(report["execution"]["source"], "real")
            self.assertFalse(report["execution"]["probe_executed"])
            self.assertIsNone(report["build"])
            self.assertIsNone(report["run"])
            self.assertIn(
                "arm_headers:EGL/egl.h:root_escape",
                report["missing_prerequisites"],
            )
            self.assertNotIn(str(base), json.dumps(report, sort_keys=True))
            self.assertFalse((base / "tmp").exists() and any((base / "tmp").iterdir()))

    def test_prerequisite_names_cover_all_blocker_categories(self) -> None:
        report = {
            "available": False,
            "status": "unavailable",
            "blockers": [
                "header:GLES2/gl2.h:missing",
                "link_name:libGLESv2.so:missing",
                "runtime_soname:libGLESv2.so.2:missing",
                "loader:missing",
                "transitives:GLESv2:missing",
                "mesa_software_driver:missing",
            ],
            "rejections": [],
        }
        self.assertEqual(
            prerequisite_names(report),
            [
                "GLES2/gl2.h",
                "libGLESv2.so",
                "libGLESv2.so.2",
                "loader",
                "mesa_software_driver",
                "transitives:GLESv2",
            ],
        )
        report["rejections"] = [
            {"category": "link_names", "candidate": "libEGL.so", "reason": "host_object"}
        ]
        self.assertIn("link_names:libEGL.so:host_object", prerequisite_names(report))

    def test_runner_configuration_forces_software_no_display_and_bounded_output(self) -> None:
        self.assertEqual(SOFTWARE_RENDERING_ENV["LIBGL_ALWAYS_SOFTWARE"], "1")
        self.assertEqual(
            SOFTWARE_RENDERING_ENV["MESA_LOADER_DRIVER_OVERRIDE"], "swrast"
        )
        self.assertTrue(DEFAULT_MAX_OUTPUT_BYTES <= 1024 * 1024)
        source = (ROOT / "tools/gfx_egl.py").read_text(encoding="utf-8")
        for token in (
            'env.pop("DISPLAY", None)',
            'env.pop("WAYLAND_DISPLAY", None)',
            "env.update(SOFTWARE_RENDERING_ENV)",
            "timeout_s=run_timeout_s",
            "max_output_bytes=max_output_bytes",
            "max_stderr_bytes=max_stderr_bytes",
            'if not report["available"]:',
            'status": "skipped"',
        ):
            self.assertIn(token, source)

    def test_cli_real_skip_returns_zero_with_json_status(self) -> None:
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.gfx_egl",
                "--sysroot",
                str(ACTUAL_SYSROOT),
                "--timeout",
                "1",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["status"], "skipped")
        self.assertEqual(payload["error_code"], "missing_prerequisites")
        self.assertFalse(payload["execution"]["probe_executed"])
        self.assertNotIn(str(ROOT), result.stdout)


if __name__ == "__main__":
    unittest.main()
