/*
 * Optional headless synthetic graphics smoke probe.
 *
 * It uses the surfaceless EGL platform and an offscreen pbuffer only; it never
 * calls X11/Wayland or connects to a host display server.  Success requires
 * observable pixel readback evidence from a 4x4 RGBA clear.
 */
#include <EGL/egl.h>
#include <GLES2/gl2.h>

#ifndef EGL_PLATFORM_SURFACELESS_MESA
#define EGL_PLATFORM_SURFACELESS_MESA 0x31DD
#endif

typedef EGLDisplay (*PFNEGLGETPLATFORMDISPLAYEXTPROC)(
    EGLenum platform, void *native_display, const EGLint *attrib_list);

static long raw_syscall3(long number, long a, long b, long c) {
    register long r7 __asm__("r7") = number;
    register long r0 __asm__("r0") = a;
    register long r1 __asm__("r1") = b;
    register long r2 __asm__("r2") = c;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static void write_all(const char *text, unsigned long length) {
    raw_syscall3(4, 1, (long)text, (long)length);
}

static void fail(const char *message, int code) {
    const char *prefix = "GRAPHICS error=";
    const char *p = prefix;
    while (*p) ++p;
    write_all(prefix, (unsigned long)(p - prefix));
    p = message;
    while (*p) ++p;
    write_all(message, (unsigned long)(p - message));
    write_all("\n", 1);
    raw_syscall3(1, code, 0, 0);
    __builtin_unreachable();
}

static char *append_text(char *out, const char *text) {
    while (*text) *out++ = *text++;
    return out;
}

static char *append_hex_byte(char *out, unsigned value) {
    static const char digits[] = "0123456789abcdef";
    *out++ = digits[(value >> 4) & 0xF];
    *out++ = digits[value & 0xF];
    return out;
}

static char *append_hex32(char *out, unsigned value) {
    static const char digits[] = "0123456789abcdef";
    for (int shift = 28; shift >= 0; shift -= 4) {
        *out++ = digits[(value >> shift) & 0xF];
    }
    return out;
}

static unsigned fnv1a(const unsigned char *data, unsigned length) {
    unsigned hash = 2166136261u;
    for (unsigned i = 0; i < length; ++i) {
        hash ^= data[i];
        hash *= 16777619u;
    }
    return hash;
}

static int byte_distance(unsigned char a, unsigned char b) {
    return a > b ? (int)a - (int)b : (int)b - (int)a;
}

static void run_probe(void) {
    PFNEGLGETPLATFORMDISPLAYEXTPROC get_platform_display =
        (PFNEGLGETPLATFORMDISPLAYEXTPROC)eglGetProcAddress("eglGetPlatformDisplayEXT");
    if (get_platform_display == (PFNEGLGETPLATFORMDISPLAYEXTPROC)0) {
        fail("missing_egl_platform_display", 11);
    }
    EGLDisplay display = get_platform_display(
        EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, (const EGLint *)0);
    if (display == EGL_NO_DISPLAY) {
        fail("no_surfaceless_display", 12);
    }
    EGLint major = 0, minor = 0;
    if (!eglInitialize(display, &major, &minor)) {
        fail("egl_initialize_failed", 13);
    }
    if (!eglBindAPI(EGL_OPENGL_ES_API)) {
        fail("egl_bind_api_failed", 14);
    }
    static const EGLint config_attributes[] = {
        EGL_SURFACE_TYPE, EGL_PBUFFER_BIT,
        EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT,
        EGL_RED_SIZE, 8,
        EGL_GREEN_SIZE, 8,
        EGL_BLUE_SIZE, 8,
        EGL_ALPHA_SIZE, 8,
        EGL_NONE
    };
    EGLConfig config = (EGLConfig)0;
    EGLint config_count = 0;
    if (!eglChooseConfig(display, config_attributes, &config, 1, &config_count)
        || config_count < 1 || config == (EGLConfig)0) {
        fail("egl_choose_config_failed", 15);
    }
    static const EGLint pbuffer_attributes[] = {
        EGL_WIDTH, 4,
        EGL_HEIGHT, 4,
        EGL_NONE
    };
    EGLSurface surface = eglCreatePbufferSurface(display, config, pbuffer_attributes);
    if (surface == EGL_NO_SURFACE) {
        fail("egl_pbuffer_failed", 16);
    }
    static const EGLint context_attributes[] = {
        EGL_CONTEXT_CLIENT_VERSION, 2,
        EGL_NONE
    };
    EGLContext context = eglCreateContext(
        display, config, EGL_NO_CONTEXT, context_attributes);
    if (context == EGL_NO_CONTEXT) {
        fail("egl_context_failed", 17);
    }
    if (!eglMakeCurrent(display, surface, surface, context)) {
        fail("egl_make_current_failed", 18);
    }
    glViewport(0, 0, 4, 4);
    glClearColor(64.0f / 255.0f, 128.0f / 255.0f, 192.0f / 255.0f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT);
    unsigned char pixels[4 * 4 * 4];
    glReadPixels(0, 0, 4, 4, GL_RGBA, GL_UNSIGNED_BYTE, pixels);
    for (unsigned i = 0; i < sizeof(pixels); i += 4) {
        if (byte_distance(pixels[i], 64) > 1
            || byte_distance(pixels[i + 1], 128) > 1
            || byte_distance(pixels[i + 2], 192) > 1
            || byte_distance(pixels[i + 3], 255) > 1) {
            fail("pixel_mismatch", 19);
        }
    }
    unsigned checksum = fnv1a(pixels, (unsigned)sizeof(pixels));
    char line[192];
    char *out = line;
    out = append_text(out, "GRAPHICS offscreen=egl_gles2 width=4 height=4 pixel=");
    out = append_hex_byte(out, pixels[0]);
    out = append_hex_byte(out, pixels[1]);
    out = append_hex_byte(out, pixels[2]);
    out = append_hex_byte(out, pixels[3]);
    out = append_text(out, " checksum=");
    out = append_hex32(out, checksum);
    *out++ = '\n';
    write_all(line, (unsigned long)(out - line));
    eglMakeCurrent(display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT);
    eglDestroyContext(display, context);
    eglDestroySurface(display, surface);
    eglTerminate(display);
    raw_syscall3(1, 0, 0, 0);
    __builtin_unreachable();
}

void _start(void) {
    run_probe();
}
