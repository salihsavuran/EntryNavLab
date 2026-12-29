"""Independent CPU references for synthetic display and video frames."""
from __future__ import annotations

from fractions import Fraction
from typing import Any

from tools.display_stream import DisplayRecord

DISPLAY_WIDTH = 800
DISPLAY_HEIGHT = 480
DISPLAY_STRIDE = DISPLAY_WIDTH * 4
DISPLAY_MARKER_SIZE = 48
DISPLAY_MARKER_Y = 240
DISPLAY_FRAME_SPECS = (
    (0, 0, 1, 100),
    (1, 1, 2, 400),
    (2, 1, 1, 700),
)
DISPLAY_CORNERS = {
    "top_left": (0, 0, (255, 0, 0, 255)),
    "top_right": (DISPLAY_WIDTH - 1, 0, (0, 255, 0, 255)),
    "bottom_left": (0, DISPLAY_HEIGHT - 1, (0, 0, 255, 255)),
    "bottom_right": (
        DISPLAY_WIDTH - 1,
        DISPLAY_HEIGHT - 1,
        (255, 255, 0, 255),
    ),
}


def display_marker_rect(marker_x: int) -> tuple[int, int, int, int]:
    """Return half-open host top-left marker rectangle for a marker center."""
    half = DISPLAY_MARKER_SIZE // 2
    x0 = max(0, marker_x - half)
    y0 = max(0, DISPLAY_MARKER_Y - half)
    x1 = min(DISPLAY_WIDTH, marker_x + half)
    y1 = min(DISPLAY_HEIGHT, DISPLAY_MARKER_Y + half)
    return x0, y0, x1, y1


def expected_display_pixel(x: int, y: int, frame_index: int) -> tuple[int, int, int, int]:
    if frame_index < 0 or frame_index >= len(DISPLAY_FRAME_SPECS):
        raise ValueError("frame_index outside reference frames")
    marker_x = DISPLAY_FRAME_SPECS[frame_index][3]
    x0, y0, x1, y1 = display_marker_rect(marker_x)
    if x0 <= x < x1 and y0 <= y < y1:
        return 255, 255, 255, 255
    if x < DISPLAY_WIDTH // 2:
        return (255, 0, 0, 255) if y < DISPLAY_HEIGHT // 2 else (0, 0, 255, 255)
    return (0, 255, 0, 255) if y < DISPLAY_HEIGHT // 2 else (255, 255, 0, 255)


def expected_display_frame(frame_index: int) -> bytes:
    """Build the full 800x480 top-left reference frame efficiently."""
    if frame_index < 0 or frame_index >= len(DISPLAY_FRAME_SPECS):
        raise ValueError("frame_index outside reference frames")
    red = bytes((255, 0, 0, 255))
    green = bytes((0, 255, 0, 255))
    blue = bytes((0, 0, 255, 255))
    yellow = bytes((255, 255, 0, 255))
    white = bytes((255, 255, 255, 255))
    top_row = red * (DISPLAY_WIDTH // 2) + green * (DISPLAY_WIDTH // 2)
    bottom_row = blue * (DISPLAY_WIDTH // 2) + yellow * (DISPLAY_WIDTH // 2)
    frame = bytearray(top_row * (DISPLAY_HEIGHT // 2) + bottom_row * (DISPLAY_HEIGHT // 2))
    marker_x = DISPLAY_FRAME_SPECS[frame_index][3]
    x0, y0, x1, y1 = display_marker_rect(marker_x)
    marker_pixels = white * (x1 - x0)
    for y in range(y0, y1):
        start = y * DISPLAY_STRIDE + x0 * 4
        frame[start : start + len(marker_pixels)] = marker_pixels
    return bytes(frame)


def pixel_at(pixels: bytes, x: int, y: int, width: int = DISPLAY_WIDTH) -> tuple[int, int, int, int]:
    offset = (y * width + x) * 4
    return tuple(pixels[offset : offset + 4])  # type: ignore[return-value]


def verify_display_records(records: tuple[DisplayRecord, ...] | list[DisplayRecord]) -> dict[str, Any]:
    """Validate three fixed frames, orientation, corners and marker movement."""
    expected_count = len(DISPLAY_FRAME_SPECS)
    frame_reports: list[dict[str, Any]] = []
    all_ok = len(records) == expected_count
    previous_marker_x: int | None = None
    for index, (sequence, pts_num, pts_den, marker_x) in enumerate(DISPLAY_FRAME_SPECS):
        if index >= len(records):
            all_ok = False
            frame_reports.append(
                {
                    "sequence": sequence,
                    "ok": False,
                    "error_code": "missing_frame",
                }
            )
            continue
        record = records[index]
        expected = expected_display_frame(index)
        layout_ok = (
            record.sequence == sequence
            and record.pts_fraction == Fraction(pts_num, pts_den)
            and record.width == DISPLAY_WIDTH
            and record.height == DISPLAY_HEIGHT
            and record.row_stride == DISPLAY_STRIDE
            and record.origin_x == 0
            and record.origin_y == 0
            and len(record.pixels) == len(expected)
        )
        mismatch_count = 0
        first_mismatch: dict[str, Any] | None = None
        if len(record.pixels) == len(expected):
            for offset in range(0, len(expected), 4):
                if record.pixels[offset : offset + 4] != expected[offset : offset + 4]:
                    mismatch_count += 1
                    if first_mismatch is None:
                        pixel_index = offset // 4
                        first_mismatch = {
                            "x": pixel_index % DISPLAY_WIDTH,
                            "y": pixel_index // DISPLAY_WIDTH,
                            "expected": list(expected[offset : offset + 4]),
                            "actual": list(record.pixels[offset : offset + 4]),
                        }
        corner_checks = []
        for name, (x, y, expected_rgba) in DISPLAY_CORNERS.items():
            actual = pixel_at(record.pixels, x, y, record.width) if len(record.pixels) == len(expected) else None
            corner_checks.append(
                {
                    "corner": name,
                    "x": x,
                    "y": y,
                    "expected": list(expected_rgba),
                    "actual": list(actual) if actual is not None else None,
                    "matches": actual == expected_rgba,
                }
            )
        marker_checks = []
        if len(record.pixels) == len(expected):
            x0, y0, x1, y1 = display_marker_rect(marker_x)
            marker_samples = (
                (marker_x, DISPLAY_MARKER_Y, (255, 255, 255, 255)),
                (x0, y0, (255, 255, 255, 255)),
                (x1 - 1, y1 - 1, (255, 255, 255, 255)),
            )
            for sx, sy, expected_rgba in marker_samples:
                actual = pixel_at(record.pixels, sx, sy, record.width)
                marker_checks.append(
                    {
                        "x": sx,
                        "y": sy,
                        "expected": list(expected_rgba),
                        "actual": list(actual),
                        "matches": actual == expected_rgba,
                    }
                )
            # Old marker location must show quadrant background in next frame.
            if previous_marker_x is not None:
                old_x0, old_y0, old_x1, old_y1 = display_marker_rect(previous_marker_x)
                restored = pixel_at(record.pixels, old_x0, old_y0, record.width) == expected_display_pixel(
                    old_x0, old_y0, index
                )
            else:
                restored = True
        else:
            marker_checks = []
            restored = False
        corners_ok = all(check["matches"] for check in corner_checks)
        markers_ok = all(check["matches"] for check in marker_checks)
        frame_ok = bool(
            layout_ok
            and mismatch_count == 0
            and corners_ok
            and markers_ok
            and restored
        )
        all_ok = all_ok and frame_ok
        frame_reports.append(
            {
                "sequence": record.sequence,
                "pts_rational": f"{pts_num}/{pts_den}",
                "pts_fraction": str(Fraction(pts_num, pts_den)),
                "marker_center": [marker_x, DISPLAY_MARKER_Y],
                "marker_rect": list(display_marker_rect(marker_x)),
                "layout_ok": layout_ok,
                "mismatch_count": mismatch_count,
                "first_mismatch": first_mismatch,
                "frame_sha256": record.frame_sha256,
                "expected_sha256": __import__("hashlib").sha256(expected).hexdigest(),
                "corners_ok": corners_ok,
                "corner_checks": corner_checks,
                "marker_checks": marker_checks,
                "old_marker_restored": restored,
                "ok": frame_ok,
            }
        )
        previous_marker_x = marker_x
    if len(records) > expected_count:
        all_ok = False
    return {
        "ok": all_ok,
        "status": "passed" if all_ok else "failed",
        "expected_frame_count": expected_count,
        "actual_frame_count": len(records),
        "dimensions": {"width": DISPLAY_WIDTH, "height": DISPLAY_HEIGHT},
        "stride": DISPLAY_STRIDE,
        "origin": "top-left",
        "frames": frame_reports,
    }
