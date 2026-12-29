/* Original freestanding ARMv7-A hard-float CPU RGBA8888 pattern probe. */
#include "gfx_common.h"

#ifndef GFX_WIDTH
#define GFX_WIDTH 2
#endif
#ifndef GFX_HEIGHT
#define GFX_HEIGHT 3
#endif

#if GFX_WIDTH < 1 || GFX_WIDTH > GFX_SCREEN_WIDTH
#error "GFX_WIDTH out of lab limits"
#endif
#if GFX_HEIGHT < 1 || GFX_HEIGHT > GFX_SCREEN_HEIGHT
#error "GFX_HEIGHT out of lab limits"
#endif

static unsigned char gfx_row[GFX_WIDTH * 4u];
static unsigned char gfx_header[GFX_HEADER_SIZE];

static void fill_row(unsigned int y) {
    for (unsigned int x = 0; x < GFX_WIDTH; ++x) {
        unsigned int r = (x * 7u + y * 3u + 17u) & 0xffu;
        unsigned int g = (x * 11u + y * 5u + 53u) & 0xffu;
        unsigned int b = (x * 13u + y * 7u + 97u) & 0xffu;
        unsigned int a = (x * 19u + y * 23u + 193u) & 0xffu;
        unsigned int offset = x * 4u;
        gfx_row[offset + 0u] = (unsigned char)r;
        gfx_row[offset + 1u] = (unsigned char)g;
        gfx_row[offset + 2u] = (unsigned char)b;
        gfx_row[offset + 3u] = (unsigned char)a;
    }
}

void _start(void) {
    unsigned int stride = (unsigned int)GFX_WIDTH * 4u;
    unsigned int payload = stride * (unsigned int)GFX_HEIGHT;
    if (gfx_write_frame_header(
            gfx_header, 0u, (unsigned int)GFX_WIDTH, (unsigned int)GFX_HEIGHT,
            stride, 0, 0, payload
        ) != 0) {
        gfx_exit(11);
    }
    for (unsigned int y = 0; y < GFX_HEIGHT; ++y) {
        fill_row(y);
        if (gfx_write_all(gfx_row, (unsigned int)sizeof(gfx_row)) != 0) {
            gfx_exit(12);
        }
    }
    gfx_exit(0);
}
