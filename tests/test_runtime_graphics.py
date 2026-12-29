from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tools.runtime_graphics import (
    expected_checksum,
    fnv1a,
    graphics_smoke,
    inspect_graphics_prerequisites,
    parse_graphics_evidence,
)

ROOT = Path(__file__).resolve().parents[1]
TOOLCHAIN = ROOT / ".lab/root/usr/bin"
LOADER = ROOT / ".lab/guest/sysroot/lib/arm-linux-gnueabihf/ld-linux-armhf.so.3"

FAKE_EGL_H = r"""
#ifndef FAKE_EGL_H
#define FAKE_EGL_H
typedef int EGLint;
typedef unsigned int EGLBoolean;
typedef unsigned int EGLenum;
typedef void *EGLDisplay;
typedef void *EGLConfig;
typedef void *EGLSurface;
typedef void *EGLContext;
typedef void (*__eglMustCastToProperFunctionPointerType)(void);
#define EGL_DEFAULT_DISPLAY ((void *)0)
#define EGL_NO_DISPLAY ((EGLDisplay)0)
#define EGL_NO_CONTEXT ((EGLContext)0)
#define EGL_NO_SURFACE ((EGLSurface)0)
#define EGL_TRUE 1
#define EGL_FALSE 0
#define EGL_SUCCESS 0x3000
#define EGL_OPENGL_ES_API 0x30A0
#define EGL_SURFACE_TYPE 0x3033
#define EGL_PBUFFER_BIT 0x0001
#define EGL_RENDERABLE_TYPE 0x3040
#define EGL_OPENGL_ES2_BIT 0x0004
#define EGL_RED_SIZE 0x3023
#define EGL_GREEN_SIZE 0x3024
#define EGL_BLUE_SIZE 0x3025
#define EGL_ALPHA_SIZE 0x3026
#define EGL_NONE 0x3038
#define EGL_WIDTH 0x3057
#define EGL_HEIGHT 0x3056
#define EGL_CONTEXT_CLIENT_VERSION 0x3098
__eglMustCastToProperFunctionPointerType eglGetProcAddress(const char *procname);
EGLBoolean eglInitialize(EGLDisplay dpy, EGLint *major, EGLint *minor);
EGLBoolean eglBindAPI(EGLenum api);
EGLBoolean eglChooseConfig(EGLDisplay dpy, const EGLint *attrib_list,
    EGLConfig *configs, EGLint config_size, EGLint *num_config);
EGLSurface eglCreatePbufferSurface(EGLDisplay dpy, EGLConfig config,
    const EGLint *attrib_list);
EGLContext eglCreateContext(EGLDisplay dpy, EGLConfig config,
    EGLContext share_context, const EGLint *attrib_list);
EGLBoolean eglMakeCurrent(EGLDisplay dpy, EGLSurface draw, EGLSurface read,
    EGLContext ctx);
EGLBoolean eglDestroyContext(EGLDisplay dpy, EGLContext ctx);
EGLBoolean eglDestroySurface(EGLDisplay dpy, EGLSurface surface);
EGLBoolean eglTerminate(EGLDisplay dpy);
#endif
"""

FAKE_GL2_H = r"""
#ifndef FAKE_GL2_H
#define FAKE_GL2_H
typedef unsigned int GLenum;
typedef unsigned char GLboolean;
typedef unsigned int GLbitfield;
typedef int GLint;
typedef int GLsizei;
typedef float GLfloat;
typedef void GLvoid;
#define GL_COLOR_BUFFER_BIT 0x00004000
#define GL_RGBA 0x1908
#define GL_UNSIGNED_BYTE 0x1401
void glViewport(GLint x, GLint y, GLsizei width, GLsizei height);
void glClearColor(GLfloat red, GLfloat green, GLfloat blue, GLfloat alpha);
void glClear(GLbitfield mask);
void glReadPixels(GLint x, GLint y, GLsizei width, GLsizei height,
    GLenum format, GLenum type, GLvoid *pixels);
#endif
"""

FAKE_EGL_C = r"""
#include <EGL/egl.h>
static int dummy;
static int text_equal(const char *a, const char *b) {
    while (*a && *b && *a == *b) { ++a; ++b; }
    return *a == *b;
}
static EGLDisplay fake_platform(EGLenum platform, void *native_display,
    const EGLint *attrib_list) {
    (void)platform; (void)native_display; (void)attrib_list;
    return (EGLDisplay)&dummy;
}
__eglMustCastToProperFunctionPointerType eglGetProcAddress(const char *name) {
    if (text_equal(name, "eglGetPlatformDisplayEXT")) {
        return (__eglMustCastToProperFunctionPointerType)fake_platform;
    }
    return (__eglMustCastToProperFunctionPointerType)0;
}
EGLBoolean eglInitialize(EGLDisplay dpy, EGLint *major, EGLint *minor) {
    (void)dpy;
    if (major) *major = 1;
    if (minor) *minor = 4;
    return EGL_TRUE;
}
EGLBoolean eglBindAPI(EGLenum api) { (void)api; return EGL_TRUE; }
EGLBoolean eglChooseConfig(EGLDisplay dpy, const EGLint *attrib_list,
    EGLConfig *configs, EGLint config_size, EGLint *num_config) {
    (void)dpy; (void)attrib_list;
    if (config_size < 1 || !configs || !num_config) return EGL_FALSE;
    configs[0] = (EGLConfig)&dummy;
    *num_config = 1;
    return EGL_TRUE;
}
EGLSurface eglCreatePbufferSurface(EGLDisplay dpy, EGLConfig config,
    const EGLint *attrib_list) {
    (void)dpy; (void)config; (void)attrib_list;
    return (EGLSurface)&dummy;
}
EGLContext eglCreateContext(EGLDisplay dpy, EGLConfig config,
    EGLContext share_context, const EGLint *attrib_list) {
    (void)dpy; (void)config; (void)share_context; (void)attrib_list;
    return (EGLContext)&dummy;
}
EGLBoolean eglMakeCurrent(EGLDisplay dpy, EGLSurface draw, EGLSurface read,
    EGLContext ctx) {
    (void)dpy; (void)draw; (void)read; (void)ctx;
    return EGL_TRUE;
}
EGLBoolean eglDestroyContext(EGLDisplay dpy, EGLContext ctx) {
    (void)dpy; (void)ctx; return EGL_TRUE;
}
EGLBoolean eglDestroySurface(EGLDisplay dpy, EGLSurface surface) {
    (void)dpy; (void)surface; return EGL_TRUE;
}
EGLBoolean eglTerminate(EGLDisplay dpy) { (void)dpy; return EGL_TRUE; }
"""

FAKE_GLES_C = r"""
#include <GLES2/gl2.h>
static unsigned char pixels[4 * 4 * 4];
static float clear_r, clear_g, clear_b, clear_a;
static unsigned char convert(float value) {
    if (value <= 0.0f) return 0;
    if (value >= 1.0f) return 255;
    return (unsigned char)(value * 255.0f + 0.5f);
}
void glViewport(GLint x, GLint y, GLsizei width, GLsizei height) {
    (void)x; (void)y; (void)width; (void)height;
}
void glClearColor(GLfloat red, GLfloat green, GLfloat blue, GLfloat alpha) {
    clear_r = red; clear_g = green; clear_b = blue; clear_a = alpha;
}
void glClear(GLbitfield mask) {
    (void)mask;
#ifdef STUB_WRONG_COLOR
    for (unsigned i = 0; i < sizeof(pixels); ++i) pixels[i] = 0;
#else
    unsigned char values[4] = {
        convert(clear_r), convert(clear_g), convert(clear_b), convert(clear_a)
    };
    for (unsigned i = 0; i < sizeof(pixels); i += 4) {
        pixels[i] = values[0];
        pixels[i + 1] = values[1];
        pixels[i + 2] = values[2];
        pixels[i + 3] = values[3];
    }
#endif
}
void glReadPixels(GLint x, GLint y, GLsizei width, GLsizei height,
    GLenum format, GLenum type, GLvoid *out) {
    (void)format; (void)type;
    unsigned char *dest = (unsigned char *)out;
    for (int row = 0; row < height; ++row) {
        for (int col = 0; col < width; ++col) {
            int source_x = x + col;
            int source_y = y + row;
            int source = (source_y * 4 + source_x) * 4;
            int target = (row * width + col) * 4;
            for (int c = 0; c < 4; ++c) dest[target + c] = pixels[source + c];
        }
    }
}
"""


def _have_tools() -> bool:
    return LOADER.is_file() and ((TOOLCHAIN / "clang").exists() or shutil.which("clang"))


@unittest.skipUnless(_have_tools(), "Clang/LLD/QEMU and loader are required")
class RuntimeGraphicsTests(unittest.TestCase):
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

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _run(self, *args: str) -> None:
        result = subprocess.run(
            list(args), cwd=self.base, env=self.env, capture_output=True, text=True, timeout=30
        )
        if result.returncode != 0:
            raise AssertionError(f"command failed: {args}\n{result.stderr}")

    def _build_fake_backend(self, wrong_color: bool = False, label: str = "pass") -> tuple[Path, Path]:
        include = self.base / f"fake-include-{label}"
        (include / "EGL").mkdir(parents=True)
        (include / "GLES2").mkdir()
        (include / "EGL/egl.h").write_text(FAKE_EGL_H, encoding="utf-8")
        (include / "GLES2/gl2.h").write_text(FAKE_GL2_H, encoding="utf-8")
        sources = self.base / f"fake-src-{label}"
        sources.mkdir()
        (sources / "egl.c").write_text(FAKE_EGL_C, encoding="utf-8")
        (sources / "gles.c").write_text(FAKE_GLES_C, encoding="utf-8")
        sysroot = self.base / f"fake-sysroot-{label}"
        (sysroot / "lib").mkdir(parents=True)
        shutil.copy2(LOADER, sysroot / "lib/ld-linux.so.3")
        common = [
            self.clang,
            "--target=armv7-linux-gnueabihf",
            "-mcpu=cortex-a9",
            "-mfpu=vfpv3-d16",
            "-mfloat-abi=hard",
            "-fPIC",
            "-fno-asynchronous-unwind-tables",
            "-fno-unwind-tables",
            "-I",
            str(include),
        ]
        self._run(*common, "-c", str(sources / "egl.c"), "-o", str(sources / "egl.o"))
        gles_flags = ["-DSTUB_WRONG_COLOR"] if wrong_color else []
        self._run(
            *common,
            *gles_flags,
            "-c",
            str(sources / "gles.c"),
            "-o",
            str(sources / "gles.o"),
        )
        self._run(
            self.ld_lld,
            "-shared",
            "-soname",
            "libEGL.so",
            str(sources / "egl.o"),
            "-o",
            str(sysroot / "lib/libEGL.so"),
        )
        self._run(
            self.ld_lld,
            "-shared",
            "-soname",
            "libGLESv2.so",
            str(sources / "gles.o"),
            "-o",
            str(sysroot / "lib/libGLESv2.so"),
        )
        return include, sysroot

    def test_missing_prerequisites_skip_without_running_probe(self) -> None:
        include = self.base / "empty-include"
        library = self.base / "empty-lib"
        include.mkdir()
        library.mkdir()
        prereqs = inspect_graphics_prerequisites([include], [library])
        self.assertFalse(prereqs["available"])
        self.assertEqual(prereqs["missing_headers"], ["EGL/egl.h", "GLES2/gl2.h"])
        self.assertEqual(prereqs["missing_libraries"], ["libEGL.so", "libGLESv2.so", "libX11.so.6", "libxcb.so.1"])
        self.assertEqual(prereqs["x11_xcb_missing"], ["libX11.so.6", "libxcb.so.1"])
        with mock.patch("tools.runtime_graphics.subprocess.run", side_effect=AssertionError("ran")):
            result = graphics_smoke(ROOT, self.base / "missing-sysroot", [include], [library])
        self.assertEqual(result["status"], "skipped")
        self.assertEqual(result["reason"], "missing graphics prerequisites")
        self.assertIsNone(result["evidence"])
        self.assertFalse(prereqs["available"])

    def test_fake_offscreen_backend_requires_valid_pixel_evidence(self) -> None:
        include, sysroot = self._build_fake_backend(label="pass")
        result = graphics_smoke(
            ROOT,
            sysroot,
            [include],
            [sysroot / "lib"],
            work_directory=self.base / "work-pass",
        )
        self.assertEqual(result["status"], "passed", result)
        self.assertEqual(result["evidence"]["width"], 4)
        self.assertEqual(result["evidence"]["height"], 4)
        self.assertEqual(result["evidence"]["pixel"], "4080c0ff")
        self.assertEqual(result["evidence"]["checksum_value"], expected_checksum())
        self.assertEqual(
            fnv1a(bytes([64, 128, 192, 255]) * 16), expected_checksum()
        )
        self.assertIn("checksum=", result["evidence"]["line"])

        wrong_include, wrong_sysroot = self._build_fake_backend(wrong_color=True, label="wrong")
        failed = graphics_smoke(
            ROOT,
            wrong_sysroot,
            [wrong_include],
            [wrong_sysroot / "lib"],
            work_directory=self.base / "work-fail",
        )
        self.assertEqual(failed["status"], "failed")
        self.assertEqual(failed["reason"], "missing or invalid rendering evidence")
        self.assertIsNone(failed["evidence"])
        self.assertIn("GRAPHICS error=pixel_mismatch", failed["stdout"])
        self.assertNotEqual(failed["returncode"], 0)

    def test_evidence_parser_rejects_bad_pixels_or_checksum(self) -> None:
        good = f"noise\nGRAPHICS offscreen=egl_gles2 width=4 height=4 pixel=4080c0ff checksum={expected_checksum():08x}\n"
        parsed = parse_graphics_evidence(good)
        self.assertIsNotNone(parsed)
        self.assertEqual(parsed["pixel"], "4080c0ff")
        self.assertIsNone(parse_graphics_evidence(good.replace("4080c0ff", "00000000")))
        self.assertIsNone(parse_graphics_evidence(good.replace(f"{expected_checksum():08x}", "00000000")))
        self.assertIsNone(parse_graphics_evidence("GRAPHICS error=pixel_mismatch\n"))

    def test_probe_never_uses_host_display_and_cli_checks_local_missing(self) -> None:
        source = (ROOT / "emulator/runtime/graphics_probe.c").read_text(encoding="utf-8")
        for forbidden in ("XOpenDisplay", "wl_display_connect", "socket(", "eglGetDisplay(", "x11"):
            self.assertNotIn(forbidden, source)
        self.assertIn("EGL_PLATFORM_SURFACELESS_MESA", source)
        self.assertIn("glReadPixels", source)
        include = self.base / "empty-include"
        library = self.base / "empty-lib"
        include.mkdir()
        library.mkdir()
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "tools.runtime_graphics",
                "--include-dir",
                str(include),
                "--library-dir",
                str(library),
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        parsed = json.loads(result.stdout)
        self.assertFalse(parsed["available"])
        self.assertEqual(parsed["missing_headers"], ["EGL/egl.h", "GLES2/gl2.h"])
        self.assertIn("libEGL.so", parsed["missing_libraries"])
        self.assertIn("libGLESv2.so", parsed["missing_libraries"])


if __name__ == "__main__":
    unittest.main()
