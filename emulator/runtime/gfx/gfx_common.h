/* Shared freestanding helpers for original lab graphics probes. */
#ifndef ENTRYNAV_GFX_COMMON_H
#define ENTRYNAV_GFX_COMMON_H

#define GFX_HEADER_SIZE 36u
#define GFX_WRITE_MAX_ATTEMPTS 1024u
#define GFX_SCREEN_WIDTH 800u
#define GFX_SCREEN_HEIGHT 480u
#define GFX_PIXEL_FORMAT_RGBA8888 1u
#define GFX_PROTOCOL_VERSION 1u

static long gfx_syscall3(long number, long arg0, long arg1, long arg2) {
    register long r7 __asm__("r7") = number;
    register long r0 __asm__("r0") = arg0;
    register long r1 __asm__("r1") = arg1;
    register long r2 __asm__("r2") = arg2;
    __asm__ volatile("svc #0" : "+r"(r0) : "r"(r1), "r"(r2), "r"(r7) : "memory");
    return r0;
}

static void gfx_exit(int code) {
    gfx_syscall3(1, code, 0, 0);
    __builtin_unreachable();
}

/* Bounded retry loop for partial writes and EINTR/EAGAIN interruptions. */
static int gfx_write_all(const unsigned char *buffer, unsigned int length) {
    unsigned int offset = 0;
    unsigned int retries = 0;
    while (offset < length) {
        if (retries >= GFX_WRITE_MAX_ATTEMPTS) return -1;
        long result = gfx_syscall3(
            4, 1, (long)(buffer + offset), (long)(length - offset)
        );
        if (result > 0) {
            unsigned long written = (unsigned long)result;
            if (written > (unsigned long)(length - offset)) return -1;
            offset += (unsigned int)written;
            continue;
        }
        if (result == -4 || result == -11) { /* EINTR or EAGAIN */
            ++retries;
            continue;
        }
        return -1;
    }
    return 0;
}

static void gfx_put_u16le(unsigned char *out, unsigned int value) {
    out[0] = (unsigned char)(value & 0xffu);
    out[1] = (unsigned char)((value >> 8) & 0xffu);
}

static void gfx_put_u32le(unsigned char *out, unsigned int value) {
    out[0] = (unsigned char)(value & 0xffu);
    out[1] = (unsigned char)((value >> 8) & 0xffu);
    out[2] = (unsigned char)((value >> 16) & 0xffu);
    out[3] = (unsigned char)((value >> 24) & 0xffu);
}

static void gfx_put_header(
    unsigned char *out,
    unsigned int frame_index,
    unsigned int width,
    unsigned int height,
    unsigned int stride,
    int origin_x,
    int origin_y,
    unsigned int payload_length
) {
    out[0] = 'E'; out[1] = 'N'; out[2] = 'G'; out[3] = 'F';
    out[4] = GFX_PROTOCOL_VERSION;
    out[5] = GFX_PIXEL_FORMAT_RGBA8888;
    gfx_put_u16le(out + 6, GFX_HEADER_SIZE);
    gfx_put_u32le(out + 8, frame_index);
    gfx_put_u32le(out + 12, width);
    gfx_put_u32le(out + 16, height);
    gfx_put_u32le(out + 20, stride);
    gfx_put_u32le(out + 24, (unsigned int)origin_x);
    gfx_put_u32le(out + 28, (unsigned int)origin_y);
    gfx_put_u32le(out + 32, payload_length);
}

static int gfx_write_frame_header(
    unsigned char *buffer,
    unsigned int frame_index,
    unsigned int width,
    unsigned int height,
    unsigned int stride,
    int origin_x,
    int origin_y,
    unsigned int payload_length
) {
    gfx_put_header(
        buffer, frame_index, width, height, stride,
        origin_x, origin_y, payload_length
    );
    return gfx_write_all(buffer, GFX_HEADER_SIZE);
}

#endif
