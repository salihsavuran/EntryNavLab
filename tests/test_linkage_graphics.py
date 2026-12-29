from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tools.linkage_graphics import (
    INVENTORY_SCHEMA,
    STATUSES,
    inventory_graphics_components,
)
from tools.linkage_probes import tool_environment, tool_paths
from tools.runtime_elf import inspect_elf

ROOT = Path(__file__).resolve().parents[1]


class LinkageGraphicsTests(unittest.TestCase):
    def run_tool(self, command: list[str], cwd: Path) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            command,
            cwd=cwd,
            env=tool_environment(ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        if result.returncode != 0:
            raise AssertionError(f"command failed: {command}\n{result.stderr}")
        return result

    def build_so(
        self,
        work: Path,
        name: str,
        source: str,
        output: Path,
        *,
        soname: str,
        target: str = "armv7-linux-gnueabihf",
        float_abi: str = "hard",
        link_libraries: tuple[Path, ...] = (),
    ) -> Path:
        tools = tool_paths(ROOT)
        work.mkdir(parents=True, exist_ok=True)
        source_path = work / f"{name}.c"
        object_path = work / f"{name}.o"
        source_path.write_text(source, encoding="utf-8")
        output.parent.mkdir(parents=True, exist_ok=True)
        self.run_tool(
            [
                tools["clang"],
                f"--target={target}",
                "-mcpu=cortex-a9",
                "-mfpu=vfpv3-d16",
                f"-mfloat-abi={float_abi}",
                "-fPIC",
                "-fno-asynchronous-unwind-tables",
                "-fno-unwind-tables",
                "-ffreestanding",
                "-fno-builtin",
                "-c",
                str(source_path),
                "-o",
                str(object_path),
            ],
            work,
        )
        self.run_tool(
            [
                tools["ld_lld"],
                "-shared",
                "-soname",
                soname,
                "--build-id=sha1",
                str(object_path),
                *(str(path) for path in link_libraries),
                "-o",
                str(output),
            ],
            work,
        )
        return output

    def test_headless_egl_gles_do_not_require_x11(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            sysroot = base / "sysroot"
            build = base / "build"
            egl = self.build_so(
                build,
                "egl",
                "int egl_lab_symbol(void) { return 1; }\n",
                sysroot / "lib/libEGL.so.1",
                soname="libEGL.so.1",
            )
            self.build_so(
                build,
                "gles",
                "extern int egl_lab_symbol(void);\n"
                "int gles_lab_symbol(void) { return egl_lab_symbol(); }\n",
                sysroot / "lib/libGLESv2.so.2",
                soname="libGLESv2.so.2",
                link_libraries=(egl,),
            )
            report = inventory_graphics_components(sysroot)
            self.assertEqual(report["schema"], INVENTORY_SCHEMA)
            by_component = {
                row["component"]: row for row in report["components"]
            }
            self.assertEqual(by_component["EGL"]["status"], "untested_rendering")
            self.assertEqual(
                by_component["GLESv2"]["status"], "untested_rendering"
            )
            self.assertEqual(by_component["X11"]["status"], "absent")
            self.assertFalse(by_component["EGL"]["requires_x11"])
            self.assertFalse(by_component["GLESv2"]["requires_x11"])
            self.assertFalse(by_component["EGL"]["rendering_tested"])
            self.assertFalse(by_component["GLESv2"]["rendering_tested"])
            gles_provider = by_component["GLESv2"]["providers"][0]
            self.assertEqual(gles_provider["abi_status"], "match")
            self.assertIn("/lib/libEGL.so.1", gles_provider["transitive_providers"])
            self.assertEqual(gles_provider["missing_transitives"], [])
            self.assertEqual(gles_provider["provider_status"], "untested_rendering")
            self.assertEqual(
                report["summary"],
                {
                    "absent": 1,
                    "unresolved_transitives": 0,
                    "abi_mismatch": 0,
                    "untested_rendering": 2,
                    "total": 3,
                },
            )
            self.assertEqual(inspect_elf(sysroot / "lib/libEGL.so.1").soname, "libEGL.so.1")
            rendered = json.dumps(report, sort_keys=True)
            self.assertNotIn(str(sysroot), rendered)
            self.assertNotIn(str(base), rendered)

    def test_unresolved_transitive_is_reported_without_guessing_edges(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            sysroot = base / "sysroot"
            build = base / "build"
            egl = self.build_so(
                build,
                "egl",
                "int egl_lab_symbol(void) { return 1; }\n",
                build / "out/libEGL.so.1",
                soname="libEGL.so.1",
            )
            gles = self.build_so(
                build,
                "gles",
                "extern int egl_lab_symbol(void);\n"
                "int gles_lab_symbol(void) { return egl_lab_symbol(); }\n",
                sysroot / "lib/libGLESv2.so.2",
                soname="libGLESv2.so.2",
                link_libraries=(egl,),
            )
            self.assertIn(
                "libEGL.so.1", inspect_elf(gles).needed
            )
            report = inventory_graphics_components(sysroot)
            by_component = {
                row["component"]: row for row in report["components"]
            }
            self.assertEqual(by_component["EGL"]["status"], "absent")
            self.assertEqual(
                by_component["GLESv2"]["status"], "unresolved_transitives"
            )
            provider = by_component["GLESv2"]["providers"][0]
            self.assertEqual(provider["provider_status"], "unresolved_transitives")
            self.assertEqual(
                provider["missing_transitives"],
                [
                    {
                        "soname": "libEGL.so.1",
                        "required_by": "/lib/libGLESv2.so.2",
                    }
                ],
            )
            self.assertEqual(by_component["X11"]["status"], "absent")

    def test_abi_mismatch_is_separate_from_absent_and_unresolved(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            sysroot = base / "sysroot"
            build = base / "build"
            self.build_so(
                build,
                "x11",
                "int x11_lab_symbol(void) { return 1; }\n",
                sysroot / "lib/libX11.so.6",
                soname="libX11.so.6",
                target="armv7-linux-gnueabi",
                float_abi="soft",
            )
            report = inventory_graphics_components(sysroot)
            by_component = {
                row["component"]: row for row in report["components"]
            }
            self.assertEqual(by_component["X11"]["status"], "abi_mismatch")
            provider = by_component["X11"]["providers"][0]
            self.assertEqual(provider["provider_status"], "abi_mismatch")
            self.assertEqual(provider["abi_status"], "mismatch")
            self.assertIn("float_abi", provider["abi_mismatched_fields"])
            self.assertEqual(by_component["EGL"]["status"], "absent")
            self.assertEqual(by_component["GLESv2"]["status"], "absent")
            self.assertEqual(report["summary"]["abi_mismatch"], 1)
            self.assertEqual(report["summary"]["absent"], 2)

    def test_all_absent_synthetic_and_local_lab_sysroot_cli(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            sysroot = Path(folder) / "sysroot"
            (sysroot / "lib").mkdir(parents=True)
            report = inventory_graphics_components(sysroot)
            self.assertEqual(
                {row["component"]: row["status"] for row in report["components"]},
                {"EGL": "absent", "GLESv2": "absent", "X11": "absent"},
            )
            self.assertEqual(report["summary"]["absent"], 3)
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "tools.linkage_graphics",
                    "--sysroot",
                    str(sysroot),
                ],
                cwd=ROOT,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            parsed = json.loads(result.stdout)
            self.assertEqual(parsed["summary"]["absent"], 3)
        local_report = inventory_graphics_components(
            ROOT / ".lab/guest/sysroot"
        )
        self.assertEqual(local_report["schema"], INVENTORY_SCHEMA)
        for component in local_report["components"]:
            self.assertIn(component["status"], STATUSES)
            self.assertFalse(component["rendering_tested"])
        self.assertNotIn(str(ROOT), json.dumps(local_report, sort_keys=True))

    def test_inventory_source_is_static_and_no_display_access(self) -> None:
        source = (ROOT / "tools/linkage_graphics.py").read_text(encoding="utf-8")
        for forbidden in (
            "subprocess",
            "ctypes",
            "CDLL",
            "dlopen",
            "XOpenDisplay",
            "tkinter",
            "socket",
            "os.system",
        ):
            self.assertNotIn(forbidden, source)


if __name__ == "__main__":
    unittest.main()
