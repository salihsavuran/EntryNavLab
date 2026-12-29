from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from tools.display_env import (
    ENV_SCHEMA,
    DisplayEnvError,
    inspect_command,
    inspect_display_environment,
    inspect_system_python_tk,
    inspect_tree,
)

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs/display.md"


class DisplayEnvTests(unittest.TestCase):
    def test_actual_environment_ready_and_document_matches_baseline(self) -> None:
        env = inspect_display_environment(ROOT)
        self.assertEqual(env["schema"], ENV_SCHEMA)
        self.assertTrue(env["roots"]["separate"])
        self.assertTrue(env["roots"]["mesa_present"])
        self.assertTrue(env["roots"]["guest_present"])
        self.assertTrue(env["mesa_tree"]["complete"])
        self.assertTrue(env["guest_sysroot"]["complete"])
        for tool in ("clang", "ld_lld", "qemu_arm", "readelf", "ffmpeg", "ffprobe"):
            self.assertEqual(env["tools"][tool]["status"], "present", env["tools"][tool])
            self.assertTrue(env["tools"][tool]["version"])
        self.assertIn("8.1.4", env["tools"]["ffmpeg"]["version"])
        self.assertIn("8.1.4", env["tools"]["ffprobe"]["version"])
        self.assertEqual(env["system_python_tk"]["status"], "present")
        self.assertEqual(env["system_python_tk"]["tk_version"], "9.0")
        self.assertEqual(env["missing_prerequisites"], [])
        self.assertEqual(env["failed_tools"], [])
        self.assertTrue(env["ready_for_headless"])
        self.assertTrue(env["ready_for_gui"])
        serialized = json.dumps(env, sort_keys=True)
        self.assertNotIn(str(ROOT), serialized)
        self.assertNotIn("/home/", serialized)
        doc = DOC.read_text(encoding="utf-8")
        for token in (
            "## DS-79",
            "bash scripts/check-mesa.sh",
            "checksum=288f79c5",
            "16x16",
            ".lab/mesa/root",
            ".lab/guest/sysroot",
            "swrast_dri.so",
            "50_mesa.json",
            "LIBGL_ALWAYS_SOFTWARE=1",
            "GALLIUM_DRIVER=softpipe",
            "ffmpeg 8.1.4",
            "ffprobe 8.1.4",
            "Tkinter 9.0",
            "missing",
            "failed",
            "Host/ARM boundaries",
        ):
            self.assertIn(token, doc)

    def test_missing_versus_failed_tools_and_tk_are_distinct(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            missing_bin = base / "does-not-exist"
            missing = inspect_command("ffmpeg", str(missing_bin), ("-version",))
            self.assertEqual(missing["status"], "missing")
            self.assertIsNone(missing["version"])

            failing = base / "failing-tool"
            failing.write_text("#!/bin/sh\necho boom >&2\nexit 3\n", encoding="utf-8")
            os.chmod(failing, 0o755)
            failed = inspect_command("ffmpeg", str(failing), ("-version",))
            self.assertEqual(failed["status"], "failed")
            self.assertEqual(failed["returncode"], 3)
            self.assertEqual(failed["reason"], "nonzero_exit")
            self.assertIn("boom", failed["diagnostic"])

            okay = base / "okay-tool"
            okay.write_text("#!/bin/sh\necho tool-version 1.2.3\n", encoding="utf-8")
            os.chmod(okay, 0o755)
            present = inspect_command("ffmpeg", str(okay), ("-version",))
            self.assertEqual(present["status"], "present")
            self.assertEqual(present["version"], "tool-version 1.2.3")

        missing_tk = inspect_system_python_tk("/no/such/python3")
        self.assertEqual(missing_tk["status"], "missing")
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            no_mod = base / "python-no-tk"
            no_mod.write_text(
                "#!/bin/sh\necho \"ModuleNotFoundError: No module named 'tkinter'\" >&2\nexit 1\n",
                encoding="utf-8",
            )
            os.chmod(no_mod, 0o755)
            tk_missing = inspect_system_python_tk(str(no_mod))
            self.assertEqual(tk_missing["status"], "missing")
            self.assertEqual(tk_missing["reason"], "tkinter_module_missing")
            broken = base / "python-broken"
            broken.write_text("#!/bin/sh\necho 'Tcl_Init failed' >&2\nexit 2\n", encoding="utf-8")
            os.chmod(broken, 0o755)
            tk_failed = inspect_system_python_tk(str(broken))
            self.assertEqual(tk_failed["status"], "failed")
            self.assertEqual(tk_failed["reason"], "import_failed")

    def test_empty_tree_and_environment_report_missing_without_failed_confusion(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            empty_mesa = base / "empty-mesa"
            empty_guest = base / "empty-guest"
            empty_mesa.mkdir()
            empty_guest.mkdir()
            tree = inspect_tree(empty_mesa, ("usr/include/EGL/egl.h",), ".lab/mesa/root")
            self.assertFalse(tree["complete"])
            self.assertEqual(tree["missing"], ["usr/include/EGL/egl.h"])

            failing = base / "failing"
            failing.write_text("#!/bin/sh\nexit 4\n", encoding="utf-8")
            os.chmod(failing, 0o755)
            overrides = {
                "clang": None,
                "ld_lld": None,
                "qemu_arm": None,
                "readelf": None,
                "ffmpeg": str(failing),
                "ffprobe": None,
            }
            env = inspect_display_environment(
                base,
                mesa_root=empty_mesa,
                guest_sysroot=empty_guest,
                system_python="/no/such/python3",
                tool_overrides=overrides,
            )
            self.assertFalse(env["ready_for_headless"])
            self.assertFalse(env["ready_for_gui"])
            self.assertEqual(env["tools"]["ffmpeg"]["status"], "failed")
            self.assertEqual(env["tools"]["ffprobe"]["status"], "missing")
            self.assertIn("tool:ffmpeg", env["failed_tools"])
            self.assertIn("tool:ffprobe", env["missing_prerequisites"])
            self.assertIn("tool:clang", env["missing_prerequisites"])
            self.assertIn("mesa:usr/include/EGL/egl.h", env["missing_prerequisites"])
            self.assertIn("gui:system_python_tkinter", env["missing_prerequisites"])
            self.assertNotIn("tool:ffmpeg", env["missing_prerequisites"])
        with self.assertRaises(DisplayEnvError):
            inspect_display_environment(ROOT, timeout_s=0)


if __name__ == "__main__":
    unittest.main()
