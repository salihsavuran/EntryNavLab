/*
 * Original headless ARMv7 GLES2 800x480 display probe.
 *
 * Surfaceless EGL pbuffer only; no X11/Wayland, device access or proprietary
 * shims.  Draws three deterministic frames with an asymmetric four-quadrant
 * pattern and a 48x48 moving white marker at fixed rational times 0/1, 1/2, 1/1
 * seconds.  glReadPixels returns bottom-up GL rows; rows are flipped exactly
 * once to host top-left order before emitting DSPL metadata + ENGF binary
 * frames on stdout.  Diagnostics go to stderr; all resources are cleaned up on
 * success and every error path.
 */
#include <EGL/egl.h>
#include <GLES2/gl2.h>
#include "../gfx/gfx_common.h"

#ifndef EGL_PLATFORM_SURFACELESS_MESA
#define EGL_PLATFORM_SURFACELESS_MESA 0x31DD
#endif

#define DISPLAY_WIDTH 800
#define DISPLAY_HEIGHT 480
#define DISPLAY_STRIDE (DISPLAY_WIDTH * 4)
#define DISPLAY_PAYLOAD (DISPLAY_STRIDE * DISPLAY_HEIGHT)
#define DISPLAY_PTS_NUM_0 0u
#define DISPLAY_PTS_NUM_1 1u
#define DISPLAY_PTS_NUM_2 1u
#define DISPLAY_PTS_DEN_1 2u
#define DISPLAY_PTS_DEN_2 1u
#define DISPLAY_FRAME_COUNT 3u
#define DISPLAY_MARKER_Y 240.0f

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
} display_state;

static unsigned char raw_pixels[DISPLAY_PAYLOAD];
static unsigned char host_pixels[DISPLAY_PAYLOAD];
static unsigned char meta_bytes[32];
static unsigned char frame_header[GFX_HEADER_SIZE];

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
    "uniform vec2 u_marker;\n"
    "void main() {\n"
    "    vec2 p = v_uv * vec2(800.0, 480.0);\n"
    "    if (abs(p.x - u_marker.x) <= 24.0 && abs(p.y - u_marker.y) <= 24.0) {\n"
    "        gl_FragColor = vec4(1.0, 1.0, 1.0, 1.0);\n"
    "    } else if (v_uv.x < 0.5) {\n"
    "        if (v_uv.y < 0.5) {\n"
    "            gl_FragColor = vec4(0.0, 0.0, 1.0, 1.0);\n"
    "        } else {\n"
    "            gl_FragColor = vec4(1.0, 0.0, 0.0, 1.0);\n"
    "        }\n"
    "    } else {\n"
    "        if (v_uv.y < 0.5) {\n"
    "            gl_FragColor = vec4(1.0, 1.0, 0.0, 1.0);\n"
    "        } else {\n"
    "            gl_FragColor = vec4(0.0, 1.0, 0.0, 1.0);\n"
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
    unsigned long retries = 0;
    while (offset < length) {
        if (retries >= 1024u) return;
        long result = gfx_syscall3(
            4, fd, (long)(data + offset), (long)(length - offset)
        );
        if (result > 0) {
            if ((unsigned long)result > length - offset) return;
            offset += (unsigned long)result;
            continue;
        }
        if (result == -4 || result == -11) {
            ++retries;
            continue;
        }
        return;
    }
}

static void write_diagnostic_log(const char *label, const char *log, int length) {
    write_fd_all(2, "DISPLAY diagnostics=", 21);
    write_fd_all(2, label, text_length(label));
    write_fd_all(2, " ", 1);
    if (length > 0 && log != (const char *)0) {
        write_fd_all(2, log, (unsigned long)length);
    } else {
        write_fd_all(2, "<empty>", 7);
    }
    write_fd_all(2, "\n", 1);
}

static void put_u64le(unsigned char *out, unsigned long long value) {
    gfx_put_u32le(out, (unsigned int)(value & 0xffffffffu));
    gfx_put_u32le(out + 4, (unsigned int)((value >> 32) & 0xffffffffu));
}

static void cleanup_resources(display_state *state) {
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

static void fail_probe(display_state *state, const char *message, int code) {
    cleanup_resources(state);
    write_fd_all(2, "DISPLAY error=", 14);
    write_fd_all(2, message, text_length(message));
    write_fd_all(2, "\n", 1);
    gfx_exit(code);
}

static void fail_shader_stage(
    display_state *state,
    const char *label,
    const char *message,
    int code
) {
    cleanup_resources(state);
    write_fd_all(2, "DISPLAY error=", 14);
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
    display_state *state,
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

static int byte_distance(unsigned char a, unsigned char b) {
    return a > b ? (int)a - (int)b : (int)b - (int)a;
}

static int pixel_matches(
    unsigned int x,
    unsigned int y,
    unsigned char r,
    unsigned char g,
    unsigned char b,
    unsigned char a
) {
    unsigned int offset = y * DISPLAY_STRIDE + x * 4u;
    return byte_distance(host_pixels[offset + 0u], r) <= 1
        && byte_distance(host_pixels[offset + 1u], g) <= 1
        && byte_distance(host_pixels[offset + 2u], b) <= 1
        && byte_distance(host_pixels[offset + 3u], a) <= 1;
}

static void normalize_orientation_once(void) {
    for (unsigned int host_y = 0; host_y < DISPLAY_HEIGHT; ++host_y) {
        unsigned int gl_y = DISPLAY_HEIGHT - 1u - host_y;
        unsigned int source = gl_y * DISPLAY_STRIDE;
        unsigned int target = host_y * DISPLAY_STRIDE;
        for (unsigned int offset = 0; offset < DISPLAY_STRIDE; ++offset) {
            host_pixels[target + offset] = raw_pixels[source + offset];
        }
    }
}

static void emit_record(
    display_state *state,
    unsigned int sequence,
    unsigned int pts_num,
    unsigned int pts_den,
    unsigned int marker_x,
    int fail_code
) {
    normalize_orientation_once();
    /* validate_normalized_frame needs cleanup state; perform checks with state. */
    if (!pixel_matches(0u, 0u, 255u, 0u, 0u, 255u)) {
        fail_probe(state, "corner_top_left_mismatch", fail_code);
    }
    if (!pixel_matches(DISPLAY_WIDTH - 1u, 0u, 0u, 255u, 0u, 255u)) {
        fail_probe(state, "corner_top_right_mismatch", fail_code + 1);
    }
    if (!pixel_matches(0u, DISPLAY_HEIGHT - 1u, 0u, 0u, 255u, 255u)) {
        fail_probe(state, "corner_bottom_left_mismatch", fail_code + 2);
    }
    if (!pixel_matches(
            DISPLAY_WIDTH - 1u, DISPLAY_HEIGHT - 1u, 255u, 255u, 0u, 255u
        )) {
        fail_probe(state, "corner_bottom_right_mismatch", fail_code + 3);
    }
    if (!pixel_matches(marker_x, 240u, 255u, 255u, 255u, 255u)) {
        fail_probe(state, "marker_sample_mismatch", fail_code + 4);
    }

    meta_bytes[0] = 'D'; meta_bytes[1] = 'S'; meta_bytes[2] = 'P'; meta_bytes[3] = 'L';
    meta_bytes[4] = 1u;
    meta_bytes[5] = 1u; /* host top-left origin */
    gfx_put_u16le(meta_bytes + 6, 32u);
    gfx_put_u32le(meta_bytes + 8, sequence);
    gfx_put_u32le(meta_bytes + 12, (unsigned int)DISPLAY_STRIDE);
    put_u64le(meta_bytes + 16, (unsigned long long)pts_num);
    gfx_put_u32le(meta_bytes + 24, pts_den);
    gfx_put_u32le(meta_bytes + 28, 0u);

    gfx_put_header(
        frame_header,
        sequence,
        (unsigned int)DISPLAY_WIDTH,
        (unsigned int)DISPLAY_HEIGHT,
        (unsigned int)DISPLAY_STRIDE,
        0,
        0,
        (unsigned int)DISPLAY_PAYLOAD
    );
    if (gfx_write_all(meta_bytes, 32u) != 0) {
        fail_probe(state, "metadata_write_failed", fail_code + 5);
    }
    if (gfx_write_all(frame_header, GFX_HEADER_SIZE) != 0) {
        fail_probe(state, "frame_header_write_failed", fail_code + 6);
    }
    if (gfx_write_all(host_pixels, (unsigned int)DISPLAY_PAYLOAD) != 0) {
        fail_probe(state, "payload_write_failed", fail_code + 7);
    }
}

static void run_probe(void) {
    display_state state;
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
        fail_probe(&state, "no_surfaceless_display", 61);
    }
    EGLint major = 0;
    EGLint minor = 0;
    if (!eglInitialize(state.display, &major, &minor)) {
        fail_probe(&state, "egl_initialize_failed", 62);
    }
    if (!eglBindAPI(EGL_OPENGL_ES_API)) {
        fail_probe(&state, "egl_bind_api_failed", 63);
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
        fail_probe(&state, "egl_choose_config_failed", 64);
    }
    static const EGLint pbuffer_attributes[] = {
        EGL_WIDTH, DISPLAY_WIDTH,
        EGL_HEIGHT, DISPLAY_HEIGHT,
        EGL_NONE
    };
    state.surface = eglCreatePbufferSurface(
        state.display, config, pbuffer_attributes
    );
    if (state.surface == EGL_NO_SURFACE) {
        fail_probe(&state, "egl_pbuffer_failed", 65);
    }
    static const EGLint context_attributes[] = {
        EGL_CONTEXT_CLIENT_VERSION, 2,
        EGL_NONE
    };
    state.context = eglCreateContext(
        state.display, config, EGL_NO_CONTEXT, context_attributes
    );
    if (state.context == EGL_NO_CONTEXT) {
        fail_probe(&state, "egl_context_failed", 66);
    }
    if (!eglMakeCurrent(
            state.display, state.surface, state.surface, state.context
        )) {
        fail_probe(&state, "egl_make_current_failed", 67);
    }
    state.current = 1;

    state.vertex_shader = compile_shader(
        &state,
        GL_VERTEX_SHADER,
        vertex_shader_source,
        "vertex",
        68
    );
    state.fragment_shader = compile_shader(
        &state,
        GL_FRAGMENT_SHADER,
        fragment_shader_source,
        "fragment",
        69
    );
    state.program = glCreateProgram();
    if (state.program == 0u) {
        fail_probe(&state, "gl_create_program_failed", 70);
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
        fail_shader_stage(&state, "program_link", "program_link_failed", 76);
    }
    glUseProgram(state.program);
    GLint marker_location = glGetUniformLocation(state.program, "u_marker");
    if (marker_location < 0) {
        fail_probe(&state, "marker_uniform_missing", 77);
    }

    glGenBuffers(1, &state.vertex_buffer);
    if (state.vertex_buffer == 0u) {
        fail_probe(&state, "gl_gen_buffer_failed", 78);
    }
    glBindBuffer(GL_ARRAY_BUFFER, state.vertex_buffer);
    glBufferData(
        GL_ARRAY_BUFFER,
        (GLsizeiptr)sizeof(quad_vertices),
        quad_vertices,
        GL_STATIC_DRAW
    );
    glEnableVertexAttribArray(0u);
    glVertexAttribPointer(0u, 2, GL_FLOAT, GL_FALSE, 0, (const void *)0);
    glViewport(0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT);
    glDisable(GL_DEPTH_TEST);

    static const unsigned int sequences[DISPLAY_FRAME_COUNT] = {0u, 1u, 2u};
    static const unsigned int pts_num[DISPLAY_FRAME_COUNT] = {
        DISPLAY_PTS_NUM_0, DISPLAY_PTS_NUM_1, DISPLAY_PTS_NUM_2
    };
    static const unsigned int pts_den[DISPLAY_FRAME_COUNT] = {
        DISPLAY_PTS_DEN_1, DISPLAY_PTS_DEN_1, DISPLAY_PTS_DEN_2
    };
    static const float marker_x[DISPLAY_FRAME_COUNT] = {100.0f, 400.0f, 700.0f};

    for (unsigned int frame = 0; frame < DISPLAY_FRAME_COUNT; ++frame) {
        glClearColor(0.0f, 0.0f, 0.0f, 1.0f);
        glClear(GL_COLOR_BUFFER_BIT);
        glUniform2f(marker_location, marker_x[frame], DISPLAY_MARKER_Y);
        glDrawArrays(GL_TRIANGLES, 0, 6);
        glReadPixels(
            0, 0, DISPLAY_WIDTH, DISPLAY_HEIGHT,
            GL_RGBA, GL_UNSIGNED_BYTE, raw_pixels
        );
        GLenum error = glGetError();
        if (error != GL_NO_ERROR) {
            fail_probe(&state, "gles_error", 79);
        }
        emit_record(
            &state,
            sequences[frame],
            pts_num[frame],
            pts_den[frame],
            (unsigned int)marker_x[frame],
            80
        );
    }
    cleanup_resources(&state);
    gfx_exit(0);
}

void _start(void) {
    run_probe();
}
