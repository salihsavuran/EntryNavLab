from __future__ import annotations

import struct
import unittest

from tools.gfx_frame import (
    GfxFrameError,
    HEADER_SIZE,
    HEADER_STRUCT,
    MAGIC,
    MAX_HEIGHT,
    MAX_WIDTH,
    PIXEL_FORMAT_RGBA8888,
    VERSION,
    FrameLimits,
    FrameStreamDecoder,
    decode_frame,
    decode_stream,
    encode_rgba_frame,
)


def raw_header(
    *,
    magic: bytes = MAGIC,
    version: int = VERSION,
    pixel_format: int = PIXEL_FORMAT_RGBA8888,
    header_size: int = HEADER_SIZE,
    frame_index: int = 0,
    width: int = 2,
    height: int = 2,
    stride: int = 8,
    origin_x: int = 0,
    origin_y: int = 0,
    payload_length: int = 16,
) -> bytes:
    return HEADER_STRUCT.pack(
        magic,
        version,
        pixel_format,
        header_size,
        frame_index,
        width,
        height,
        stride,
        origin_x,
        origin_y,
        payload_length,
    )


class GfxFrameTests(unittest.TestCase):
    def test_roundtrip_explicit_header_fields_and_padded_stride(self) -> None:
        pixels = bytes(range(1, 17))
        encoded = encode_rgba_frame(
            2,
            2,
            pixels,
            frame_index=7,
            origin_x=-3,
            origin_y=5,
            stride=12,
        )
        header_fields = struct.unpack_from("<4sBBH", encoded, 0)
        self.assertEqual(header_fields[0], MAGIC)
        self.assertEqual(header_fields[1], VERSION)
        self.assertEqual(header_fields[2], PIXEL_FORMAT_RGBA8888)
        self.assertEqual(header_fields[3], HEADER_SIZE)
        self.assertEqual(encoded[:4], MAGIC)
        frame = decode_frame(encoded, limits=FrameLimits(max_origin_abs=10))
        self.assertEqual(frame.frame_index, 7)
        self.assertEqual((frame.width, frame.height), (2, 2))
        self.assertEqual(frame.stride, 12)
        self.assertEqual((frame.origin_x, frame.origin_y), (-3, 5))
        self.assertEqual(frame.payload_length, 24)
        self.assertEqual(len(frame.raw_payload), 24)
        self.assertEqual(frame.pixels, pixels)
        self.assertEqual(frame.pixel_count, 4)
        self.assertEqual(len(frame.frame_sha256), 64)
        self.assertEqual(frame.raw_payload[8:12], bytes(4))  # padding bytes

    def test_800x480_limit_boundary_and_custom_small_limit(self) -> None:
        pixels = b"\x00" * (MAX_WIDTH * MAX_HEIGHT * 4)
        encoded = encode_rgba_frame(MAX_WIDTH, MAX_HEIGHT, pixels)
        self.assertEqual(len(encoded), HEADER_SIZE + MAX_WIDTH * MAX_HEIGHT * 4)
        frame = decode_frame(encoded)
        self.assertEqual(frame.pixel_count, MAX_WIDTH * MAX_HEIGHT)
        self.assertEqual(frame.payload_length, MAX_WIDTH * MAX_HEIGHT * 4)
        small = FrameLimits(
            max_width=1, max_height=1, max_stride=4,
            max_payload_bytes=4, max_origin_abs=1,
        )
        with self.assertRaises(GfxFrameError) as caught:
            decode_frame(encoded, limits=small)
        self.assertEqual(caught.exception.code, "oversized")

    def test_truncation_overflow_oversize_stride_length_trailing_origin(self) -> None:
        valid = encode_rgba_frame(2, 2, bytes(range(16)))
        cases = [
            (b"", "truncated"),
            (valid[: HEADER_SIZE - 1], "truncated"),
            (valid[:-1], "truncated"),
            (raw_header() + bytes(15), "truncated"),
            (raw_header(magic=b"NOPE") + bytes(16), "invalid_magic"),
            (raw_header(version=2) + bytes(16), "unsupported_version"),
            (raw_header(pixel_format=2) + bytes(16), "unsupported_pixel_format"),
            (raw_header(header_size=32) + bytes(16), "invalid_header_size"),
            (raw_header(width=0, stride=0, payload_length=0), "invalid_dimensions"),
            (raw_header(width=0xFFFFFFFF, height=0xFFFFFFFF, stride=4, payload_length=16), "overflow"),
            (raw_header(width=801, height=1, stride=801 * 4, payload_length=801 * 4), "oversized"),
            (raw_header(width=1, height=481, stride=4, payload_length=4 * 481), "oversized"),
            (raw_header(width=2, height=2, stride=3204, payload_length=6408), "oversized"),
            (raw_header(width=4, height=2, stride=8, payload_length=16) + bytes(16), "invalid_stride"),
            (raw_header(width=4, height=2, stride=18, payload_length=36) + bytes(36), "invalid_stride"),
            (raw_header(width=2, height=2, stride=8, payload_length=12) + bytes(12), "invalid_payload_length"),
            (raw_header(width=2, height=2, stride=8, payload_length=1_600_000) + bytes(16), "oversized"),
            (valid + b"X", "trailing_bytes"),
            (raw_header(origin_x=4097) + bytes(16), "invalid_origin"),
            (raw_header(origin_y=-4097) + bytes(16), "invalid_origin"),
        ]
        for data, code in cases:
            with self.subTest(code=code, length=len(data)):
                with self.assertRaises(GfxFrameError) as caught:
                    decode_frame(data)
                self.assertEqual(caught.exception.code, code)

    def test_stream_order_validation_and_multiple_frames(self) -> None:
        p0 = bytes([10, 20, 30, 255] * 4)
        p1 = bytes([40, 50, 60, 255] * 4)
        p2 = bytes([70, 80, 90, 255] * 4)
        f0 = encode_rgba_frame(2, 2, p0, frame_index=0)
        f1 = encode_rgba_frame(2, 2, p1, frame_index=1)
        f2 = encode_rgba_frame(2, 2, p2, frame_index=2)
        frames = decode_stream(f0 + f1 + f2)
        self.assertEqual([frame.frame_index for frame in frames], [0, 1, 2])
        self.assertEqual([frame.pixels for frame in frames], [p0, p1, p2])
        self.assertEqual(decode_stream(b""), ())

        invalid = [
            (f1, "invalid_order"),               # starts at index 1
            (f0 + f0, "invalid_order"),          # duplicate 0
            (f0 + f2, "invalid_order"),          # gap to 2
            (f1 + f0, "invalid_order"),          # decreasing
            (f0 + f1 + f2 + f1, "invalid_order"),
            (f0 + f1[:-1], "truncated"),
            (f0 + b"junk", "truncated"),
        ]
        for data, code in invalid:
            with self.subTest(code=code, length=len(data)):
                with self.assertRaises(GfxFrameError) as caught:
                    decode_stream(data)
                self.assertEqual(caught.exception.code, code)
        decoder = FrameStreamDecoder()
        self.assertEqual(decoder.decode_stream(f0)[0].frame_index, 0)
        self.assertEqual(decoder.next_index, 1)
        with self.assertRaises(GfxFrameError) as caught:
            decoder.decode_stream(f0)
        self.assertEqual(caught.exception.code, "invalid_order")

    def test_encode_rejects_bad_dimensions_pixels_and_stride(self) -> None:
        with self.assertRaises(GfxFrameError):
            encode_rgba_frame(0, 1, b"")
        with self.assertRaises(GfxFrameError):
            encode_rgba_frame(1, 1, b"\x00\x00\x00")
        with self.assertRaises(GfxFrameError):
            encode_rgba_frame(2, 1, b"\x00" * 8, stride=4)
        with self.assertRaises(GfxFrameError):
            encode_rgba_frame(2, 1, b"\x00" * 8, stride=10)
        with self.assertRaises(GfxFrameError):
            encode_rgba_frame(1, 1, b"\x00" * 4, origin_x=999999)
        with self.assertRaises(GfxFrameError):
            encode_rgba_frame(1, 1, b"\x00" * 4, frame_index=-1)
        with self.assertRaises(GfxFrameError):
            decode_frame("not bytes")  # type: ignore[arg-type]


if __name__ == "__main__":
    unittest.main()
