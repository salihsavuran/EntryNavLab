/* Original static ARM probe used to exercise bounded output capture. */
#include "gfx_common.h"

static unsigned char gfx_burst[4096u];

void _start(void) {
    for (unsigned int i = 0; i < sizeof(gfx_burst); ++i) {
        gfx_burst[i] = (unsigned char)(i & 0xffu);
    }
    for (;;) {
        if (gfx_write_all(gfx_burst, (unsigned int)sizeof(gfx_burst)) != 0) {
            gfx_exit(13);
        }
    }
}
