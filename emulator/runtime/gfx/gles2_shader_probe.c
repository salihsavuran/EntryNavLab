/*
 * Original headless GLES2 offscreen shader draw probe.
 *
 * Uses a surfaceless EGL pbuffer only (no X11/Wayland/host display, device
 * access or proprietary shims).  Draws a deterministic asymmetric 16x16
 * pattern (four colored quadrants plus a magenta interior top-right notch),
 * verifies five interior samples with glReadPixels and reports one checksum
 * line.  All EGL/GL resources are released on success and failure.
 */
#include <EGL/egl.h>
#include <GLES2/gl2.h>
#include "gfx_common.h"

#ifndef EGL_PLATFORM_SURFACELESS_MESA
#define EGL_PLATFORM_SURFACELESS_MESA 0x31DD
#endif

#define SHADER_WIDTH 16
#define SHADER_HEIGHT 16
#define SHADER_SAMPLE_COUNT 5

typedef EGLDisplay (*PFNEGLGETPLATFORMDISPLAYEXTPROC)(
    EGLenum platform, void *native_display, const EGLint *attrib_list);

typedef struct {
    EGLDisplay display;
    EGLSurface surface;
    EGLContext context;
    GLuint vertex_shader;
    GLuint fragment_shader;
    GLuint program;
    GLuint vertex_buffer;
    int current;
} shader_state;

typedef struct {
    unsigned int x;
    unsigned int y;
    unsigned char r;
    unsigned char g;
    unsigned char b;
    unsigned char a;
} shader_sample;

static const shader_sample expected_samples[SHADER_SAMPLE_COUNT] = {
    {2u, 2u, 255u, 0u, 0u, 255u},       /* lower-left red */
    {11u, 2u, 0u, 255u, 0u, 255u},      /* lower-right green */
    {2u, 11u, 0u, 0u, 255u, 255u},      /* upper-left blue */
    {11u, 11u, 255u, 255u, 0u, 255u},   /* upper-right yellow */
    {14u, 14u, 255u, 0u, 255u, 255u},   /* upper-right magenta notch */
};

static const char vertex_shader_source[] =
    "attribute vec2 a_pos;\n"
    "varying vec2 v_uv;\n"
    "void main() {\n"
    "    v_uv = a_pos * 0.5 + 0.5;\n"
    "    gl_Position = vec4(a_pos, 0.0, 1.0);\n"
    "}\n";

static const char fragment_shader_source[] =
    "precision mediump float;\n"
    "varying vec2 v_uv;\n"
    "void main() {\n"
    "    if (v_uv.x > 0.75 && v_uv.y > 0.75) {\n"
    "        gl_FragColor = vec4(1.0, 0.0, 1.0, 1.0);\n"
    "    } else if (v_uv.x < 0.5) {\n"
    "        if (v_uv.y < 0.5) {\n"
    "            gl_FragColor = vec4(1.0, 0.0, 0.0, 1.0);\n"
    "        } else {\n"
    "            gl_FragColor = vec4(0.0, 0.0, 1.0, 1.0);\n"
    "        }\n"
    "    } else {\n"
    "        if (v_uv.y < 0.5) {\n"
    "            gl_FragColor = vec4(0.0, 1.0, 0.0, 1.0);\n"
    "        } else {\n"
    "            gl_FragColor = vec4(1.0, 1.0, 0.0, 1.0);\n"
    "        }\n"
    "    }\n"
    "}\n";

static const GLfloat quad_vertices[] = {
    -1.0f, -1.0f,
     1.0f, -1.0f,
    -1.0f,  1.0f,
    -1.0f,  1.0f,
     1.0f, -1.0f,
     1.0f,  1.0f,
};

static unsigned long text_length(const char *text) {
    unsigned long length = 0;
    while (text[length] != '\0') ++length;
    return length;
}

static void write_fd_all(int fd, const char *data, unsigned long length) {
    unsigned long offset = 0;
    while (offset < length) {
        long result = gfx_syscall3(
            4, fd, (long)(data + offset), (long)(length - offset)
        );
        if (result <= 0) return;
        offset += (unsigned long)result;
    }
}

static char *append_text(char *out, const char *text) {
    while (*text != '\0') *out++ = *text++;
    return out;
}

static char *append_hex32(char *out, unsigned int value) {
    static const char digits[] = "0123456789abcdef";
    for (int shift = 28; shift >= 0; shift -= 4) {
        *out++ = digits[(value >> shift) & 0xFu];
    }
    return out;
}

static unsigned int fnv1a(const unsigned char *data, unsigned int length) {
    unsigned int hash = 2166136261u;
    for (unsigned int i = 0; i < length; ++i) {
        hash ^= data[i];
        hash *= 16777619u;
    }
    return hash;
}

static int byte_distance(unsigned char a, unsigned char b) {
    return a > b ? (int)a - (int)b : (int)b - (int)a;
}

static void write_diagnostic_log(const char *label, const char *log, int length) {
    write_fd_all(2, "SHADER diagnostics=", 19);
    write_fd_all(2, label, (unsigned long)text_length(label));
    write_fd_all(2, " ", 1);
    if (length > 0 && log != (const char *)0) {
        write_fd_all(2, log, (unsigned long)length);
    } else {
        write_fd_all(2, "<empty>", 7);
    }
    write_fd_all(2, "\n", 1);
}

static void cleanup_resources(shader_state *state) {
    if (state->current) {
        if (state->vertex_buffer != 0u) {
            glDeleteBuffers(1, &state->vertex_buffer);
        }
        if (state->program != 0u) {
            glDeleteProgram(state->program);
        }
        if (state->vertex_shader != 0u) {
            glDeleteShader(state->vertex_shader);
        }
        if (state->fragment_shader != 0u) {
            glDeleteShader(state->fragment_shader);
        }
        glDisableVertexAttribArray(0u);
        glUseProgram(0u);
    }
    state->vertex_buffer = 0u;
    state->program = 0u;
    state->vertex_shader = 0u;
    state->fragment_shader = 0u;
    if (state->display != EGL_NO_DISPLAY) {
        if (state->current) {
            eglMakeCurrent(
                state->display, EGL_NO_SURFACE, EGL_NO_SURFACE, EGL_NO_CONTEXT
            );
        }
        if (state->context != EGL_NO_CONTEXT) {
            eglDestroyContext(state->display, state->context);
        }
        if (state->surface != EGL_NO_SURFACE) {
            eglDestroySurface(state->display, state->surface);
        }
        eglTerminate(state->display);
    }
    state->display = EGL_NO_DISPLAY;
    state->surface = EGL_NO_SURFACE;
    state->context = EGL_NO_CONTEXT;
    state->current = 0;
}

static void fail_probe(shader_state *state, const char *message, int code) {
    cleanup_resources(state);
    write_fd_all(2, "SHADER error=", 13);
    write_fd_all(2, message, text_length(message));
    write_fd_all(2, "\n", 1);
    gfx_exit(code);
}

static void fail_shader_stage(
    shader_state *state,
    const char *label,
    const char *message,
    int code
) {
    cleanup_resources(state);
    write_fd_all(2, "SHADER error=", 13);
    write_fd_all(2, message, text_length(message));
    write_fd_all(2, " stage=", 7);
    write_fd_all(2, label, text_length(label));
    write_fd_all(2, "\n", 1);
    gfx_exit(code);
}

static EGLDisplay get_surfaceless_display(void) {
    PFNEGLGETPLATFORMDISPLAYEXTPROC get_platform_display =
        (PFNEGLGETPLATFORMDISPLAYEXTPROC)eglGetProcAddress(
            "eglGetPlatformDisplayEXT"
        );
    if (get_platform_display == (PFNEGLGETPLATFORMDISPLAYEXTPROC)0) {
        return EGL_NO_DISPLAY;
    }
    return get_platform_display(
        EGL_PLATFORM_SURFACELESS_MESA,
        EGL_DEFAULT_DISPLAY,
        (const EGLint *)0
    );
}

static GLuint compile_shader(
    shader_state *state,
    GLenum shader_type,
    const char *source,
    const char *label,
    int fail_code
) {
    GLuint shader = glCreateShader(shader_type);
    if (shader == 0u) {
        fail_probe(state, "gl_create_shader_failed", fail_code);
    }
    const GLchar *sources[1] = {source};
    glShaderSource(shader, 1, sources, (const GLint *)0);
    glCompileShader(shader);
    GLint compiled = 0;
    glGetShaderiv(shader, GL_COMPILE_STATUS, &compiled);
    if (compiled == GL_FALSE) {
        char log[512];
        GLsizei length = 0;
        glGetShaderInfoLog(shader, (GLsizei)sizeof(log), &length, log);
        write_diagnostic_log(label, log, (int)length);
        fail_shader_stage(state, label, "shader_compile_failed", fail_code);
    }
    return shader;
}

static void run_probe(void) {
    shader_state state;
    state.display = EGL_NO_DISPLAY;
    state.surface = EGL_NO_SURFACE;
    state.context = EGL_NO_CONTEXT;
    state.vertex_shader = 0u;
    state.fragment_shader = 0u;
    state.program = 0u;
    state.vertex_buffer = 0u;
    state.current = 0;

    state.display = get_surfaceless_display();
    if (state.display == EGL_NO_DISPLAY) {
        fail_probe(&state, "no_surfaceless_display", 41);
    }
    EGLint major = 0;
    EGLint minor = 0;
    if (!eglInitialize(state.display, &major, &minor)) {
        fail_probe(&state, "egl_initialize_failed", 42);
    }
    if (!eglBindAPI(EGL_OPENGL_ES_API)) {
        fail_probe(&state, "egl_bind_api_failed", 43);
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
    if (!eglChooseConfig(
            state.display, config_attributes, &config, 1, &config_count
        )
        || config_count < 1
        || config == (EGLConfig)0) {
        fail_probe(&state, "egl_choose_config_failed", 44);
    }
    static const EGLint pbuffer_attributes[] = {
        EGL_WIDTH, SHADER_WIDTH,
        EGL_HEIGHT, SHADER_HEIGHT,
        EGL_NONE
    };
    state.surface = eglCreatePbufferSurface(
        state.display, config, pbuffer_attributes
    );
    if (state.surface == EGL_NO_SURFACE) {
        fail_probe(&state, "egl_pbuffer_failed", 45);
    }
    static const EGLint context_attributes[] = {
        EGL_CONTEXT_CLIENT_VERSION, 2,
        EGL_NONE
    };
    state.context = eglCreateContext(
        state.display, config, EGL_NO_CONTEXT, context_attributes
    );
    if (state.context == EGL_NO_CONTEXT) {
        fail_probe(&state, "egl_context_failed", 46);
    }
    if (!eglMakeCurrent(
            state.display, state.surface, state.surface, state.context
        )) {
        fail_probe(&state, "egl_make_current_failed", 47);
    }
    state.current = 1;

    state.vertex_shader = compile_shader(
        &state,
        GL_VERTEX_SHADER,
        vertex_shader_source,
        "vertex",
        48
    );
    state.fragment_shader = compile_shader(
        &state,
        GL_FRAGMENT_SHADER,
        fragment_shader_source,
        "fragment",
        49
    );
    state.program = glCreateProgram();
    if (state.program == 0u) {
        fail_probe(&state, "gl_create_program_failed", 50);
    }
    glAttachShader(state.program, state.vertex_shader);
    glAttachShader(state.program, state.fragment_shader);
    glBindAttribLocation(state.program, 0u, "a_pos");
    glLinkProgram(state.program);
    GLint linked = 0;
    glGetProgramiv(state.program, GL_LINK_STATUS, &linked);
    if (linked == GL_FALSE) {
        char log[512];
        GLsizei length = 0;
        glGetProgramInfoLog(state.program, (GLsizei)sizeof(log), &length, log);
        write_diagnostic_log("program_link", log, (int)length);
        fail_shader_stage(&state, "program_link", "program_link_failed", 51);
    }
    glUseProgram(state.program);

    glGenBuffers(1, &state.vertex_buffer);
    if (state.vertex_buffer == 0u) {
        fail_probe(&state, "gl_gen_buffer_failed", 52);
    }
    glBindBuffer(GL_ARRAY_BUFFER, state.vertex_buffer);
    glBufferData(
        GL_ARRAY_BUFFER,
        (GLsizeiptr)sizeof(quad_vertices),
        quad_vertices,
        GL_STATIC_DRAW
    );
    glEnableVertexAttribArray(0u);
    glVertexAttribPointer(
        0u, 2, GL_FLOAT, GL_FALSE, 0, (const void *)0
    );
    glViewport(0, 0, SHADER_WIDTH, SHADER_HEIGHT);
    glDisable(GL_DEPTH_TEST);
    glClearColor(0.0f, 0.0f, 0.0f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT);
    glDrawArrays(GL_TRIANGLES, 0, 6);

    unsigned char pixels[SHADER_WIDTH * SHADER_HEIGHT * 4];
    glReadPixels(
        0, 0, SHADER_WIDTH, SHADER_HEIGHT,
        GL_RGBA, GL_UNSIGNED_BYTE, pixels
    );
    if (glGetError() != GL_NO_ERROR) {
        fail_probe(&state, "gles_error", 53);
    }
    for (unsigned int i = 0; i < SHADER_SAMPLE_COUNT; ++i) {
        const shader_sample *sample = &expected_samples[i];
        unsigned int offset = (
            sample->y * (unsigned int)SHADER_WIDTH + sample->x
        ) * 4u;
        if (byte_distance(pixels[offset + 0u], sample->r) > 1
            || byte_distance(pixels[offset + 1u], sample->g) > 1
            || byte_distance(pixels[offset + 2u], sample->b) > 1
            || byte_distance(pixels[offset + 3u], sample->a) > 1) {
            fail_probe(&state, "interior_sample_mismatch", 54);
        }
    }
    unsigned int checksum = fnv1a(pixels, (unsigned int)sizeof(pixels));
    char line[192];
    char *out = line;
    out = append_text(
        out,
        "SHADER offscreen=egl_gles2 width=16 height=16 samples=5 checksum="
    );
    out = append_hex32(out, checksum);
    out = append_text(out, " pattern=asymmetric_quadrants_v1\n");
    unsigned long line_length = (unsigned long)(out - line);
    /* Write through the bounded shared helper before final cleanup/exit. */
    if (gfx_write_all((const unsigned char *)line, (unsigned int)line_length) != 0) {
        fail_probe(&state, "evidence_write_failed", 55);
    }
    cleanup_resources(&state);
    gfx_exit(0);
}

void _start(void) {
    run_probe();
}
