"""Bounded streaming RGBA display protocol built on tools.gfx_frame.

Each display record is::

    32-byte little-endian DSPL metadata
    36-byte ENGF frame header from tools.gfx_frame
    tightly packed top-left RGBA8888 payload (width * height * 4)

Metadata layout::

    0  4  magic          b"DSPL"
    4  1  version        1
    5  1  origin_code    1 = top-left host origin
    6  2  meta_size      32
    8  4  sequence       uint32, starts at 0 and increments by 1
    12 4  row_stride     uint32 bytes per row (must equal width*4)
    16 8  pts_numerator  int64 >= 0
    24 4  pts_denominator uint32 > 0 (rational presentation time)
    28 4  reserved       uint32 == 0

The ENGF frame origin must be (0,0), row stride must equal the metadata
stride, frame_index must equal sequence, and dimensions are bounded to
800x480.  One streaming reader consumes a file-like object in bounded chunks
and never performs an unbounded read.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from fractions import Fraction
from typing import Any, BinaryIO, Iterator

from tools.gfx_frame import (
    HEADER_SIZE,
    HEADER_STRUCT,
    MAGIC as FRAME_MAGIC,
    MAX_HEIGHT,
    MAX_PAYLOAD_BYTES,
    MAX_STRIDE,
    MAX_U32,
    MAX_WIDTH,
    PIXEL_FORMAT_RGBA8888,
    VERSION as FRAME_VERSION,
    DecodedFrame,
    FrameLimits,
    GfxFrameError,
    decode_frame,
    encode_rgba_frame,
)

DISPLAY_SCHEMA = "entrynav-display-stream/v1"
DISPLAY_META_MAGIC = b"DSPL"
DISPLAY_META_VERSION = 1
DISPLAY_ORIGIN_TOP_LEFT = 1
DISPLAY_META_STRUCT = struct.Struct("<4sBBHIIqII")
DISPLAY_META_SIZE = DISPLAY_META_STRUCT.size
DISPLAY_WIDTH = 800
DISPLAY_HEIGHT = 480
DISPLAY_ROW_STRIDE = DISPLAY_WIDTH * 4
DISPLAY_PAYLOAD_BYTES = DISPLAY_ROW_STRIDE * DISPLAY_HEIGHT
DISPLAY_MAX_RECORD_BYTES = DISPLAY_META_SIZE + HEADER_SIZE + DISPLAY_PAYLOAD_BYTES
READ_CHUNK_BYTES = 64 * 1024
MAX_PTS_DENOMINATOR = 1_000_000_000


class DisplayStreamError(ValueError):
    """Raised when a display stream record violates the lab protocol."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True)
class DisplayRecord:
    sequence: int
    pts_numerator: int
    pts_denominator: int
    row_stride: int
    origin_x: int
    origin_y: int
    width: int
    height: int
    frame: DecodedFrame

    @property
    def pts_fraction(self) -> Fraction:
        return Fraction(self.pts_numerator, self.pts_denominator)

    @property
    def pts_seconds(self) -> float:
        return self.pts_numerator / self.pts_denominator

    @property
    def pixels(self) -> bytes:
        return self.frame.pixels

    @property
    def frame_sha256(self) -> str:
        return self.frame.frame_sha256

    def to_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "pts_numerator": self.pts_numerator,
            "pts_denominator": self.pts_denominator,
            "pts_rational": f"{self.pts_numerator}/{self.pts_denominator}",
            "row_stride": self.row_stride,
            "origin": [self.origin_x, self.origin_y],
            "width": self.width,
            "height": self.height,
            "frame_sha256": self.frame_sha256,
        }


def default_display_limits() -> FrameLimits:
    return FrameLimits(
        max_width=DISPLAY_WIDTH,
        max_height=DISPLAY_HEIGHT,
        max_stride=DISPLAY_ROW_STRIDE,
        max_payload_bytes=DISPLAY_PAYLOAD_BYTES,
        max_origin_abs=1,
    )


def encode_display_record(
    width: int,
    height: int,
    pixels: bytes | bytearray | memoryview,
    *,
    sequence: int = 0,
    pts_numerator: int = 0,
    pts_denominator: int = 1,
    limits: FrameLimits | None = None,
) -> bytes:
    """Encode one canonical top-left display record using gfx_frame encoder."""
    active_limits = limits or default_display_limits()
    for name, value in (("sequence", sequence), ("pts_numerator", pts_numerator)):
        if isinstance(value, bool) or not isinstance(value, int):
            raise DisplayStreamError("invalid_input", f"{name} must be an integer")
    if sequence < 0 or sequence > MAX_U32:
        raise DisplayStreamError("invalid_input", "sequence must be uint32")
    if pts_numerator < 0:
        raise DisplayStreamError("invalid_timestamp", "pts_numerator must be >= 0")
    if (
        isinstance(pts_denominator, bool)
        or not isinstance(pts_denominator, int)
        or not 1 <= pts_denominator <= MAX_PTS_DENOMINATOR
    ):
        raise DisplayStreamError(
            "invalid_timestamp", "pts_denominator must be in 1..1000000000"
        )
    if isinstance(width, bool) or not isinstance(width, int) or width < 1:
        raise DisplayStreamError("invalid_dimensions", "width must be positive")
    if isinstance(height, bool) or not isinstance(height, int) or height < 1:
        raise DisplayStreamError("invalid_dimensions", "height must be positive")
    if width > active_limits.max_width or height > active_limits.max_height:
        raise DisplayStreamError(
            "oversized",
            f"dimensions {width}x{height} exceed {active_limits.max_width}x{active_limits.max_height}",
        )
    row_stride = width * 4
    if row_stride > active_limits.max_stride:
        raise DisplayStreamError("oversized", "row_stride exceeds limit")
    try:
        frame_bytes = encode_rgba_frame(
            width,
            height,
            pixels,
            frame_index=sequence,
            origin_x=0,
            origin_y=0,
            stride=row_stride,
            limits=active_limits,
        )
    except GfxFrameError as exc:
        raise DisplayStreamError(exc.code, str(exc)) from exc
    metadata = DISPLAY_META_STRUCT.pack(
        DISPLAY_META_MAGIC,
        DISPLAY_META_VERSION,
        DISPLAY_ORIGIN_TOP_LEFT,
        DISPLAY_META_SIZE,
        sequence,
        row_stride,
        pts_numerator,
        pts_denominator,
        0,
    )
    return metadata + frame_bytes


class DisplayStreamReader:
    """Single-record-at-a-time bounded reader enforcing sequence and PTS order."""

    def __init__(
        self,
        stream: BinaryIO,
        *,
        limits: FrameLimits | None = None,
        max_read_chunk: int = READ_CHUNK_BYTES,
    ) -> None:
        if not hasattr(stream, "read"):
            raise DisplayStreamError("invalid_stream", "stream must provide read(n)")
        if (
            isinstance(max_read_chunk, bool)
            or not isinstance(max_read_chunk, int)
            or max_read_chunk < 1
        ):
            raise DisplayStreamError("invalid_input", "max_read_chunk must be positive")
        self.stream = stream
        self.limits = limits or default_display_limits()
        self.max_read_chunk = min(max_read_chunk, READ_CHUNK_BYTES)
        self.expected_sequence = 0
        self.last_pts: Fraction | None = None
        self.records_read = 0
        self.bytes_read = 0

    def _read_exact(self, length: int, *, allow_clean_eof: bool = False) -> bytes | None:
        if length < 0 or length > DISPLAY_MAX_RECORD_BYTES:
            raise DisplayStreamError("oversized", "read length exceeds bounded record")
        if length == 0:
            return b""
        buffer = bytearray(length)
        offset = 0
        while offset < length:
            request = min(self.max_read_chunk, length - offset)
            chunk = self.stream.read(request)
            if chunk is None or chunk == b"":
                if offset == 0 and allow_clean_eof:
                    return None
                raise DisplayStreamError(
                    "truncated",
                    f"expected {length} bytes, received {offset} before EOF",
                )
            if not isinstance(chunk, (bytes, bytearray, memoryview)):
                raise DisplayStreamError("invalid_stream", "read() must return bytes-like")
            chunk_view = memoryview(chunk)
            if len(chunk_view) > request:
                raise DisplayStreamError(
                    "invalid_stream", "read(n) returned more than requested bytes"
                )
            buffer[offset : offset + len(chunk_view)] = chunk_view
            offset += len(chunk_view)
            self.bytes_read += len(chunk_view)
        return bytes(buffer)

    def read_record(self) -> DisplayRecord | None:
        metadata = self._read_exact(DISPLAY_META_SIZE, allow_clean_eof=True)
        if metadata is None:
            return None
        (
            magic,
            version,
            origin_code,
            meta_size,
            sequence,
            row_stride,
            pts_numerator,
            pts_denominator,
            reserved,
        ) = DISPLAY_META_STRUCT.unpack(metadata)
        if magic != DISPLAY_META_MAGIC:
            raise DisplayStreamError("invalid_magic", f"metadata magic {magic!r}")
        if version != DISPLAY_META_VERSION:
            raise DisplayStreamError("unsupported_version", f"version {version}")
        if origin_code != DISPLAY_ORIGIN_TOP_LEFT:
            raise DisplayStreamError("invalid_origin", f"origin code {origin_code}")
        if meta_size != DISPLAY_META_SIZE:
            raise DisplayStreamError("invalid_header", f"metadata size {meta_size}")
        if reserved != 0:
            raise DisplayStreamError("invalid_header", "reserved metadata field non-zero")
        if sequence != self.expected_sequence:
            raise DisplayStreamError(
                "invalid_order",
                f"expected sequence {self.expected_sequence}, got {sequence}",
            )
        if pts_numerator < 0 or pts_numerator > 0x7FFFFFFFFFFFFFFF:
            raise DisplayStreamError("invalid_timestamp", "negative pts numerator")
        if not 1 <= pts_denominator <= MAX_PTS_DENOMINATOR:
            raise DisplayStreamError(
                "invalid_timestamp", f"invalid pts denominator {pts_denominator}"
            )
        current_pts = Fraction(pts_numerator, pts_denominator)
        if self.last_pts is not None and current_pts < self.last_pts:
            raise DisplayStreamError(
                "invalid_timestamp_order",
                f"presentation timestamp {current_pts} decreased from {self.last_pts}",
            )
        if (
            row_stride < 4
            or row_stride > self.limits.max_stride
            or row_stride % 4 != 0
        ):
            raise DisplayStreamError("invalid_stride", f"invalid row_stride {row_stride}")

        header = self._read_exact(HEADER_SIZE, allow_clean_eof=False)
        assert header is not None
        (
            frame_magic,
            frame_version,
            pixel_format,
            frame_header_size,
            frame_index,
            width,
            height,
            frame_stride,
            origin_x,
            origin_y,
            payload_length,
        ) = HEADER_STRUCT.unpack_from(header, 0)
        if frame_magic != FRAME_MAGIC:
            raise DisplayStreamError("invalid_magic", f"frame magic {frame_magic!r}")
        if frame_version != FRAME_VERSION:
            raise DisplayStreamError("unsupported_version", f"frame version {frame_version}")
        if pixel_format != PIXEL_FORMAT_RGBA8888:
            raise DisplayStreamError(
                "unsupported_pixel_format", f"pixel format {pixel_format}"
            )
        if frame_header_size != HEADER_SIZE:
            raise DisplayStreamError(
                "invalid_header", f"frame header size {frame_header_size}"
            )
        if frame_index != sequence:
            raise DisplayStreamError(
                "invalid_order",
                f"frame index {frame_index} != expected sequence {sequence}",
            )
        if width == 0 or height == 0:
            raise DisplayStreamError("invalid_dimensions", "zero frame dimensions")
        if width > MAX_U32 or height > MAX_U32 or width * 4 > MAX_U32 or width * height * 4 > MAX_U32:
            raise DisplayStreamError("overflow", "frame dimension calculation overflow")
        if width > self.limits.max_width or height > self.limits.max_height:
            raise DisplayStreamError(
                "oversized",
                f"frame dimensions {width}x{height} exceed {self.limits.max_width}x{self.limits.max_height}",
            )
        if frame_stride != row_stride or frame_stride != width * 4:
            raise DisplayStreamError(
                "invalid_stride",
                f"frame stride {frame_stride}, metadata {row_stride}, expected {width * 4}",
            )
        if origin_x != 0 or origin_y != 0:
            raise DisplayStreamError(
                "invalid_origin", f"frame origin ({origin_x},{origin_y}) is not top-left (0,0)"
            )
        expected_payload = frame_stride * height
        if payload_length != expected_payload:
            raise DisplayStreamError(
                "invalid_payload_length",
                f"payload {payload_length} != stride*height {expected_payload}",
            )
        if payload_length > self.limits.max_payload_bytes:
            raise DisplayStreamError(
                "oversized",
                f"payload {payload_length} exceeds {self.limits.max_payload_bytes}",
            )
        payload = self._read_exact(payload_length, allow_clean_eof=False)
        assert payload is not None
        try:
            decoded = decode_frame(header + payload, limits=self.limits)
        except GfxFrameError as exc:
            raise DisplayStreamError(exc.code, str(exc)) from exc
        if (
            decoded.frame_index != sequence
            or decoded.width != width
            or decoded.height != height
            or decoded.stride != row_stride
            or decoded.origin_x != 0
            or decoded.origin_y != 0
        ):
            raise DisplayStreamError("invalid_header", "decoded frame metadata mismatch")
        record = DisplayRecord(
            sequence=sequence,
            pts_numerator=pts_numerator,
            pts_denominator=pts_denominator,
            row_stride=row_stride,
            origin_x=origin_x,
            origin_y=origin_y,
            width=width,
            height=height,
            frame=decoded,
        )
        self.expected_sequence += 1
        self.last_pts = current_pts
        self.records_read += 1
        return record

    def iter_records(self) -> Iterator[DisplayRecord]:
        while True:
            record = self.read_record()
            if record is None:
                return
            yield record


def decode_display_stream(
    data: bytes | bytearray | memoryview,
    *,
    limits: FrameLimits | None = None,
    max_read_chunk: int = READ_CHUNK_BYTES,
) -> tuple[DisplayRecord, ...]:
    """Decode all records from a bytes-like buffer through the streaming reader."""
    import io

    reader = DisplayStreamReader(
        io.BytesIO(bytes(data)), limits=limits, max_read_chunk=max_read_chunk
    )
    return tuple(reader.iter_records())
