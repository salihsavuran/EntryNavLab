/*
 * Host/guest command-line wrapper around the bounded parser in runtime.c.
 * It accepts one VEH 1 line on stdin and prints FRAME/RESET/ERROR to stdout.
 * Default build provides _start for the synthetic guest; define
 * ENTRYNAV_VEHICLE_TOOL_HOST to provide main() for a native host test build.
 */
#define ENTRYNAV_NO_START
#include "runtime.c"

extern long read(int, void *, unsigned long);
extern long write(int, const void *, unsigned long);
extern void _exit(int) __attribute__((noreturn));

#define VEHICLE_LINE_MAX ENTRYNAV_INPUT_MAX
#define VEHICLE_PARSE_FRAME 0
#define VEHICLE_PARSE_RESET 1
#define VEHICLE_ERR_SYNTAX (-1)
#define VEHICLE_ERR_VERSION (-2)
#define VEHICLE_ERR_BOUNDS (-3)
#define VEHICLE_ERR_TRANSITION (-4)

static void vehicle_write_all(const char *data, unsigned long length) {
    unsigned long offset = 0;
    while (offset < length) {
        long written = write(1, data + offset, length - offset);
        if (written <= 0) return;
        offset += (unsigned long)written;
    }
}

static unsigned long vehicle_text_length(const char *text) {
    unsigned long n = 0;
    while (text[n]) ++n;
    return n;
}

static void vehicle_write_text(const char *text) {
    vehicle_write_all(text, vehicle_text_length(text));
}

static char *vehicle_append_text(char *out, const char *text) {
    while (*text) *out++ = *text++;
    return out;
}

static char *vehicle_append_uint(char *out, unsigned int value) {
    static const unsigned int powers[10] = {
        1000000000u, 100000000u, 10000000u, 1000000u, 100000u,
        10000u, 1000u, 100u, 10u, 1u
    };
    int started = 0;
    for (unsigned int i = 0; i < 10u; ++i) {
        unsigned int digit = 0;
        while (value >= powers[i]) {
            value -= powers[i];
            ++digit;
        }
        if (digit != 0u || started || powers[i] == 1u) {
            *out++ = (char)('0' + digit);
            started = 1;
        }
    }
    return out;
}

/*
 * Return 0 for a valid frame (out filled), 1 for RESET, or one of the
 * negative VEHICLE_ERR_* codes. This parser is stateless; timestamp ordering
 * and shell state updates belong to the caller/init handler.
 */
static int vehicle_parse_command(
    const char *data,
    unsigned int length,
    struct entrynav_vehicle_input *out
) {
    if (data == (const char *)0 || out == (struct entrynav_vehicle_input *)0) {
        return VEHICLE_ERR_SYNTAX;
    }
    if (length < 5u || length > VEHICLE_LINE_MAX) return VEHICLE_ERR_SYNTAX;
    for (unsigned int i = 0; i < length; ++i) {
        if (data[i] == '\0' || data[i] == '\r') return VEHICLE_ERR_SYNTAX;
    }
    if (data[0] != 'V' || data[1] != 'E' || data[2] != 'H' || data[3] != ' ') {
        return VEHICLE_ERR_SYNTAX;
    }
    unsigned int pos = 4u;
    while (pos < length && data[pos] != ' ' && data[pos] != '\n') ++pos;
    if (pos >= length || data[pos] != ' ') return VEHICLE_ERR_SYNTAX;
    if (pos - 4u != 1u || data[4] != '1') return VEHICLE_ERR_VERSION;
    unsigned int payload_offset = pos + 1u;
    if (payload_offset >= length) return VEHICLE_ERR_SYNTAX;
    static const char reset_payload[] = "RESET\n";
    if (length - payload_offset == 6u) {
        int matches = 1;
        for (unsigned int i = 0; i < 6u; ++i) {
            if (data[payload_offset + i] != reset_payload[i]) matches = 0;
        }
        if (matches) return VEHICLE_PARSE_RESET;
    }
    int rc = parse_vehicle_input(
        data + payload_offset, length - payload_offset, out
    );
    if (rc == -3) return VEHICLE_ERR_BOUNDS;
    if (rc != 0) return VEHICLE_ERR_SYNTAX;
    if (out->ignition == 0u && (out->speed_kmh != 0u || out->rpm != 0u)) {
        return VEHICLE_ERR_TRANSITION;
    }
    return VEHICLE_PARSE_FRAME;
}

int entrynav_vehicle_tool(void) {
    char buffer[VEHICLE_LINE_MAX + 2u];
    unsigned int length = 0;
    int too_long = 0;
    while (1) {
        if (length == sizeof(buffer)) {
            too_long = 1;
            break;
        }
        long count = read(0, buffer + length, (unsigned long)(sizeof(buffer) - length));
        if (count < 0) {
            vehicle_write_text("ERROR syntax\n");
            return 2;
        }
        if (count == 0) break;
        length += (unsigned int)count;
        if (length > VEHICLE_LINE_MAX) {
            too_long = 1;
            break;
        }
        if (buffer[length - 1u] == '\n') break;
    }
    if (too_long) {
        vehicle_write_text("ERROR syntax\n");
        return 1;
    }
    struct entrynav_vehicle_input input;
    int status = vehicle_parse_command(buffer, length, &input);
    if (status == VEHICLE_PARSE_FRAME) {
        char line[96];
        char *out = line;
        out = vehicle_append_text(out, "FRAME ");
        out = vehicle_append_uint(out, input.t_ms);
        *out++ = ' ';
        out = vehicle_append_uint(out, input.ignition);
        *out++ = ' ';
        out = vehicle_append_uint(out, input.speed_kmh);
        *out++ = ' ';
        out = vehicle_append_uint(out, input.rpm);
        *out++ = '\n';
        vehicle_write_all(line, (unsigned long)(out - line));
        return 0;
    }
    if (status == VEHICLE_PARSE_RESET) {
        vehicle_write_text("RESET\n");
        return 0;
    }
    if (status == VEHICLE_ERR_VERSION) {
        vehicle_write_text("ERROR version\n");
    } else if (status == VEHICLE_ERR_BOUNDS) {
        vehicle_write_text("ERROR bounds\n");
    } else if (status == VEHICLE_ERR_TRANSITION) {
        vehicle_write_text("ERROR transition\n");
    } else {
        vehicle_write_text("ERROR syntax\n");
    }
    return 1;
}

#ifdef ENTRYNAV_VEHICLE_TOOL_HOST
int main(void) {
    return entrynav_vehicle_tool();
}
#else
void _start(void) {
    int code = entrynav_vehicle_tool();
    _exit(code);
}
#endif
