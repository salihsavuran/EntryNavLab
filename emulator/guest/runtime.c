// Freestanding entry, with a real versioned, dynamically resolved glibc call.
#ifndef ENTRYNAV_NO_START
extern const char *gnu_get_libc_version(void);
extern long write(int, const void *, unsigned long);
extern void _exit(int) __attribute__((noreturn));
void _start(void) {
    const char *v = gnu_get_libc_version();
    unsigned n = 0;
    while (v[n]) ++n;
    write(1, "GLIBC ", 6);
    write(1, v, n);
    write(1, "\n", 1);
    _exit(0);
}
#endif

// Optional bounded synthetic vehicle input line:
// "<t_ms>,<ignition:0|1>,<speed_kmh>,<rpm>\n"
// Maximum 64 bytes; rejects malformed, overflowing or out-of-range input.
#define ENTRYNAV_INPUT_MAX 64
#define ENTRYNAV_MAX_T_MS 86400000u
#define ENTRYNAV_MAX_SPEED 300u
#define ENTRYNAV_MAX_RPM 12000u

struct entrynav_vehicle_input {
    unsigned int t_ms;
    unsigned int ignition;
    unsigned int speed_kmh;
    unsigned int rpm;
};

static int entrynav_parse_uint(const char **cursor, const char *end, unsigned int max_value, unsigned int *out) {
    const char *p = *cursor;
    unsigned long value = 0;
    unsigned int digits = 0;
    if (p >= end) return -2;
    while (p < end && *p >= '0' && *p <= '9') {
        value = value * 10u + (unsigned long)(*p - '0');
        if (value > max_value) return -3;
        ++digits;
        ++p;
        if (digits > 10u) return -3;
    }
    if (digits == 0) return -2;
    *out = (unsigned int)value;
    *cursor = p;
    return 0;
}

int parse_vehicle_input(const char *data, unsigned int length, struct entrynav_vehicle_input *out) {
    if (data == (const char *)0 || out == (struct entrynav_vehicle_input *)0) return -1;
    if (length < 7u || length > ENTRYNAV_INPUT_MAX) return -1;
    const char *end = data + length;
    if (end[-1] != '\n') return -1;
    const char *p = data;
    const char *payload_end = end - 1;
    unsigned int t_ms, ignition, speed_kmh, rpm;
    int rc;
    rc = entrynav_parse_uint(&p, payload_end, ENTRYNAV_MAX_T_MS, &t_ms);
    if (rc != 0) return rc;
    if (p >= payload_end || *p != ',') return -2;
    ++p;
    rc = entrynav_parse_uint(&p, payload_end, 1u, &ignition);
    if (rc != 0) return rc;
    if (p >= payload_end || *p != ',') return -2;
    ++p;
    rc = entrynav_parse_uint(&p, payload_end, ENTRYNAV_MAX_SPEED, &speed_kmh);
    if (rc != 0) return rc;
    if (p >= payload_end || *p != ',') return -2;
    ++p;
    rc = entrynav_parse_uint(&p, payload_end, ENTRYNAV_MAX_RPM, &rpm);
    if (rc != 0) return rc;
    if (p != payload_end) return -2;
    out->t_ms = t_ms;
    out->ignition = ignition;
    out->speed_kmh = speed_kmh;
    out->rpm = rpm;
    return 0;
}
