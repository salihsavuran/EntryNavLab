"""Independent Python reference pixel layouts for synthetic CPU probes.

The reference is intentionally separate from the C probe implementation and
uses only deterministic integer arithmetic.
"""
from __future__ import annotations

CPU_PATTERN_LAYOUT = {
    "pixel_format": "RGBA8888",
    "origin": "top-left",
    "row_order": "top-to-bottom",
    "pixel_order": "left-to-right",
    "channels": ["R", "G", "B", "A"],
    "formula": {
        "R": "(x*7 + y*3 + 17) & 0xff",
        "G": "(x*11 + y*5 + 53) & 0xff",
        "B": "(x*13 + y*7 + 97) & 0xff",
        "A": "(x*19 + y*23 + 193) & 0xff",
    },
    "probe_frame_index": 0,
    "probe_origin": [0, 0],
    "probe_stride": "width * 4",
}


def cpu_pattern_rgba(width: int, height: int) -> bytes:
    """Return compact RGBA8888 bytes for the deterministic CPU probe pattern."""
    if isinstance(width, bool) or not isinstance(width, int) or width < 1:
        raise ValueError("width must be a positive integer")
    if isinstance(height, bool) or not isinstance(height, int) or height < 1:
        raise ValueError("height must be a positive integer")
    pixels = bytearray(width * height * 4)
    offset = 0
    for y in range(height):
        for x in range(width):
            pixels[offset + 0] = (x * 7 + y * 3 + 17) & 0xFF
            pixels[offset + 1] = (x * 11 + y * 5 + 53) & 0xFF
            pixels[offset + 2] = (x * 13 + y * 7 + 97) & 0xFF
            pixels[offset + 3] = (x * 19 + y * 23 + 193) & 0xFF
            offset += 4
    return bytes(pixels)


def cpu_pattern_frame_pixels(width: int, height: int) -> bytes:
    """Alias making the pixel-layout intent explicit in tests/callers."""
    return cpu_pattern_rgba(width, height)
