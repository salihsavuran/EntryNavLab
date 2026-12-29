from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.runtime_elf import inspect_elf

ROOT = Path(__file__).resolve().parents[1]
TOOL_SOURCE = ROOT / "emulator/guest/vehicle_input_tool.c"
BUILD_SCRIPT = ROOT / "scripts/guest-build.sh"
TOOLCHAIN = ROOT / ".lab/root/usr/bin"
DEBIAN_LIBC = ROOT / ".lab/guest/sysroot/lib/arm-linux-gnueabihf/libc.so.6"


class VehicleInputToolHostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls._tmp.name)
        cls.binary = cls.base / "vehicle-input-host"
        compiled = subprocess.run(
            [
                "cc",
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-DENTRYNAV_VEHICLE_TOOL_HOST",
                str(TOOL_SOURCE),
                "-o",
                str(cls.binary),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        if compiled.returncode != 0:
            raise AssertionError(compiled.stderr)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def run_tool(self, data: bytes) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self.binary)],
            input=data.decode("ascii"),
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_valid_boundary_and_reset_frames(self) -> None:
        cases = [
            (b"VEH 1 100,1,30,1800\n", "FRAME 100 1 30 1800\n"),
            (b"VEH 1 0,0,0,0\n", "FRAME 0 0 0 0\n"),
            (b"VEH 1 86400000,1,300,12000\n", "FRAME 86400000 1 300 12000\n"),
            (b"VEH 1 100,1,0,0\n", "FRAME 100 1 0 0\n"),
            (b"VEH 1 RESET\n", "RESET\n"),
        ]
        for payload, expected in cases:
            with self.subTest(payload=payload):
                result = self.run_tool(payload)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, expected)
                self.assertEqual(result.stderr, "")

    def test_empty_truncated_and_too_long_frames_are_rejected(self) -> None:
        cases = [
            b"",
            b"VEH 1 100,1,30,1800",
            b"VEH 1 100,1,30\n",
            b"VEH 1 ",
            b"VEH 1 100,1,30,1800\r\n",
            b"VEH 1 100,1,30,1800\n\n",
            b"VEH 1 100,1,30,1800,1\n",
            b"VEH 1 100,1,-1,1800\n",
            b"VEH 1 1" + b"0" * 70 + b",1,0,0\n",
            b"XEH 1 100,1,30,1800\n",
        ]
        for payload in cases:
            with self.subTest(payload=payload[:24]):
                result = self.run_tool(payload)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, "ERROR syntax\n")

    def test_overflow_bounds_version_and_transition_errors(self) -> None:
        cases = [
            (b"VEH 1 86400001,1,0,0\n", "ERROR bounds\n"),
            (b"VEH 1 100,2,0,0\n", "ERROR bounds\n"),
            (b"VEH 1 100,1,301,0\n", "ERROR bounds\n"),
            (b"VEH 1 100,1,0,12001\n", "ERROR bounds\n"),
            (b"VEH 1 99999999999999999999999999999999,1,0,0\n", "ERROR bounds\n"),
            (b"VEH 2 100,1,30,1800\n", "ERROR version\n"),
            (b"VEH 2 RESET\n", "ERROR version\n"),
            (b"VEH 1 100,0,1,0\n", "ERROR transition\n"),
            (b"VEH 1 100,0,0,900\n", "ERROR transition\n"),
        ]
        for payload, expected in cases:
            with self.subTest(payload=payload[:30]):
                result = self.run_tool(payload)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stdout, expected)

    @unittest.skipUnless(
        DEBIAN_LIBC.is_file() and ((TOOLCHAIN / "clang").exists() or shutil.which("clang")),
        "cross Clang toolchain and Debian lab libc are required",
    )
    def test_cross_build_for_guest_wrapper_without_execution(self) -> None:
        clang = str(TOOLCHAIN / "clang") if (TOOLCHAIN / "clang").exists() else "clang"
        env = os.environ.copy()
        env["PATH"] = str(TOOLCHAIN) + os.pathsep + env.get("PATH", "")
        lib_dir = str(ROOT / ".lab/root/usr/lib64")
        existing = env.get("LD_LIBRARY_PATH", "")
        env["LD_LIBRARY_PATH"] = lib_dir + (os.pathsep + existing if existing else "")
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "vehicle-input"
            result = subprocess.run(
                [
                    clang,
                    "--target=armv7-linux-gnueabihf",
                    "-mcpu=cortex-a9",
                    "-mfpu=vfpv3-d16",
                    "-mfloat-abi=hard",
                    "-fPIE",
                    "-nostdlib",
                    "-fuse-ld=lld",
                    "-Wl,-pie,--dynamic-linker=/lib/ld-linux.so.3",
                    str(TOOL_SOURCE),
                    str(DEBIAN_LIBC),
                    "-o",
                    str(output),
                ],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            info = inspect_elf(output)
            self.assertEqual(info.interp, "/lib/ld-linux.so.3")
            self.assertEqual(info.machine, "EM_ARM")
            self.assertEqual(info.float_abi, "hard")
            self.assertIn("libc.so.6", info.needed)

    def test_guest_build_compiles_wrapper_alongside_glibc_probe(self) -> None:
        script = BUILD_SCRIPT.read_text(encoding="utf-8")
        self.assertIn("emulator/guest/runtime.c", script)
        self.assertIn('bin/runtime"', script)
        self.assertIn("emulator/guest/vehicle_input_tool.c", script)
        self.assertIn('bin/vehicle-input"', script)
        tool = TOOL_SOURCE.read_text(encoding="utf-8")
        self.assertIn('#include "runtime.c"', tool)
        self.assertIn("parse_vehicle_input(", tool)
        self.assertIn("entrynav_vehicle_tool", tool)
        runtime = (ROOT / "emulator/guest/runtime.c").read_text(encoding="utf-8")
        self.assertIn("gnu_get_libc_version", runtime)
        self.assertIn("parse_vehicle_input", runtime)


if __name__ == "__main__":
    unittest.main()
