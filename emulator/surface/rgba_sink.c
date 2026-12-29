/* Local interoperability test. The external ABI header comes from upstream. */
#include "cp_surface_sink.h"
#include <stddef.h>
#include <unistd.h>

static int begin(cp_surface_sink *sink, const cp_surface_cfg *cfg) {
    (void)sink;
    return cfg && cfg->width == 800 && cfg->height == 480 ? 0 : -1;
}

static int submit(cp_surface_sink *sink, const uint8_t *rgba,
                  int width, int height, int stride) {
    (void)sink;
    if (!rgba || width != 800 || height != 480 || stride < 3200)
        return -1;
    for (int y = 0; y < height; ++y)
        if (write(3, rgba + (size_t)y * stride, 3200) != 3200)
            return -1;
    return 0;
}

static void finish(cp_surface_sink *sink) { (void)sink; }

const cp_surface_sink_vtbl *cp_surface_sink_plugin(void) {
    static const cp_surface_sink_vtbl api = {"lab-rgba", begin, submit, finish};
    return &api;
}
