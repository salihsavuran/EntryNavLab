from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/check-gfx.sh"


class CheckGfxScriptTests(unittest.TestCase):
    def test_script_help_arguments_syntax_and_offline_contents(self) -> None:
        self.assertTrue(SCRIPT.is_file())
        self.assertTrue(os.access(SCRIPT, os.X_OK))
        syntax = subprocess.run(
            ["bash", "-n", str(SCRIPT)],
            capture_output=True,
            text=True,
            timeout=10,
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
            "--require-egl",
            "CPU path must pass",
            "temporary storage",
            "SKIPPED",
            "fingerprints remain unchanged",
            "never fetches",
            "accesses the network",
        ):
            self.assertIn(token, help_result.stdout)
        self.assertNotIn("GFX result=ok", help_result.stdout)
        for bad_args in (["--unexpected"], ["--require-egl", "--unexpected"]):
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
            "--require-egl",
            "timeout 180",
            "timeout 90",
            "timeout 30",
            "tools.gfx_summary",
            "tools.linkage_sysroot",
            "--fingerprint",
            "guest_fingerprint",
            "GFX optional-egl=SKIPPED",
            "GFX require-egl=failed",
            "GFX sysroot-unchanged=ok",
            "GFX guest-artifacts-unchanged=ok",
            "GFX summary-json-sha256",
            "GFX summary-markdown-sha256",
            "GFX result=ok",
            "sha256sum \"$work/summary.json\"",
            "sha256sum \"$work/summary.md\"",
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

    def test_script_runs_cpu_path_and_require_egl_separates_skip_with_cleanup(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env = os.environ.copy()
            env["TMPDIR"] = tmp
            normal = subprocess.run(
                ["bash", str(SCRIPT)],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=180,
            )
            self.assertEqual(normal.returncode, 0, normal.stderr + normal.stdout)
            for token in (
                "GFX sysroot-fingerprint=ok",
                "GFX guest-artifacts-fingerprint=ok",
                "GFX summary-generation=ok",
                "GFX cpu=ok width=4 height=3",
                "GFX scene=ok frames=3",
                "GFX determinism=ok fresh-runs=2",
                "GFX optional-egl=SKIPPED prerequisites=",
                "EGL/egl.h",
                "mesa_software_driver",
                "GFX summary-json-sha256=",
                "GFX summary-markdown-sha256=",
                "GFX sysroot-unchanged=ok",
                "GFX guest-artifacts-unchanged=ok",
                "GFX result=ok",
            ):
                self.assertIn(token, normal.stdout)
            self.assertNotIn(str(ROOT), normal.stdout)
            self.assertNotIn(tmp, normal.stdout)
            self.assertEqual(list(Path(tmp).iterdir()), [])
            normal_hashes = {
                line.split("=")[0]: line.split("=", 1)[1]
                for line in normal.stdout.splitlines()
                if line.startswith(("GFX summary-json-sha256=", "GFX summary-markdown-sha256="))
            }
            self.assertEqual(len(normal_hashes), 2)

            required = subprocess.run(
                ["bash", str(SCRIPT), "--require-egl"],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=180,
            )
            self.assertNotEqual(required.returncode, 0)
            self.assertIn("GFX cpu=ok width=4 height=3", required.stdout)
            self.assertIn("GFX optional-egl=SKIPPED prerequisites=", required.stdout)
            self.assertIn("GFX require-egl=failed", required.stdout)
            self.assertIn("GFX sysroot-unchanged=ok", required.stdout)
            self.assertIn("GFX guest-artifacts-unchanged=ok", required.stdout)
            self.assertIn("GFX result=failed", required.stdout)
            required_hashes = {
                line.split("=")[0]: line.split("=", 1)[1]
                for line in required.stdout.splitlines()
                if line.startswith(("GFX summary-json-sha256=", "GFX summary-markdown-sha256="))
            }
            self.assertEqual(required_hashes, normal_hashes)
            self.assertEqual(list(Path(tmp).iterdir()), [])


if __name__ == "__main__":
    unittest.main()
