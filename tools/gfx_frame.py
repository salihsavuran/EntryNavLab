"""Strict lab-only framed RGBA8888 stream codec.

Wire layout (little-endian, 36-byte header followed by rows)::

    0  4  magic             b"ENGF"
    4  1  version           1
    5  1  pixel_format      1 = RGBA8888, 4 bytes/pixel
    6  2  header_size       36 (must equal)
    8  4  frame_index       uint32, stream starts at 0 and increments by 1
    12 4  width             uint32 pixels
    16 4  height            uint32 pixels
    20 4  stride            uint32 bytes per row (>= width*4, multiple of 4)
    24 4  origin_x          int32 pixel offset
    28 4  origin_y          int32 pixel offset
    32 4  payload_length    uint32 must equal stride * height

Rows are stored top-to-bottom (row 0 is the top row), pixels left-to-right.
The decoder validates header fields, limits, payload length and stream order
before copying pixels or allocating payload-sized objects.
"""
from __future__ import annotations

import hashlib
import io
import struct
from dataclasses import dataclass
from typing import Any

MAGIC = b"ENGF"
VERSION = 1
PIXEL_FORMAT_RGBA8888 = 1
HEADER_STRUCT = struct.Struct("<4sBBHIIIIiiI")
HEADER_SIZE = HEADER_STRUCT.size
MAX_WIDTH = 800
MAX_HEIGHT = 480
MAX_STRIDE = MAX_WIDTH * 4
MAX_PAYLOAD_BYTES = MAX_WIDTH * MAX_HEIGHT * 4
MAX_ORIGIN_ABS = 4096
MAX_U32 = 0xFFFFFFFF


class GfxFrameError(ValueError):
    """Raised when a framed RGBA8888 stream violates the lab protocol."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code


@dataclass(frozen=True)
class FrameLimits:
    max_width: int = MAX_WIDTH
    max_height: int = MAX_HEIGHT
    max_stride: int = MAX_STRIDE
    max_payload_bytes: int = MAX_PAYLOAD_BYTES
    max_origin_abs: int = MAX_ORIGIN_ABS

    def __post_init__(self) -> None:
        for name in (
            "max_width",
            "max_height",
            "max_stride",
            "max_payload_bytes",
            "max_origin_abs",
        ):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive integer")


@dataclass(frozen=True)
class FrameHeader:
    frame_index: int
    width: int
    height: int
    stride: int
    origin_x: int
    origin_y: int
    payload_length: int
    total_size: int

    def to_dict(self) -> dict[str, int]:
        return {
            "frame_index": self.frame_index,
            "width": self.width,
            "height": self.height,
            "stride": self.stride,
            "origin_x": self.origin_x,
            "origin_y": self.origin_y,
            "payload_length": self.payload_length,
            "total_size": self.total_size,
        }


@dataclass(frozen=True)
class DecodedFrame:
    frame_index: int
    width: int
    height: int
    stride: int
    origin_x: int
    origin_y: int
    payload_length: int
    pixels: bytes
    raw_payload: bytes

    @property
    def pixel_count(self) -> int:
        return self.width * self.height

    @property
    def frame_sha256(self) -> str:
        return hashlib.sha256(self.pixels).hexdigest()

    def to_dict(self, *, include_pixels: bool = False) -> dict[str, Any]:
        result: dict[str, Any] = {
            "frame_index": self.frame_index,
            "width": self.width,
            "height": self.height,
            "stride": self.stride,
            "origin_x": self.origin_x,
            "origin_y": self.origin_y,
            "payload_length": self.payload_length,
            "pixel_count": self.pixel_count,
            "frame_sha256": self.frame_sha256,
        }
        if include_pixels:
            result["pixels_hex"] = self.pixels.hex()
        return result


def _as_bytes(data: Any) -> bytes | bytearray | memoryview:
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise GfxFrameError("invalid_input", "frame data must be bytes-like")
    return data


def parse_header(
    data: bytes | bytearray | memoryview,
    *,
    limits: FrameLimits | None = None,
    allow_trailing: bool = False,
) -> FrameHeader:
    """Validate the 36-byte header and payload boundaries without copying."""
    view = _as_bytes(data)
    active = limits or FrameLimits()
    if len(view) < HEADER_SIZE:
        raise GfxFrameError(
            "truncated", f"need {HEADER_SIZE} header bytes, got {len(view)}"
        )
    (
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
    ) = HEADER_STRUCT.unpack_from(view, 0)
    if magic != MAGIC:
        raise GfxFrameError("invalid_magic", f"magic {magic!r} is not {MAGIC!r}")
    if version != VERSION:
        raise GfxFrameError("unsupported_version", f"unsupported version {version}")
    if pixel_format != PIXEL_FORMAT_RGBA8888:
        raise GfxFrameError(
            "unsupported_pixel_format", f"unsupported pixel format {pixel_format}"
        )
    if header_size != HEADER_SIZE:
        raise GfxFrameError(
            "invalid_header_size", f"expected header size {HEADER_SIZE}, got {header_size}"
        )
    if width == 0 or height == 0:
        raise GfxFrameError("invalid_dimensions", "width and height must be non-zero")
    # Arithmetic checks happen before any limit or allocation decisions.
    if width * 4 > MAX_U32 or width * height * 4 > MAX_U32:
        raise GfxFrameError("overflow", "width/height pixel byte calculation overflows")
    row_bytes = width * 4
    if stride == 0 or stride < row_bytes or stride % 4 != 0:
        raise GfxFrameError(
            "invalid_stride", f"stride {stride} invalid for width {width}"
        )
    if stride * height > MAX_U32:
        raise GfxFrameError("overflow", "stride * height overflows uint32")
    if abs(origin_x) > active.max_origin_abs or abs(origin_y) > active.max_origin_abs:
        raise GfxFrameError(
            "invalid_origin",
            f"origin ({origin_x},{origin_y}) exceeds ±{active.max_origin_abs}",
        )
    if width > active.max_width or height > active.max_height:
        raise GfxFrameError(
            "oversized",
            f"dimensions {width}x{height} exceed {active.max_width}x{active.max_height}",
        )
    if stride > active.max_stride:
        raise GfxFrameError(
            "oversized", f"stride {stride} exceeds limit {active.max_stride}"
        )
    expected_payload = stride * height
    if expected_payload > active.max_payload_bytes:
        raise GfxFrameError(
            "oversized",
            f"payload {expected_payload} exceeds limit {active.max_payload_bytes}",
        )
    if payload_length > active.max_payload_bytes:
        raise GfxFrameError(
            "oversized",
            f"declared payload {payload_length} exceeds limit {active.max_payload_bytes}",
        )
    if payload_length != expected_payload:
        raise GfxFrameError(
            "invalid_payload_length",
            f"declared payload {payload_length} != stride*height {expected_payload}",
        )
    total_size = HEADER_SIZE + payload_length
    if len(view) < total_size:
        raise GfxFrameError(
            "truncated",
            f"need {total_size} bytes including payload, got {len(view)}",
        )
    if not allow_trailing and len(view) > total_size:
        raise GfxFrameError(
            "trailing_bytes", f"{len(view) - total_size} trailing byte(s) after frame"
        )
    return FrameHeader(
        frame_index=frame_index,
        width=width,
        height=height,
        stride=stride,
        origin_x=origin_x,
        origin_y=origin_y,
        payload_length=payload_length,
        total_size=total_size,
    )


def _extract_frame(header: FrameHeader, data: bytes | bytearray | memoryview) -> DecodedFrame:
    view = memoryview(data)
    raw_payload = bytes(view[HEADER_SIZE : HEADER_SIZE + header.payload_length])
    row_bytes = header.width * 4
    if header.stride == row_bytes:
        pixels = raw_payload
    else:
        compact = bytearray(row_bytes * header.height)
        for row in range(header.height):
            source = row * header.stride
            target = row * row_bytes
            compact[target : target + row_bytes] = raw_payload[
                source : source + row_bytes
            ]
        pixels = bytes(compact)
    return DecodedFrame(
        frame_index=header.frame_index,
        width=header.width,
        height=header.height,
        stride=header.stride,
        origin_x=header.origin_x,
        origin_y=header.origin_y,
        payload_length=header.payload_length,
        pixels=pixels,
        raw_payload=raw_payload,
    )


def decode_frame(
    data: bytes | bytearray | memoryview,
    *,
    limits: FrameLimits | None = None,
) -> DecodedFrame:
    header = parse_header(data, limits=limits, allow_trailing=False)
    return _extract_frame(header, data)


def encode_rgba_frame(
    width: int,
    height: int,
    pixels: bytes | bytearray | memoryview,
    *,
    frame_index: int = 0,
    origin_x: int = 0,
    origin_y: int = 0,
    stride: int | None = None,
    limits: FrameLimits | None = None,
) -> bytes:
    """Encode compact RGBA pixels into the canonical little-endian frame."""
    active = limits or FrameLimits()
    for name, value in (("width", width), ("height", height), ("frame_index", frame_index)):
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= MAX_U32:
            raise GfxFrameError("invalid_dimensions", f"{name} is not a valid uint32")
    if width < 1 or height < 1:
        raise GfxFrameError("invalid_dimensions", "width and height must be non-zero")
    pixel_view = memoryview(pixels)
    expected_compact = width * height * 4
    if len(pixel_view) != expected_compact:
        raise GfxFrameError(
            "invalid_payload_length",
            f"pixels length {len(pixel_view)} != {expected_compact}",
        )
    row_bytes = width * 4
    if stride is None:
        stride = row_bytes
    if stride == 0 or stride < row_bytes or stride % 4 != 0:
        raise GfxFrameError(
            "invalid_stride", f"stride {stride} invalid for width {width}"
        )
    payload = bytearray(stride * height)
    for row in range(height):
        source = row * row_bytes
        target = row * stride
        payload[target : target + row_bytes] = pixel_view[source : source + row_bytes]
    header = HEADER_STRUCT.pack(
        MAGIC,
        VERSION,
        PIXEL_FORMAT_RGBA8888,
        HEADER_SIZE,
        frame_index,
        width,
        height,
        stride,
        origin_x,
        origin_y,
        len(payload),
    )
    encoded = header + bytes(payload)
    # Strict self-validation catches overflow/limit/origin errors consistently.
    decode_frame(encoded, limits=active)
    return encoded


class FrameStreamDecoder:
    """Stateful stream decoder enforcing frame indices 0,1,2,... in order."""

    def __init__(self, *, limits: FrameLimits | None = None) -> None:
        self.limits = limits or FrameLimits()
        self.next_index = 0
        self.frames_decoded = 0

    def decode_stream(
        self, data: bytes | bytearray | memoryview
    ) -> tuple[DecodedFrame, ...]:
        view = _as_bytes(data)
        frames: list[DecodedFrame] = []
        offset = 0
        while offset < len(view):
            header = parse_header(
                view[offset:], limits=self.limits, allow_trailing=True
            )
            # Ordering is checked before payload extraction/allocation.
            if header.frame_index != self.next_index:
                raise GfxFrameError(
                    "invalid_order",
                    f"expected frame index {self.next_index}, got {header.frame_index}",
                )
            chunk = view[offset : offset + header.total_size]
            frame = _extract_frame(header, chunk)
            frames.append(frame)
            self.next_index += 1
            self.frames_decoded += 1
            offset += header.total_size
        return tuple(frames)


def decode_stream(
    data: bytes | bytearray | memoryview, *, limits: FrameLimits | None = None
) -> tuple[DecodedFrame, ...]:
    return FrameStreamDecoder(limits=limits).decode_stream(data)
