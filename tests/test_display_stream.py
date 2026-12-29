from __future__ import annotations

import hashlib
import io
import struct
import unittest
from fractions import Fraction

from tools.display_stream import (
    DISPLAY_HEIGHT,
    DISPLAY_MAX_RECORD_BYTES,
    DISPLAY_META_MAGIC,
    DISPLAY_META_SIZE,
    DISPLAY_META_STRUCT,
    DISPLAY_META_VERSION,
    DISPLAY_ORIGIN_TOP_LEFT,
    DISPLAY_PAYLOAD_BYTES,
    DISPLAY_ROW_STRIDE,
    DISPLAY_WIDTH,
    MAX_PTS_DENOMINATOR,
    DisplayStreamError,
    DisplayStreamReader,
    decode_display_stream,
    encode_display_record,
)
from tools.gfx_frame import (
    HEADER_SIZE,
    HEADER_STRUCT,
    MAGIC,
    PIXEL_FORMAT_RGBA8888,
    VERSION,
)


def raw_meta(
    *,
    magic: bytes = DISPLAY_META_MAGIC,
    version: int = DISPLAY_META_VERSION,
    origin_code: int = DISPLAY_ORIGIN_TOP_LEFT,
    meta_size: int = DISPLAY_META_SIZE,
    sequence: int = 0,
    row_stride: int = 8,
    pts_numerator: int = 0,
    pts_denominator: int = 1,
    reserved: int = 0,
) -> bytes:
    return DISPLAY_META_STRUCT.pack(
        magic,
        version,
        origin_code,
        meta_size,
        sequence,
        row_stride,
        pts_numerator,
        pts_denominator,
        reserved,
    )


def raw_frame_header(
    *,
    frame_index: int = 0,
    width: int = 2,
    height: int = 1,
    stride: int = 8,
    origin_x: int = 0,
    origin_y: int = 0,
    payload_length: int = 8,
    magic: bytes = MAGIC,
    version: int = VERSION,
    pixel_format: int = PIXEL_FORMAT_RGBA8888,
    header_size: int = HEADER_SIZE,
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


class ChunkedStream:
    def __init__(self, data: bytes, chunk_size: int) -> None:
        self.data = data
        self.pos = 0
        self.chunk_size = chunk_size
        self.requests: list[int] = []
        self.max_requested = 0

    def read(self, size: int) -> bytes:
        self.requests.append(size)
        self.max_requested = max(self.max_requested, size)
        if self.pos >= len(self.data):
            return b""
        count = min(size, self.chunk_size, len(self.data) - self.pos)
        result = self.data[self.pos : self.pos + count]
        self.pos += count
        return result


class HeaderOnlyStream:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.pos = 0
        self.requests: list[int] = []

    def read(self, size: int) -> bytes:
        self.requests.append(size)
        if self.pos >= len(self.data):
            raise AssertionError("reader attempted to read payload before validation")
        count = min(size, len(self.data) - self.pos)
        result = self.data[self.pos : self.pos + count]
        self.pos += count
        return result


class DisplayStreamTests(unittest.TestCase):
    def test_800x480_record_roundtrip_partial_reads_and_bounds(self) -> None:
        pixels = bytes((index * 13 + 7) & 0xFF for index in range(DISPLAY_PAYLOAD_BYTES))
        record_bytes = encode_display_record(
            DISPLAY_WIDTH,
            DISPLAY_HEIGHT,
            pixels,
            sequence=0,
            pts_numerator=0,
            pts_denominator=1,
        )
        self.assertEqual(
            len(record_bytes), DISPLAY_META_SIZE + HEADER_SIZE + DISPLAY_PAYLOAD_BYTES
        )
        self.assertLessEqual(len(record_bytes), DISPLAY_MAX_RECORD_BYTES)
        stream = ChunkedStream(record_bytes, chunk_size=4093)
        reader = DisplayStreamReader(stream)
        record = reader.read_record()
        self.assertIsNotNone(record)
        assert record is not None
        self.assertEqual(record.sequence, 0)
        self.assertEqual((record.width, record.height), (800, 480))
        self.assertEqual(record.row_stride, DISPLAY_ROW_STRIDE)
        self.assertEqual((record.origin_x, record.origin_y), (0, 0))
        self.assertEqual(record.pts_fraction, Fraction(0, 1))
        self.assertEqual(record.pts_seconds, 0.0)
        self.assertEqual(record.pixels, pixels)
        self.assertEqual(
            record.frame_sha256, hashlib.sha256(pixels).hexdigest()
        )
        self.assertEqual(record.to_dict()["pts_rational"], "0/1")
        self.assertEqual(reader.records_read, 1)
        self.assertEqual(reader.bytes_read, len(record_bytes))
        self.assertLessEqual(stream.max_requested, 64 * 1024)
        self.assertLessEqual(max(stream.requests), 64 * 1024)
        self.assertIsNone(reader.read_record())
        self.assertEqual(stream.pos, len(record_bytes))

    def test_multiple_records_sequence_rational_pts_and_clean_eof(self) -> None:
        frames = [
            (bytes([10, 20, 30, 255] * 6), 0, 1, Fraction(0, 1)),
            (bytes([40, 50, 60, 255] * 6), 1, 30, Fraction(1, 30)),
            (bytes([70, 80, 90, 255] * 6), 2, 30, Fraction(1, 15)),
        ]
        data = b"".join(
            encode_display_record(
                2,
                3,
                pixels,
                sequence=index,
                pts_numerator=pts_num,
                pts_denominator=pts_den,
            )
            for index, (pixels, pts_num, pts_den, _expected) in enumerate(frames)
        )
        decoded = decode_display_stream(data, max_read_chunk=7)
        self.assertEqual([record.sequence for record in decoded], [0, 1, 2])
        self.assertEqual([record.pts_fraction for record in decoded], [entry[3] for entry in frames])
        self.assertEqual([record.pixels for record in decoded], [entry[0] for entry in frames])
        self.assertEqual(decode_display_stream(b""), ())
        # Equal timestamps are allowed; decreasing timestamps are rejected.
        equal_pts = encode_display_record(
            2, 1, bytes(8), sequence=0, pts_numerator=1, pts_denominator=30
        ) + encode_display_record(
            2, 1, bytes(8), sequence=1, pts_numerator=1, pts_denominator=30
        )
        self.assertEqual(len(decode_display_stream(equal_pts)), 2)
        decreasing = encode_display_record(
            2, 1, bytes(8), sequence=0, pts_numerator=2, pts_denominator=30
        ) + encode_display_record(
            2, 1, bytes(8), sequence=1, pts_numerator=1, pts_denominator=30
        )
        with self.assertRaises(DisplayStreamError) as caught:
            decode_display_stream(decreasing)
        self.assertEqual(caught.exception.code, "invalid_timestamp_order")

    def test_partial_reads_and_truncation_at_every_record_region(self) -> None:
        valid = encode_display_record(
            3, 2, bytes(range(24)), sequence=0, pts_numerator=1, pts_denominator=2
        )
        offsets = [
            1,
            DISPLAY_META_SIZE - 1,
            DISPLAY_META_SIZE,
            DISPLAY_META_SIZE + 1,
            DISPLAY_META_SIZE + HEADER_SIZE - 1,
            DISPLAY_META_SIZE + HEADER_SIZE,
            len(valid) - 1,
        ]
        for cut in offsets:
            with self.subTest(cut=cut):
                with self.assertRaises(DisplayStreamError) as caught:
                    decode_display_stream(valid[:cut], max_read_chunk=3)
                self.assertEqual(caught.exception.code, "truncated")
        trailing = valid + b"X"
        with self.assertRaises(DisplayStreamError) as caught:
            decode_display_stream(trailing)
        self.assertEqual(caught.exception.code, "truncated")
        garbage = valid + b"JUNKJUNKJUNKJUNKJUNKJUNKJUNKJUNK"
        with self.assertRaises(DisplayStreamError) as caught:
            decode_display_stream(garbage)
        self.assertEqual(caught.exception.code, "invalid_magic")

    def test_metadata_header_order_timestamp_and_stride_errors_before_payload_read(self) -> None:
        payload = bytes(8)
        valid = encode_display_record(2, 1, payload)
        cases = [
            (raw_meta(magic=b"NOPE") + raw_frame_header() + payload, "invalid_magic"),
            (raw_meta(version=2) + raw_frame_header() + payload, "unsupported_version"),
            (raw_meta(origin_code=2) + raw_frame_header() + payload, "invalid_origin"),
            (raw_meta(meta_size=31) + raw_frame_header() + payload, "invalid_header"),
            (raw_meta(reserved=1) + raw_frame_header() + payload, "invalid_header"),
            (raw_meta(sequence=1) + raw_frame_header(frame_index=1) + payload, "invalid_order"),
            (raw_meta(pts_numerator=-1) + raw_frame_header() + payload, "invalid_timestamp"),
            (raw_meta(pts_denominator=0) + raw_frame_header() + payload, "invalid_timestamp"),
            (raw_meta(pts_denominator=MAX_PTS_DENOMINATOR + 1) + raw_frame_header() + payload, "invalid_timestamp"),
            (raw_meta(row_stride=18) + raw_frame_header(stride=18, payload_length=18) + bytes(18), "invalid_stride"),
            (raw_meta(row_stride=3204) + raw_frame_header(width=801, stride=3204, payload_length=3204), "invalid_stride"),
            (raw_meta(row_stride=3200) + raw_frame_header(width=801, stride=3204, payload_length=3204), "oversized"),
            (raw_meta(row_stride=8) + raw_frame_header(frame_index=1) + payload, "invalid_order"),
            (raw_meta(row_stride=8) + raw_frame_header(width=4, stride=8, payload_length=16), "invalid_stride"),
            (raw_meta(row_stride=8) + raw_frame_header(origin_x=1) + payload, "invalid_origin"),
            (raw_meta(row_stride=8) + raw_frame_header(payload_length=12) + payload, "invalid_payload_length"),
            (raw_meta(row_stride=8) + raw_frame_header(magic=b"XXXX") + payload, "invalid_magic"),
            (raw_meta(row_stride=8) + raw_frame_header(pixel_format=2) + payload, "unsupported_pixel_format"),
            (raw_meta(row_stride=8) + raw_frame_header(header_size=32) + payload, "invalid_header"),
        ]
        for data, code in cases:
            with self.subTest(code=code, length=len(data)):
                header_only = data[: DISPLAY_META_SIZE + HEADER_SIZE]
                stream = HeaderOnlyStream(header_only)
                reader = DisplayStreamReader(stream)
                with self.assertRaises(DisplayStreamError) as caught:
                    reader.read_record()
                self.assertEqual(caught.exception.code, code)
                # All validation happened before any payload read request.
                self.assertLessEqual(stream.pos, DISPLAY_META_SIZE + HEADER_SIZE)
                self.assertLessEqual(max(stream.requests, default=0), 64 * 1024)
        self.assertTrue(valid.startswith(DISPLAY_META_MAGIC))

    def test_encoder_and_reader_input_validation_and_bounds(self) -> None:
        with self.assertRaises(DisplayStreamError) as caught:
            encode_display_record(801, 1, bytes(801 * 4))
        self.assertEqual(caught.exception.code, "oversized")
        with self.assertRaises(DisplayStreamError):
            encode_display_record(2, 1, bytes(7))
        with self.assertRaises(DisplayStreamError) as caught:
            encode_display_record(2, 1, bytes(8), pts_denominator=0)
        self.assertEqual(caught.exception.code, "invalid_timestamp")
        with self.assertRaises(DisplayStreamError) as caught:
            encode_display_record(2, 1, bytes(8), pts_numerator=-1)
        self.assertEqual(caught.exception.code, "invalid_timestamp")
        with self.assertRaises(DisplayStreamError):
            encode_display_record(2, 1, bytes(8), sequence=-1)
        with self.assertRaises(DisplayStreamError):
            DisplayStreamReader(io.BytesIO(b""), max_read_chunk=0)
        with self.assertRaises(DisplayStreamError):
            DisplayStreamReader(object())  # type: ignore[arg-type]
        with self.assertRaises(DisplayStreamError) as caught:
            reader = DisplayStreamReader(HeaderOnlyStream(b"\x00" * 32))
            reader.read_record()
        self.assertIn(caught.exception.code, {"invalid_magic", "invalid_header"})

    def test_wrong_frame_index_and_noncanonical_stride_rejected(self) -> None:
        payload = bytes([1, 2, 3, 4] * 2)
        data = raw_meta(row_stride=8, sequence=2) + raw_frame_header(
            frame_index=2
        ) + payload
        with self.assertRaises(DisplayStreamError) as caught:
            decode_display_stream(data)
        self.assertEqual(caught.exception.code, "invalid_order")
        padded = raw_meta(row_stride=12) + raw_frame_header(
            width=2, stride=12, payload_length=12
        ) + bytes(12)
        with self.assertRaises(DisplayStreamError) as caught:
            decode_display_stream(padded)
        self.assertEqual(caught.exception.code, "invalid_stride")


if __name__ == "__main__":
    unittest.main()
