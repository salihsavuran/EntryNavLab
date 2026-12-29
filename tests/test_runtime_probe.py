from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.runtime_elf import inspect_elf

ROOT = Path(__file__).resolve().parents[1]
TOOLCHAIN = ROOT / ".lab/root/usr/bin"
SYSROOT = ROOT / ".lab/guest/sysroot"
DEBIAN_LIBDIR = SYSROOT / "lib/arm-linux-gnueabihf"
LOADER = DEBIAN_LIBDIR / "ld-linux-armhf.so.3"
LIBC = DEBIAN_LIBDIR / "libc.so.6"
QEMU_ARM = TOOLCHAIN / "qemu-arm-static"


def _have_probe_dependencies() -> bool:
    return all(
        path.exists()
        for path in (LOADER, LIBC, QEMU_ARM)
    ) and ((TOOLCHAIN / "clang").exists() or shutil.which("clang"))


@unittest.skipUnless(
    _have_probe_dependencies(),
    "Clang, QEMU arm-static and Debian lab sysroot are required",
)
class RuntimeProbeTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.env = os.environ.copy()
        self.env["PATH"] = str(TOOLCHAIN) + os.pathsep + self.env.get("PATH", "")
        lib_dir = str(ROOT / ".lab/root/usr/lib64")
        existing = self.env.get("LD_LIBRARY_PATH", "")
        self.env["LD_LIBRARY_PATH"] = lib_dir + (os.pathsep + existing if existing else "")
        self.clang = str(TOOLCHAIN / "clang") if (TOOLCHAIN / "clang").exists() else "clang"
        self.ld_lld = str(TOOLCHAIN / "ld.lld") if (TOOLCHAIN / "ld.lld").exists() else "ld.lld"
        self.qemu = str(QEMU_ARM)
        self.probe = self.base / "probe"
        self.library = self.base / "libanswer.so.1"
        self.root = self.base / "disposable-root"
        self._build()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            list(args),
            cwd=self.base,
            env=self.env,
            capture_output=True,
            text=True,
            timeout=20,
        )
        if check and result.returncode != 0:
            raise AssertionError(f"command failed: {args}\n{result.stderr}")
        return result

    def _build(self) -> None:
        runtime = ROOT / "emulator/runtime"
        clang_common = [
            self.clang,
            "--target=armv7-linux-gnueabihf",
            "-mcpu=cortex-a9",
            "-mfpu=vfpv3-d16",
            "-mfloat-abi=hard",
            "-fno-asynchronous-unwind-tables",
            "-fno-unwind-tables",
        ]
        self._run(
            *clang_common,
            "-fPIC",
            "-c",
            str(runtime / "libanswer.c"),
            "-o",
            str(self.base / "libanswer.o"),
        )
        self._run(
            self.ld_lld,
            "-shared",
            "-soname",
            "libanswer.so.1",
            str(self.base / "libanswer.o"),
            "-o",
            str(self.library),
        )
        self._run(
            self.clang,
            "--target=armv7-linux-gnueabihf",
            "-mcpu=cortex-a9",
            "-mfpu=vfpv3-d16",
            "-mfloat-abi=hard",
            "-fPIE",
            "-nostdlib",
            "-fno-asynchronous-unwind-tables",
            "-fno-unwind-tables",
            "-fuse-ld=lld",
            "-Wl,-pie,--dynamic-linker=/lib/ld-linux.so.3",
            str(runtime / "probe.c"),
            f"-L{self.base}",
            "-l:libanswer.so.1",
            str(LIBC),
            "-o",
            str(self.probe),
        )

    def _make_disposable_root(self) -> None:
        libdir = self.root / "lib/arm-linux-gnueabihf"
        bindir = self.root / "bin"
        libdir.mkdir(parents=True)
        bindir.mkdir(parents=True)
        shutil.copy2(LOADER, libdir / "ld-linux-armhf.so.3")
        shutil.copy2(LIBC, libdir / "libc.so.6")
        os.symlink("ld-linux-armhf.so.3", self.root / "lib/ld-linux.so.3")
        os.symlink(
            "arm-linux-gnueabihf/ld-linux-armhf.so.3",
            self.root / "lib/ld-linux-armhf.so.3",
        )
        # Flat alias in the disposable lab copy so the loader's default /lib
        # search finds libc without modifying or copying beyond this temp root.
        os.symlink("arm-linux-gnueabihf/libc.so.6", self.root / "lib/libc.so.6")
        shutil.copy2(self.probe, bindir / "probe")
        shutil.copy2(self.library, self.root / "lib/libanswer.so.1")

    def test_layout_and_pt_interp_are_armv7_hard_float(self) -> None:
        probe_info = inspect_elf(self.probe)
        library_info = inspect_elf(self.library)
        self.assertEqual(probe_info.interp, "/lib/ld-linux.so.3")
        self.assertIn("libanswer.so.1", probe_info.needed)
        self.assertIn("libc.so.6", probe_info.needed)
        self.assertEqual(probe_info.class_bits, 32)
        self.assertTrue(probe_info.little_endian)
        self.assertEqual(probe_info.machine, "EM_ARM")
        self.assertEqual(probe_info.eabi_version, 5)
        self.assertEqual(probe_info.float_abi, "hard")
        self.assertEqual(probe_info.vfp_args, "vfp")
        self.assertEqual(library_info.soname, "libanswer.so.1")
        self.assertEqual(library_info.float_abi, "hard")
        self.assertIsNone(library_info.interp)

    def test_cross_library_call_returns_42_and_missing_library_fails(self) -> None:
        self._make_disposable_root()
        positive = subprocess.run(
            [
                self.qemu,
                "-L",
                str(self.root),
                str(self.root / "bin/probe"),
            ],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(positive.returncode, 42, positive.stderr)
        self.assertEqual(positive.stdout, "")

        (self.root / "lib/libanswer.so.1").unlink()
        negative = subprocess.run(
            [
                self.qemu,
                "-L",
                str(self.root),
                str(self.root / "bin/probe"),
            ],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertNotEqual(negative.returncode, 42)
        self.assertNotEqual(negative.returncode, 0)
        self.assertIn("libanswer.so.1", negative.stderr)
        self.assertIn("cannot open shared object file", negative.stderr)
        # Original sysroot files were only read into the disposable copy.
        self.assertTrue(LOADER.is_file())
        self.assertTrue(LIBC.is_file())

    def test_sources_are_original_lab_probes_without_host_display(self) -> None:
        for name in ("probe.c", "libanswer.c", "README.md"):
            self.assertTrue((ROOT / "emulator/runtime" / name).is_file())
        combined = "\n".join(
            (ROOT / "emulator/runtime" / name).read_text(encoding="utf-8")
            for name in ("probe.c", "libanswer.c")
        )
        for forbidden in ("system(", "popen(", "socket(", "connect(", "XOpenDisplay", "EGL", "vehicle", "BMW"):
            self.assertNotIn(forbidden, combined)


if __name__ == "__main__":
    unittest.main()
