/* Original freestanding ARMv7-A diagnostic scene probe.
 *
 * Renders three frames at synthetic timestamps 0, 100 and 200 ms into a small
 * 16x12 RGBA8888 framebuffer and writes a framed stream to stdout.
 * Scene: constant background, two clamped static rectangles (one clipped at
 * the left/top edge, one at the right/bottom edge), zero-area/fully-offscreen
 * ignored shapes and a 2x2 marker moving with the synthetic timestamp.
 */
#include "gfx_common.h"

#define SCENE_WIDTH 16u
#define SCENE_HEIGHT 12u
#define SCENE_STRIDE (SCENE_WIDTH * 4u)
#define SCENE_PAYLOAD (SCENE_STRIDE * SCENE_HEIGHT)

#define SCENE_BACKGROUND_R 24u
#define SCENE_BACKGROUND_G 32u
#define SCENE_BACKGROUND_B 48u

typedef struct {
    int x;
    int y;
    int width;
    int height;
    unsigned char r;
    unsigned char g;
    unsigned char b;
    unsigned char a;
} scene_rect;

static unsigned char scene_framebuffer[SCENE_PAYLOAD];
static unsigned char scene_header[GFX_HEADER_SIZE];

static void scene_fill_background(void) {
    for (unsigned int offset = 0; offset < SCENE_PAYLOAD; offset += 4u) {
        scene_framebuffer[offset + 0u] = SCENE_BACKGROUND_R;
        scene_framebuffer[offset + 1u] = SCENE_BACKGROUND_G;
        scene_framebuffer[offset + 2u] = SCENE_BACKGROUND_B;
        scene_framebuffer[offset + 3u] = 255u;
    }
}

static void scene_set_pixel(unsigned int x, unsigned int y, const scene_rect *rect) {
    unsigned int offset = y * SCENE_STRIDE + x * 4u;
    scene_framebuffer[offset + 0u] = rect->r;
    scene_framebuffer[offset + 1u] = rect->g;
    scene_framebuffer[offset + 2u] = rect->b;
    scene_framebuffer[offset + 3u] = rect->a;
}

/* Fill a rectangle intersected with the framebuffer; zero-area and fully
 * offscreen rectangles touch no pixels. */
static void scene_draw_rect(const scene_rect *rect) {
    if (rect->width <= 0 || rect->height <= 0) return;
    int end_x = rect->x + rect->width;
    int end_y = rect->y + rect->height;
    if (end_x <= 0 || end_y <= 0) return;
    if (rect->x >= (int)SCENE_WIDTH || rect->y >= (int)SCENE_HEIGHT) return;
    int start_x = rect->x < 0 ? 0 : rect->x;
    int start_y = rect->y < 0 ? 0 : rect->y;
    int limit_x = end_x > (int)SCENE_WIDTH ? (int)SCENE_WIDTH : end_x;
    int limit_y = end_y > (int)SCENE_HEIGHT ? (int)SCENE_HEIGHT : end_y;
    for (int y = start_y; y < limit_y; ++y) {
        for (int x = start_x; x < limit_x; ++x) {
            scene_set_pixel((unsigned int)x, (unsigned int)y, rect);
        }
    }
}

static void scene_render(unsigned int frame_index, unsigned int timestamp_ms) {
    scene_fill_background();
    /* Clipped at left/top. */
    const scene_rect upper_left = {-3, -2, 7, 5, 180u, 80u, 40u, 255u};
    scene_draw_rect(&upper_left);
    /* Clipped at right/bottom. */
    const scene_rect lower_right = {12, 9, 8, 6, 40u, 140u, 200u, 255u};
    scene_draw_rect(&lower_right);
    /* Zero-area and fully offscreen shapes must leave the background intact. */
    const scene_rect zero_width = {5, 5, 0, 4, 99u, 99u, 99u, 255u};
    const scene_rect zero_height = {6, 6, 3, 0, 99u, 99u, 99u, 255u};
    const scene_rect offscreen = {20, 20, 4, 4, 77u, 66u, 55u, 255u};
    scene_draw_rect(&zero_width);
    scene_draw_rect(&zero_height);
    scene_draw_rect(&offscreen);
    /* Fixed synthetic timestamps move the marker 4 px right per 100 ms. */
    unsigned int step = timestamp_ms / 100u;
    const scene_rect marker = {
        2 + (int)(step * 4u), 4, 2, 2, 230u, 60u, 40u, 255u
    };
    scene_draw_rect(&marker);
    (void)frame_index;
}

void _start(void) {
    const unsigned int timestamps[3] = {0u, 100u, 200u};
    for (unsigned int frame_index = 0; frame_index < 3u; ++frame_index) {
        scene_render(frame_index, timestamps[frame_index]);
        if (gfx_write_frame_header(
                scene_header,
                frame_index,
                SCENE_WIDTH,
                SCENE_HEIGHT,
                SCENE_STRIDE,
                0,
                0,
                SCENE_PAYLOAD
            ) != 0) {
            gfx_exit(21);
        }
        if (gfx_write_all(scene_framebuffer, SCENE_PAYLOAD) != 0) {
            gfx_exit(22);
        }
    }
    gfx_exit(0);
}
