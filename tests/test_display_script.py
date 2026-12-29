from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.display_check import (
    EVIDENCE_SCHEMA,
    evaluate_stages,
    render_evidence_json,
    render_evidence_markdown,
    run_headless_pipeline,
    stage,
)

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/check-display.sh"


class CheckDisplayScriptTests(unittest.TestCase):
    def test_required_stage_skip_or_failure_is_rejected(self) -> None:
        skipped = evaluate_stages(
            [
                stage("environment", True, "passed", details={}),
                stage("arm_display_probe", True, "skipped", error_code="missing", details={}),
                stage("gui_smoke", False, "skipped", details={}),
            ]
        )
        self.assertFalse(skipped["ok"])
        self.assertEqual(skipped["overall_status"], "failed")
        self.assertEqual(skipped["error_code"], "required_stage_skipped")
        self.assertEqual(skipped["required_skips"], ["arm_display_probe"])
        self.assertTrue(skipped["required_stage_skip_rejected"])
        failed = evaluate_stages(
            [
                stage("environment", True, "passed", details={}),
                stage("host_decode", True, "failed", error_code="truncated_frame", details={}),
            ]
        )
        self.assertFalse(failed["ok"])
        self.assertEqual(failed["required_failures"], ["host_decode"])
        self.assertEqual(failed["error_code"], "required_stage_failed")
        passed = evaluate_stages(
            [
                stage("environment", True, "passed", details={}),
                stage("gui_smoke", False, "skipped", details={}),
            ]
        )
        self.assertTrue(passed["ok"])
        self.assertEqual(passed["optional_skipped"], ["gui_smoke"])

    def test_missing_mesa_pipeline_reports_skip_failure_without_false_success(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            empty_mesa = Path(folder) / "empty-mesa"
            empty_mesa.mkdir()
            result = run_headless_pipeline(
                project_root=ROOT, mesa_root=empty_mesa, timeout_s=30.0
            )
            evidence = result["evidence"]
            self.assertEqual(evidence["schema"], EVIDENCE_SCHEMA)
            self.assertFalse(evidence["summary"]["ok"])
            self.assertEqual(evidence["summary"]["overall_status"], "failed")
            env_stage = evidence["stages"][0]
            self.assertEqual(env_stage["name"], "environment")
            self.assertEqual(env_stage["status"], "skipped")
            self.assertEqual(env_stage["error_code"], "missing_prerequisites")
            self.assertTrue(
                any("mesa:" in item for item in evidence["blockers"])
            )
            required_skips = evidence["summary"]["required_skips"]
            self.assertIn("arm_display_probe", required_skips)
            self.assertIn("arm_video_texture_probe", required_skips)
            self.assertTrue(evidence["summary"]["required_stage_skip_rejected"])
            self.assertFalse(evaluate_stages(evidence["stages"])["ok"])
            evidence_text = render_evidence_json(evidence)
            markdown = render_evidence_markdown(evidence)
            for forbidden in ("elapsed_s", "measured_throughput_fps", "total_wall_elapsed_s"):
                self.assertNotIn(forbidden, evidence_text)
                self.assertNotIn(forbidden, markdown)
            self.assertIn("required_stage_skipped", evidence_text)
            self.assertTrue(result["metrics"]["headless"]["elapsed_s"] >= 0.0)
            self.assertIsNone(result["metrics"]["gui"]["displayed"])

    def test_script_help_syntax_arguments_and_offline_contents(self) -> None:
        self.assertTrue(SCRIPT.is_file())
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        syntax = subprocess.run(
            ["bash", "-n", str(SCRIPT)], capture_output=True, text=True, timeout=10
        )
        self.assertEqual(syntax.returncode, 0, syntax.stderr)
        help_result = subprocess.run(
            ["bash", str(SCRIPT), "--help"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        for token in (
            "--gui-smoke",
            "--out-dir",
            "temporary storage",
            "evidence.json",
            "evidence.md",
            "metrics.json",
            "Required stage skips/failures fail",
            "never open a display",
            "No network fetch",
        ):
            self.assertIn(token, help_result.stdout)
        self.assertNotIn("DISPLAY result=ok", help_result.stdout)
        for bad_args in (["--bad"], ["--out-dir"]):
            bad = subprocess.run(
                ["bash", str(SCRIPT), *bad_args],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=10,
            )
            self.assertNotEqual(bad.returncode, 0)
        text = SCRIPT.read_text(encoding="utf-8")
        for token in (
            "set -euo pipefail",
            "source scripts/env.sh",
            "mktemp -d",
            "trap 'rm -rf \"$work\"' EXIT",
            "--gui-smoke",
            "--out-dir",
            "timeout 300",
            "tools.display_check",
            "evidence.json",
            "evidence.md",
            "metrics.json",
            "required-stages=failed",
            "timing-separation=failed",
            "evidence-json-sha256",
            "evidence-markdown-sha256",
            "metrics-json-sha256",
            "DISPLAY result=ok",
        ):
            self.assertIn(token, text)
        for forbidden in (
            "scripts/guest-build.sh",
            "scripts/guest-run.sh",
            "emulator/panel.py",
            "curl",
            "wget",
            "pip install",
            "dnf ",
            "apt-get",
            "sudo",
            "qemu-system-arm",
            "git commit",
            "git push",
        ):
            self.assertNotIn(forbidden, text)

    def test_script_headless_run_separates_deterministic_evidence_and_metrics(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "evidence-out"
            env = os.environ.copy()
            env["TMPDIR"] = tmp
            result = subprocess.run(
                ["bash", str(SCRIPT), "--out-dir", str(out_dir)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=300,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            for token in (
                "DISPLAY overall-status=passed",
                "DISPLAY required-passed=8/8",
                "DISPLAY optional-gui=skipped",
                "DISPLAY stage=arm_display_probe required=yes status=passed",
                "DISPLAY stage=arm_video_texture_probe required=yes status=passed",
                "DISPLAY stage=composition_overlay required=yes status=passed",
                "DISPLAY stage=gui_smoke required=no status=skipped",
                "DISPLAY required-stages=ok",
                "DISPLAY evidence-separate-timing=ok",
                "DISPLAY metrics-separate=ok",
                "DISPLAY evidence-json-sha256=",
                "DISPLAY evidence-markdown-sha256=",
                "DISPLAY metrics-json-sha256=",
                "DISPLAY out-dir=written",
                "DISPLAY result=ok",
            ):
                self.assertIn(token, result.stdout)
            self.assertNotIn(str(ROOT), result.stdout)
            self.assertNotIn(tmp, result.stdout)
            evidence_file = out_dir / "evidence.json"
            markdown_file = out_dir / "evidence.md"
            metrics_file = out_dir / "metrics.json"
            self.assertTrue(evidence_file.is_file())
            self.assertTrue(markdown_file.is_file())
            self.assertTrue(metrics_file.is_file())
            evidence_text = evidence_file.read_text(encoding="utf-8")
            markdown_text = markdown_file.read_text(encoding="utf-8")
            metrics_text = metrics_file.read_text(encoding="utf-8")
            evidence = json.loads(evidence_text)
            metrics = json.loads(metrics_text)
            self.assertEqual(evidence["schema"], EVIDENCE_SCHEMA)
            self.assertTrue(evidence["summary"]["ok"])
            self.assertEqual(evidence["summary"]["required_passed"], 8)
            self.assertEqual(evidence["summary"]["required_total"], 8)
            self.assertEqual(
                [item["name"] for item in evidence["stages"]],
                [
                    "environment",
                    "check_mesa_baseline",
                    "arm_display_probe",
                    "ffv1_clip",
                    "host_decode",
                    "arm_video_texture_probe",
                    "composition_overlay",
                    "headless_viewer_adapter",
                    "gui_smoke",
                ],
            )
            for forbidden in ("elapsed_s", "measured_throughput_fps", "total_wall_elapsed_s"):
                self.assertNotIn(forbidden, evidence_text)
                self.assertNotIn(forbidden, markdown_text)
            self.assertNotIn(str(ROOT), evidence_text)
            self.assertNotIn("/home/", evidence_text)
            self.assertEqual(metrics["schema"], "entrynav-display-metrics/v1")
            self.assertGreaterEqual(metrics["headless"]["elapsed_s"], 0.0)
            self.assertIsNone(metrics["headless"]["displayed"])
            self.assertIn("displayed", metrics["headless"]["unavailable"])
            self.assertIsNone(metrics["gui"]["displayed"])
            self.assertIsNone(metrics["gui"]["elapsed_s"])
            self.assertFalse(metrics["hardware_extrapolation"])
            self.assertEqual(list(Path(tmp).glob("entrynav-display-check.*")), [])


if __name__ == "__main__":
    unittest.main()
