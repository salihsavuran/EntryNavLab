from __future__ import annotations

import hashlib
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tools.gfx_build import tool_environment, tool_paths
from tools.gfx_shader import (
    SHADER_HEIGHT,
    SHADER_PATTERN,
    SHADER_PROBE_SOURCE,
    SHADER_SAMPLES,
    SHADER_WIDTH,
    compile_shader_probe,
    expected_pixel,
    expected_shader_checksum,
    expected_shader_rgba,
    fnv1a,
    parse_shader_error,
    parse_shader_evidence,
    verify_interior_samples,
)

ROOT = Path(__file__).resolve().parents[1]

EGL_HEADER = r"""
#ifndef LAB_STUB_EGL_EGL_H
#define LAB_STUB_EGL_EGL_H
typedef int EGLint;
typedef unsigned int EGLBoolean;
typedef unsigned int EGLenum;
typedef void *EGLDisplay;
typedef void *EGLConfig;
typedef void *EGLSurface;
typedef void *EGLContext;
typedef void *EGLNativeDisplayType;
#define EGL_DEFAULT_DISPLAY ((EGLNativeDisplayType)0)
#define EGL_NO_DISPLAY ((EGLDisplay)0)
#define EGL_NO_SURFACE ((EGLSurface)0)
#define EGL_NO_CONTEXT ((EGLContext)0)
#define EGL_OPENGL_ES_API 0x30A0u
#define EGL_PBUFFER_BIT 0x0001
#define EGL_OPENGL_ES2_BIT 0x0004
#define EGL_SURFACE_TYPE 0x3033
#define EGL_RENDERABLE_TYPE 0x3040
#define EGL_RED_SIZE 0x3024
#define EGL_GREEN_SIZE 0x3023
#define EGL_BLUE_SIZE 0x3022
#define EGL_ALPHA_SIZE 0x3021
#define EGL_NONE 0x3038
#define EGL_WIDTH 0x3057
#define EGL_HEIGHT 0x3056
#define EGL_CONTEXT_CLIENT_VERSION 0x3098
#define EGL_PLATFORM_SURFACELESS_MESA 0x31DD
typedef void (*__eglMustCastToProperFunctionPointerType)(void);
__eglMustCastToProperFunctionPointerType eglGetProcAddress(const char *procname);
EGLBoolean eglInitialize(EGLDisplay dpy, EGLint *major, EGLint *minor);
EGLBoolean eglBindAPI(EGLenum api);
EGLBoolean eglChooseConfig(EGLDisplay dpy, const EGLint *attrib, EGLConfig *configs, EGLint size, EGLint *num);
EGLSurface eglCreatePbufferSurface(EGLDisplay dpy, EGLConfig config, const EGLint *attrib);
EGLContext eglCreateContext(EGLDisplay dpy, EGLConfig config, EGLContext share, const EGLint *attrib);
EGLBoolean eglMakeCurrent(EGLDisplay dpy, EGLSurface draw, EGLSurface read, EGLContext ctx);
EGLBoolean eglDestroyContext(EGLDisplay dpy, EGLContext ctx);
EGLBoolean eglDestroySurface(EGLDisplay dpy, EGLSurface surface);
EGLBoolean eglTerminate(EGLDisplay dpy);
#endif
"""

GLES2_HEADER = r"""
#ifndef LAB_STUB_GLES2_GL2_H
#define LAB_STUB_GLES2_GL2_H
typedef unsigned int GLenum;
typedef unsigned char GLboolean;
typedef unsigned int GLbitfield;
typedef void GLvoid;
typedef int GLint;
typedef unsigned int GLuint;
typedef int GLsizei;
typedef float GLfloat;
typedef char GLchar;
typedef int GLsizeiptr;
#define GL_FALSE 0
#define GL_NO_ERROR 0
#define GL_COLOR_BUFFER_BIT 0x00004000u
#define GL_DEPTH_TEST 0x0B71u
#define GL_TRIANGLES 0x0004u
#define GL_UNSIGNED_BYTE 0x1401u
#define GL_FLOAT 0x1406u
#define GL_RGBA 0x1908u
#define GL_VERTEX_SHADER 0x8B31u
#define GL_FRAGMENT_SHADER 0x8B30u
#define GL_COMPILE_STATUS 0x8B81u
#define GL_LINK_STATUS 0x8B82u
#define GL_ARRAY_BUFFER 0x8892u
#define GL_STATIC_DRAW 0x88E4u
GLenum glGetError(void);
void glViewport(GLint, GLint, GLsizei, GLsizei);
void glDisable(GLenum);
void glClearColor(GLfloat, GLfloat, GLfloat, GLfloat);
void glClear(GLbitfield);
GLuint glCreateShader(GLenum);
void glShaderSource(GLuint, GLsizei, const GLchar *const *, const GLint *);
void glCompileShader(GLuint);
void glGetShaderiv(GLuint, GLenum, GLint *);
void glGetShaderInfoLog(GLuint, GLsizei, GLsizei *, GLchar *);
void glDeleteShader(GLuint);
GLuint glCreateProgram(void);
void glAttachShader(GLuint, GLuint);
void glBindAttribLocation(GLuint, GLuint, const GLchar *);
void glLinkProgram(GLuint);
void glGetProgramiv(GLuint, GLenum, GLint *);
void glGetProgramInfoLog(GLuint, GLsizei, GLsizei *, GLchar *);
void glDeleteProgram(GLuint);
void glUseProgram(GLuint);
void glGenBuffers(GLsizei, GLuint *);
void glBindBuffer(GLenum, GLuint);
void glBufferData(GLenum, GLsizeiptr, const void *, GLenum);
void glDeleteBuffers(GLsizei, const GLuint *);
void glEnableVertexAttribArray(GLuint);
void glVertexAttribPointer(GLuint, GLint, GLenum, GLboolean, GLsizei, const void *);
void glDrawArrays(GLenum, GLint, GLsizei);
void glReadPixels(GLint, GLint, GLsizei, GLsizei, GLenum, GLenum, void *);
void glDisableVertexAttribArray(GLuint);
#endif
"""

EGL_SYMBOLS = (
    "eglGetProcAddress",
    "eglInitialize",
    "eglBindAPI",
    "eglChooseConfig",
    "eglCreatePbufferSurface",
    "eglCreateContext",
    "eglMakeCurrent",
    "eglDestroyContext",
    "eglDestroySurface",
    "eglTerminate",
)
GLES_SYMBOLS = (
    "glGetError",
    "glViewport",
    "glDisable",
    "glClearColor",
    "glClear",
    "glCreateShader",
    "glShaderSource",
    "glCompileShader",
    "glGetShaderiv",
    "glGetShaderInfoLog",
    "glDeleteShader",
    "glCreateProgram",
    "glAttachShader",
    "glBindAttribLocation",
    "glLinkProgram",
    "glGetProgramiv",
    "glGetProgramInfoLog",
    "glDeleteProgram",
    "glUseProgram",
    "glGenBuffers",
    "glBindBuffer",
    "glBufferData",
    "glDeleteBuffers",
    "glEnableVertexAttribArray",
    "glVertexAttribPointer",
    "glDrawArrays",
    "glReadPixels",
    "glDisableVertexAttribArray",
)


class GfxShaderTests(unittest.TestCase):
    def run_tool(self, command: list[str], cwd: Path) -> None:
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

    def write_stub_headers(self, include_dir: Path) -> None:
        egl = include_dir / "EGL/egl.h"
        egl.parent.mkdir(parents=True, exist_ok=True)
        egl.write_text(EGL_HEADER, encoding="utf-8")
        gles = include_dir / "GLES2/gl2.h"
        gles.parent.mkdir(parents=True, exist_ok=True)
        gles.write_text(GLES2_HEADER, encoding="utf-8")

    def build_stub_shared(
        self, work: Path, name: str, symbols: tuple[str, ...], output: Path, soname: str
    ) -> None:
        tools = tool_paths(ROOT)
        work.mkdir(parents=True, exist_ok=True)
        source = work / f"{name}.c"
        source.write_text(
            "\n".join(f"void {symbol}(void) {{}}" for symbol in symbols) + "\n",
            encoding="utf-8",
        )
        obj = work / f"{name}.o"
        output.parent.mkdir(parents=True, exist_ok=True)
        self.run_tool(
            [
                tools["clang"],
                "--target=armv7-linux-gnueabihf",
                "-mcpu=cortex-a9",
                "-mfpu=vfpv3-d16",
                "-mfloat-abi=hard",
                "-fPIC",
                "-ffreestanding",
                "-fno-builtin",
                "-fno-asynchronous-unwind-tables",
                "-fno-unwind-tables",
                "-c",
                str(source),
                "-o",
                str(obj),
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
                str(obj),
                "-o",
                str(output),
            ],
            work,
        )

    def write_stub_libs(self, lib_dir: Path, work: Path) -> None:
        self.build_stub_shared(
            work, "stub_egl", EGL_SYMBOLS, lib_dir / "libEGL.so.1", "libEGL.so.1"
        )
        self.build_stub_shared(
            work,
            "stub_gles",
            GLES_SYMBOLS,
            lib_dir / "libGLESv2.so.2",
            "libGLESv2.so.2",
        )
        (lib_dir / "libEGL.so").symlink_to("libEGL.so.1")
        (lib_dir / "libGLESv2.so").symlink_to("libGLESv2.so.2")

    def test_reference_pattern_samples_interior_checksum_and_evidence_parser(self) -> None:
        pixels = expected_shader_rgba()
        self.assertEqual(len(pixels), SHADER_WIDTH * SHADER_HEIGHT * 4)
        for x, y, rgba in SHADER_SAMPLES:
            self.assertTrue(1 <= x <= SHADER_WIDTH - 2)
            self.assertTrue(1 <= y <= SHADER_HEIGHT - 2)
            offset = (y * SHADER_WIDTH + x) * 4
            self.assertEqual(tuple(pixels[offset : offset + 4]), rgba)
            self.assertEqual(expected_pixel(x, y), rgba)
        # Distinct quadrants and magenta notch make the pattern asymmetric.
        self.assertEqual(expected_pixel(2, 2), (255, 0, 0, 255))
        self.assertEqual(expected_pixel(11, 2), (0, 255, 0, 255))
        self.assertEqual(expected_pixel(2, 11), (0, 0, 255, 255))
        self.assertEqual(expected_pixel(11, 11), (255, 255, 0, 255))
        self.assertEqual(expected_pixel(14, 14), (255, 0, 255, 255))
        self.assertNotEqual(expected_pixel(2, 2), expected_pixel(2, 11))
        self.assertNotEqual(expected_pixel(2, 2), expected_pixel(11, 2))
        checksum = expected_shader_checksum()
        self.assertEqual(checksum, fnv1a(pixels))
        verified = verify_interior_samples(pixels)
        self.assertTrue(verified["ok"])
        self.assertTrue(verified["checksum_matches"])
        self.assertEqual(len(verified["samples"]), 5)
        self.assertTrue(all(sample["interior"] for sample in verified["samples"]))
        mutated = bytearray(pixels)
        mutated[(2 * SHADER_WIDTH + 2) * 4 + 1] = 99
        self.assertFalse(verify_interior_samples(bytes(mutated))["ok"])
        self.assertFalse(verify_interior_samples(pixels[:-1])["ok"])

        line = (
            f"SHADER offscreen=egl_gles2 width=16 height=16 samples=5 "
            f"checksum={checksum:08x} pattern={SHADER_PATTERN}\n"
        )
        evidence = parse_shader_evidence("noise\n" + line + "trailer\n")
        self.assertIsNotNone(evidence)
        self.assertEqual(evidence["width"], 16)
        self.assertEqual(evidence["height"], 16)
        self.assertEqual(evidence["samples"], 5)
        self.assertEqual(evidence["pattern"], SHADER_PATTERN)
        self.assertEqual(evidence["checksum_value"], checksum)
        self.assertTrue(evidence["checksum_matches_reference"])
        self.assertIsNone(
            parse_shader_evidence(line.replace(f"{checksum:08x}", "00000000"))
        )
        self.assertIsNone(parse_shader_evidence(line.replace(SHADER_PATTERN, "other")))
        self.assertIsNone(parse_shader_evidence("SHADER malformed\n"))
        error = parse_shader_error(
            "noise\nSHADER error=interior_sample_mismatch\n"
        )
        self.assertEqual(error["error"], "interior_sample_mismatch")
        self.assertIsNone(parse_shader_error("no error\n"))

    def test_source_is_original_surfaceless_gles2_with_readback_and_cleanup(self) -> None:
        source = SHADER_PROBE_SOURCE.read_text(encoding="utf-8")
        for token in (
            "<EGL/egl.h>",
            "<GLES2/gl2.h>",
            "EGL_PLATFORM_SURFACELESS_MESA",
            "eglCreatePbufferSurface",
            "EGL_CONTEXT_CLIENT_VERSION, 2",
            "glCreateShader",
            "glCompileShader",
            "glGetShaderInfoLog",
            "glLinkProgram",
            "glGetProgramInfoLog",
            "glDrawArrays",
            "glReadPixels",
            "GL_RGBA, GL_UNSIGNED_BYTE",
            "interior_sample_mismatch",
            "SHADER offscreen=egl_gles2 width=16 height=16 samples=5",
            "pattern=asymmetric_quadrants_v1",
            "glDeleteBuffers",
            "glDeleteProgram",
            "glDeleteShader",
            "eglMakeCurrent",
            "eglDestroyContext",
            "eglDestroySurface",
            "eglTerminate",
        ):
            self.assertIn(token, source)
        for forbidden in (
            "XOpenDisplay",
            "wl_display",
            "xcb_",
            "eglGetDisplay",
            "drmOpen",
            "open(",
            "ioctl(",
            "/dev/",
            "dlopen",
        ):
            self.assertNotIn(forbidden, source)
        for filename in ("cpu_probe.c", "scene_probe.c"):
            self.assertNotIn(filename, source)

    def test_compile_diagnostics_when_graphics_headers_are_missing(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder) / "build"
            outcome = compile_shader_probe(work, include_dirs=(), library_dirs=())
            self.assertEqual(outcome.status, "compile_failed")
            self.assertEqual(outcome.reason, "compile_error")
            self.assertIsNone(outcome.artifact_path)
            compile_diag = outcome.diagnostics["compile"]
            self.assertTrue(compile_diag["attempted"])
            self.assertFalse(compile_diag["timed_out"])
            self.assertNotEqual(compile_diag["returncode"], 0)
            self.assertIn("EGL/egl.h", compile_diag["stderr"])
            self.assertIsNone(outcome.diagnostics["link"])
            serialized = json.dumps(outcome.to_dict(), sort_keys=True)
            self.assertNotIn(folder, serialized)
            self.assertNotIn(str(ROOT), serialized)

    def test_compile_succeeds_with_synthetic_headers_and_link_diagnostics_when_libs_missing(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            include_dir = base / "include"
            self.write_stub_headers(include_dir)
            outcome = compile_shader_probe(
                base / "build",
                include_dirs=(include_dir,),
                library_dirs=(),
            )
            self.assertEqual(outcome.status, "link_failed")
            self.assertEqual(outcome.reason, "link_error")
            self.assertIsNone(outcome.artifact_path)
            compile_diag = outcome.diagnostics["compile"]
            self.assertEqual(compile_diag["returncode"], 0)
            self.assertTrue(compile_diag["succeeded"])
            link_diag = outcome.diagnostics["link"]
            self.assertNotEqual(link_diag["returncode"], 0)
            self.assertEqual(
                link_diag["missing_link_inputs"], ["libEGL.so", "libGLESv2.so"]
            )
            self.assertIn("undefined symbol", link_diag["stderr"])
            self.assertIn("eglInitialize", link_diag["stderr"])
            self.assertIn("glUseProgram", link_diag["stderr"])
            serialized = json.dumps(outcome.to_dict(), sort_keys=True)
            self.assertNotIn(folder, serialized)
            self.assertNotIn(str(ROOT), serialized)
            self.assertNotIn(str(include_dir), serialized)
            self.assertIn("<include-dir-0>", serialized)

    def test_fresh_compile_and_link_with_synthetic_arm_stubs_verifies_elf(self) -> None:
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            hashes = []
            for folder in (first, second):
                base = Path(folder)
                include_dir = base / "include"
                lib_dir = base / "lib"
                self.write_stub_headers(include_dir)
                self.write_stub_libs(lib_dir, base / "lib-build")
                outcome = compile_shader_probe(
                    base / "probe-build",
                    include_dirs=(include_dir,),
                    library_dirs=(lib_dir,),
                )
                self.assertEqual(outcome.status, "built", outcome.to_dict())
                self.assertIsNone(outcome.reason)
                self.assertTrue(outcome.artifact_path.is_file())
                self.assertEqual(
                    outcome.artifact_sha256,
                    hashlib.sha256(outcome.artifact_path.read_bytes()).hexdigest(),
                )
                elf = outcome.elf
                self.assertEqual(elf["class_bits"], 32)
                self.assertTrue(elf["little_endian"])
                self.assertEqual(elf["machine"], "EM_ARM")
                self.assertEqual(elf["eabi_version"], 5)
                self.assertEqual(elf["float_abi"], "hard")
                self.assertEqual(elf["vfp_args"], "vfp")
                self.assertEqual(elf["interp"], "/lib/ld-linux-armhf.so.3")
                self.assertIn("libEGL.so.1", elf["needed"])
                self.assertIn("libGLESv2.so.2", elf["needed"])
                self.assertEqual(outcome.diagnostics["compile"]["returncode"], 0)
                self.assertEqual(outcome.diagnostics["link"]["returncode"], 0)
                self.assertEqual(outcome.diagnostics["link"]["missing_link_inputs"], [])
                serialized = json.dumps(outcome.to_dict(), sort_keys=True)
                self.assertNotIn(folder, serialized)
                self.assertNotIn(str(ROOT), serialized)
                hashes.append(outcome.artifact_sha256)
            self.assertEqual(hashes[0], hashes[1])


if __name__ == "__main__":
    unittest.main()
