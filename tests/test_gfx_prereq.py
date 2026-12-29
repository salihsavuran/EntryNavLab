from __future__ import annotations

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.gfx_build import tool_environment, tool_paths
from tools.gfx_prereq import (
    PREREQ_SCHEMA,
    GfxPrereqError,
    inspect_arm_graphics_prerequisites,
)
from tools.runtime_elf import inspect_elf

ROOT = Path(__file__).resolve().parents[1]
ACTUAL_SYSROOT = ROOT / ".lab/guest/sysroot"


class GfxPrereqTests(unittest.TestCase):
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
            raise AssertionError(
                f"command failed: {command}\nstdout={result.stdout}\nstderr={result.stderr}"
            )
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
        flags = []
        if target.startswith("armv7"):
            flags = ["-mcpu=cortex-a9", "-mfpu=vfpv3-d16", f"-mfloat-abi={float_abi}"]
        self.run_tool(
            [
                tools["clang"],
                f"--target={target}",
                *flags,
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

    def write_headers(self, sysroot: Path) -> None:
        for header in ("EGL/egl.h", "GLES2/gl2.h", "KHR/khrplatform.h", "EGL/eglext.h"):
            path = sysroot / "usr/include" / header
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                f"/* synthetic lab header {header} - not vendor content */\n"
                f"#define LAB_SYNTHETIC_{header.replace('/', '_').replace('.', '_')} 1\n",
                encoding="utf-8",
            )

    def build_valid_sysroot(self, base: Path) -> Path:
        sysroot = base / "sysroot"
        build = base / "build"
        self.write_headers(sysroot)
        lib_dir = sysroot / "usr/lib/arm-linux-gnueabihf"
        lib_dir.mkdir(parents=True, exist_ok=True)
        self.build_so(
            build,
            "loader",
            "int lab_loader_marker(void) { return 1; }\n",
            sysroot / "lib/arm-linux-gnueabihf/ld-linux-armhf.so.3",
            soname="ld-linux-armhf.so.3",
        )
        egl = self.build_so(
            build,
            "egl",
            "int egl_lab_symbol(void) { return 1; }\n",
            lib_dir / "libEGL.so.1",
            soname="libEGL.so.1",
        )
        os.symlink("libEGL.so.1", lib_dir / "libEGL.so")
        gles = self.build_so(
            build,
            "gles",
            "extern int egl_lab_symbol(void);\n"
            "int gles_lab_symbol(void) { return egl_lab_symbol() + 1; }\n",
            lib_dir / "libGLESv2.so.2",
            soname="libGLESv2.so.2",
            link_libraries=(egl,),
        )
        os.symlink("libGLESv2.so.2", lib_dir / "libGLESv2.so")
        self.assertIn("libEGL.so.1", inspect_elf(gles).needed)
        self.build_so(
            build,
            "swrast",
            "extern int egl_lab_symbol(void);\n"
            "int swrast_lab_symbol(void) { return egl_lab_symbol() + 2; }\n",
            lib_dir / "dri/swrast_dri.so",
            soname="swrast_dri.so",
            link_libraries=(egl,),
        )
        return sysroot

    def test_separate_categories_ready_without_x11_for_synthetic_sysroot(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            sysroot = self.build_valid_sysroot(base)
            report = inspect_arm_graphics_prerequisites(sysroot)
            self.assertEqual(report["schema"], PREREQ_SCHEMA)
            self.assertEqual(report["status"], "available")
            self.assertTrue(report["available"])
            self.assertEqual(report["blockers"], [])
            self.assertEqual(report["rejections"], [])
            self.assertFalse(report["rendering_tested"])
            self.assertFalse(report["x11_required_for_surfaceless"])
            categories = report["categories"]
            headers = categories["arm_headers"]
            self.assertTrue(headers["core_ready"])
            self.assertEqual(headers["missing"], [])
            self.assertEqual(
                sorted(entry["header"] for entry in headers["present"]),
                ["EGL/egl.h", "EGL/eglext.h", "GLES2/gl2.h", "KHR/khrplatform.h"],
            )
            self.assertTrue(all(entry["status"] == "present" for entry in headers["present"]))
            links = categories["link_names"]
            self.assertEqual(links["missing"], [])
            self.assertEqual(
                sorted(entry["name"] for entry in links["present"]),
                ["libEGL.so", "libGLESv2.so"],
            )
            runtime = categories["runtime_sonames"]
            self.assertEqual(runtime["missing"], [])
            by_name = {entry["name"]: entry for entry in runtime["present"]}
            self.assertEqual(by_name["libEGL.so.1"]["soname"], "libEGL.so.1")
            self.assertEqual(by_name["libGLESv2.so.2"]["soname"], "libGLESv2.so.2")
            self.assertIn("libEGL.so.1", by_name["libGLESv2.so.2"]["needed"])
            self.assertEqual(by_name["libEGL.so.1"]["abi_status"], "match")
            loader = categories["loader"]
            self.assertTrue(loader["ready"])
            self.assertEqual(
                loader["present"]["resolved_guest_path"],
                "/lib/arm-linux-gnueabihf/ld-linux-armhf.so.3",
            )
            self.assertEqual(loader["present"]["abi_status"], "match")
            transitives = categories["transitives"]
            self.assertEqual(
                transitives["components"]["EGL"]["status"], "untested_rendering"
            )
            self.assertEqual(
                transitives["components"]["GLESv2"]["status"], "untested_rendering"
            )
            self.assertEqual(
                transitives["components"]["X11"]["status"], "absent"
            )
            gles_provider = transitives["components"]["GLESv2"]["providers"][0]
            self.assertIn(
                "/usr/lib/arm-linux-gnueabihf/libEGL.so.1",
                gles_provider["transitive_providers"],
            )
            self.assertEqual(gles_provider["missing_transitives"], [])
            self.assertFalse(gles_provider["requires_x11"])
            x11 = categories["x11_separate"]
            self.assertFalse(x11["required_for_surfaceless"])
            self.assertEqual(x11["component"]["status"], "absent")
            mesa = categories["mesa_software_driver"]
            self.assertTrue(mesa["ready"])
            self.assertEqual(
                [driver["name"] for driver in mesa["drivers"]], ["swrast_dri.so"]
            )
            driver = mesa["drivers"][0]
            self.assertEqual(driver["status"], "complete_untested_rendering")
            self.assertIn(
                "/usr/lib/arm-linux-gnueabihf/libEGL.so.1",
                driver["transitive_providers"],
            )
            self.assertFalse(driver["rendering_tested"])
            serialized = json.dumps(report, sort_keys=True)
            self.assertNotIn(str(sysroot), serialized)
            self.assertNotIn(str(base), serialized)
            self.assertNotIn("/home/", serialized)

    def test_host_object_is_rejected_not_accepted_as_provider(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            sysroot = self.build_valid_sysroot(base)
            lib_dir = sysroot / "usr/lib/arm-linux-gnueabihf"
            (lib_dir / "libEGL.so.1").unlink()
            (lib_dir / "libEGL.so").unlink()
            host = self.build_so(
                base / "build",
                "host_egl",
                "int host_egl_symbol(void) { return 7; }\n",
                lib_dir / "libEGL.so.1",
                soname="libEGL.so.1",
                target="x86_64-linux-gnu",
            )
            os.symlink("libEGL.so.1", lib_dir / "libEGL.so")
            self.assertEqual(inspect_elf(host).machine, "EM_X86_64")
            report = inspect_arm_graphics_prerequisites(sysroot)
            self.assertEqual(report["status"], "rejected")
            self.assertFalse(report["available"])
            self.assertIn("link_name:libEGL.so:rejected", report["blockers"])
            self.assertIn("runtime_soname:libEGL.so.1:rejected", report["blockers"])
            host_rejections = [
                rejection
                for rejection in report["rejections"]
                if rejection["reason"] == "host_object"
            ]
            self.assertGreaterEqual(len(host_rejections), 2)
            self.assertTrue(
                all(rejection["machine"] == "EM_X86_64" for rejection in host_rejections)
            )
            self.assertEqual(
                [entry["name"] for entry in report["categories"]["link_names"]["present"]],
                ["libGLESv2.so"],
            )
            runtime_names = [
                entry["name"]
                for entry in report["categories"]["runtime_sonames"]["present"]
            ]
            self.assertEqual(runtime_names, ["libGLESv2.so.2"])
            self.assertNotIn(str(sysroot), json.dumps(report, sort_keys=True))

    def test_root_escape_symlinks_and_unsafe_search_dirs_are_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            sysroot = self.build_valid_sysroot(base)
            outside_lib = base / "outside.so"
            self.build_so(
                base / "build",
                "outside",
                "int outside(void) { return 9; }\n",
                outside_lib,
                soname="outside.so",
            )
            lib_dir = sysroot / "usr/lib/arm-linux-gnueabihf"
            (lib_dir / "libEGL.so").unlink()
            os.symlink("../../../../../outside.so", lib_dir / "libEGL.so")
            header_path = sysroot / "usr/include/EGL/egl.h"
            header_path.unlink()
            outside_header = base / "outside.h"
            outside_header.write_text("#define OUTSIDE 1\n", encoding="utf-8")
            os.symlink("../../../../../outside.h", header_path)
            report = inspect_arm_graphics_prerequisites(sysroot)
            self.assertEqual(report["status"], "rejected")
            self.assertFalse(report["available"])
            reasons = {
                (r["category"], r["candidate"], r["reason"])
                for r in report["rejections"]
            }
            self.assertIn(
                ("link_names", "libEGL.so", "root_escape"),
                reasons,
            )
            self.assertIn(
                ("arm_headers", "EGL/egl.h", "root_escape"),
                reasons,
            )
            self.assertIn("link_name:libEGL.so:rejected", report["blockers"])
            self.assertIn("header:EGL/egl.h:rejected", report["blockers"])
            self.assertNotIn(str(base), json.dumps(report, sort_keys=True))
        with self.assertRaises(GfxPrereqError):
            inspect_arm_graphics_prerequisites(
                ACTUAL_SYSROOT, search_dirs=("../lib",)
            )
        with self.assertRaises(GfxPrereqError):
            inspect_arm_graphics_prerequisites(
                ACTUAL_SYSROOT, include_dirs=("/usr/../include",)
            )

    def test_ambiguous_providers_are_rejected_not_chosen(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            sysroot = base / "sysroot"
            build = base / "build"
            self.write_headers(sysroot)
            first = self.build_so(
                build,
                "egl_a",
                "int egl_a(void) { return 1; }\n",
                sysroot / "lib/libEGL.so.1",
                soname="libEGL.so.1",
            )
            second = self.build_so(
                build,
                "egl_b",
                "int egl_b(void) { return 2; }\n",
                sysroot / "usr/lib/libEGL.so.1",
                soname="libEGL.so.1",
            )
            self.assertNotEqual(inspect_elf(first).sha256, inspect_elf(second).sha256)
            os.symlink("libEGL.so.1", sysroot / "lib/libEGL.so")
            os.symlink("libEGL.so.1", sysroot / "usr/lib/libEGL.so")
            report = inspect_arm_graphics_prerequisites(sysroot)
            self.assertEqual(report["status"], "rejected")
            self.assertFalse(report["available"])
            ambiguous = [
                rejection
                for rejection in report["rejections"]
                if rejection["reason"] == "ambiguous_provider"
            ]
            self.assertGreaterEqual(len(ambiguous), 2)
            categories = {r["category"] for r in ambiguous}
            self.assertEqual(categories, {"link_names", "runtime_sonames"})
            expected_providers = {
                "link_names": ["/lib/libEGL.so", "/usr/lib/libEGL.so"],
                "runtime_sonames": ["/lib/libEGL.so.1", "/usr/lib/libEGL.so.1"],
            }
            for rejection in ambiguous:
                self.assertEqual(
                    rejection["providers"],
                    expected_providers[rejection["category"]],
                )
            self.assertIn("link_name:libEGL.so:rejected", report["blockers"])
            self.assertIn("runtime_soname:libEGL.so.1:rejected", report["blockers"])
            self.assertEqual(report["categories"]["runtime_sonames"]["present"], [])

    def test_actual_lab_sysroot_reports_missing_categories_without_private_paths(self) -> None:
        report = inspect_arm_graphics_prerequisites(ACTUAL_SYSROOT)
        self.assertEqual(report["schema"], PREREQ_SCHEMA)
        self.assertEqual(report["status"], "unavailable")
        self.assertFalse(report["available"])
        self.assertEqual(report["rejections"], [])
        self.assertTrue(report["categories"]["loader"]["ready"])
        self.assertFalse(report["categories"]["arm_headers"]["core_ready"])
        self.assertEqual(report["categories"]["link_names"]["present"], [])
        self.assertEqual(report["categories"]["runtime_sonames"]["present"], [])
        self.assertFalse(report["categories"]["mesa_software_driver"]["ready"])
        self.assertIn("header:EGL/egl.h:missing", report["blockers"])
        self.assertIn("header:GLES2/gl2.h:missing", report["blockers"])
        self.assertIn("link_name:libEGL.so:missing", report["blockers"])
        self.assertIn("runtime_soname:libGLESv2.so.2:missing", report["blockers"])
        self.assertIn("mesa_software_driver:missing", report["blockers"])
        self.assertFalse(report["x11_required_for_surfaceless"])
        serialized = json.dumps(report, sort_keys=True)
        self.assertNotIn(str(ROOT), serialized)
        self.assertNotIn("/home/", serialized)


if __name__ == "__main__":
    unittest.main()
