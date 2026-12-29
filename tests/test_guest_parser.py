from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path

HARNESS = r"""
#include <stdio.h>
#include <string.h>
struct entrynav_vehicle_input { unsigned int t_ms; unsigned int ignition; unsigned int speed_kmh; unsigned int rpm; };
int parse_vehicle_input(const char *data, unsigned int length, struct entrynav_vehicle_input *out);
static int check(const char *s, int expected) {
    struct entrynav_vehicle_input v = {0, 0, 0, 0};
    int rc = parse_vehicle_input(s, (unsigned)strlen(s), &v);
    if ((rc == 0) != (expected == 0)) return 1;
    if (rc == 0 && (v.t_ms != 100 || v.ignition != 1 || v.speed_kmh != 30 || v.rpm != 1800)) return 2;
    return 0;
}
int main(void) {
    if (check("100,1,30,1800\n", 0) != 0) return 1;
    const char *bad[] = {
        "", "100,1,30,1800", "100,2,30,1800\n", "100,1,-1,1800\n",
        "100,1,30,1800\n\n", "100,1,30,1800,1\n", "a,1,30,1800\n",
        "100,1,30\n", "100,1,301,1800\n", "100,1,30,12001\n",
        "86400001,1,30,1800\n", "100,1,30,1800\r\n", NULL
    };
    for (int i = 0; bad[i] != NULL; ++i) {
        if (check(bad[i], -1) != 0) return 10 + i;
    }
    char long_input[100];
    memset(long_input, '1', sizeof(long_input) - 1);
    long_input[sizeof(long_input) - 1] = '\0';
    if (check(long_input, -1) != 0) return 30;
    struct entrynav_vehicle_input v = {0, 0, 0, 0};
    if (parse_vehicle_input(NULL, 0, &v) == 0) return 31;
    if (parse_vehicle_input("100,1,30,1800\n", 14, NULL) == 0) return 32;
    if (parse_vehicle_input("100,1,30,1800\n", 13, &v) == 0) return 33;
    return 0;
}
"""


class GuestNativeParserTests(unittest.TestCase):
    def test_native_parser_temporary_build_with_malformed_frames(self) -> None:
        runtime = Path("emulator/guest/runtime.c")
        self.assertTrue(runtime.is_file())
        with tempfile.TemporaryDirectory() as folder:
            tmp = Path(folder)
            harness = tmp / "harness.c"
            harness.write_text(HARNESS, encoding="utf-8")
            binary = tmp / "parser"
            result = subprocess.run(
                ["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-DENTRYNAV_NO_START",
                 str(runtime), str(harness), "-o", str(binary)],
                capture_output=True,
                text=True,
                check=False,
                timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            run = subprocess.run([str(binary)], capture_output=True, text=True, timeout=10)
            self.assertEqual(run.returncode, 0, run.stderr)

    def test_parser_is_bounded_in_guest_source(self) -> None:
        source = Path("emulator/guest/runtime.c").read_text(encoding="utf-8")
        self.assertIn("#define ENTRYNAV_INPUT_MAX 64", source)
        self.assertIn("ENTRYNAV_MAX_SPEED 300u", source)
        self.assertIn("ENTRYNAV_MAX_RPM 12000u", source)
        self.assertIn("ENTRYNAV_NO_START", source)
        self.assertNotIn("malloc", source)


if __name__ == "__main__":
    unittest.main()
