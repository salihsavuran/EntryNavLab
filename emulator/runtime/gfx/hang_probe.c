/* Original static ARM probe used to exercise bounded timeout cleanup. */
#include "gfx_common.h"

void _start(void) {
    for (;;) {
        __asm__ volatile("" ::: "memory");
    }
}
