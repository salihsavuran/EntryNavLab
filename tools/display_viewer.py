"""Host Tk viewer, rendering adapter and bounded queue controller.

Blocking child/stream I/O lives in tools.display_player.QueueStreamWorker on a
background thread; the viewer/controller only polls a bounded queue with
non-blocking timeouts.  Importing this module never opens a display and never
creates a Tk root; tkinter is imported lazily inside TkDisplayViewer.
"""
from __future__ import annotations

import argparse
import base64
import json
import struct
import sys
import tempfile
import threading
import time
import zlib
from pathlib import Path
from typing import Any, Callable

from tools.display_player import (
    BoundedFrameQueue,
    DisplayPlayerError,
    PlaybackPacer,
    QueueStreamWorker,
)

VIEWER_SCHEMA = "entrynav-display-viewer/v1"
DISPLAY_WIDTH = 800
DISPLAY_HEIGHT = 480
DEFAULT_POLL_MS = 15
DEFAULT_SMOKE_SECONDS = 3.0
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class DisplayViewerError(ValueError):
    """Raised for viewer/rendering input errors."""


def _png_chunk(kind: bytes, data: bytes) -> bytes:
    return (
        struct.pack(">I", len(data))
        + kind
        + data
        + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    )


def rgba_to_png(
    width: int, height: int, pixels: bytes | bytearray | memoryview
) -> bytes:
    """Encode tightly packed top-left RGBA8888 into a deterministic PNG."""
    for name, value in (("width", width), ("height", height)):
        if isinstance(value, bool) or not isinstance(value, int) or value < 1:
            raise DisplayViewerError(f"{name} must be a positive integer")
    if width > 800 or height > 480:
        raise DisplayViewerError("dimensions exceed 800x480 viewer area")
    if not isinstance(pixels, (bytes, bytearray, memoryview)):
        raise DisplayViewerError("pixels must be bytes-like")
    expected = width * height * 4
    if len(pixels) != expected:
        raise DisplayViewerError(
            f"expected {expected} RGBA bytes, got {len(pixels)}"
        )
    view = memoryview(pixels)
    stride = width * 4
    raw = bytearray()
    for y in range(height):
        raw.append(0)  # PNG filter type 0
        start = y * stride
        raw.extend(view[start : start + stride])
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (
        PNG_SIGNATURE
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", zlib.compress(bytes(raw), 6))
        + _png_chunk(b"IEND", b"")
    )


def decode_png_for_test(data: bytes) -> dict[str, Any]:
    """Small independent PNG parser used by tests/headless adapters."""
    if not isinstance(data, (bytes, bytearray)) or not data.startswith(PNG_SIGNATURE):
        raise DisplayViewerError("invalid PNG signature")
    offset = len(PNG_SIGNATURE)
    idat = bytearray()
    width = height = None
    while offset < len(data):
        if offset + 8 > len(data):
            raise DisplayViewerError("truncated PNG chunk")
        length = struct.unpack(">I", data[offset : offset + 4])[0]
        kind = data[offset + 4 : offset + 8]
        payload = data[offset + 8 : offset + 8 + length]
        crc = struct.unpack(
            ">I", data[offset + 8 + length : offset + 12 + length]
        )[0]
        if zlib.crc32(kind + payload) & 0xFFFFFFFF != crc:
            raise DisplayViewerError("PNG CRC mismatch")
        if kind == b"IHDR":
            width, height, depth, color, _comp, _filter, _interlace = struct.unpack(
                ">IIBBBBB", payload
            )
            if depth != 8 or color != 6:
                raise DisplayViewerError("PNG must be 8-bit RGBA")
        elif kind == b"IDAT":
            idat.extend(payload)
        elif kind == b"IEND":
            break
        offset += 12 + length
    if width is None or height is None:
        raise DisplayViewerError("PNG missing IHDR")
    raw = zlib.decompress(bytes(idat))
    stride = width * 4
    if len(raw) != (stride + 1) * height:
        raise DisplayViewerError("PNG raw size mismatch")
    pixels = bytearray()
    for y in range(height):
        row = raw[y * (stride + 1) : (y + 1) * (stride + 1)]
        if row[0] != 0:
            raise DisplayViewerError("unsupported PNG filter")
        pixels.extend(row[1:])
    return {"width": width, "height": height, "pixels": bytes(pixels)}


class FrameImageAdapter:
    """Convert top-left RGBA frames to PNG/Tk images via an injectable factory."""

    def __init__(
        self,
        photo_factory: Callable[..., Any] | None = None,
    ) -> None:
        self.photo_factory = photo_factory or self._default_photo_factory
        self.rendered_count = 0
        self.last_png_sha256: str | None = None
        self.current_image: Any | None = None

    @staticmethod
    def _default_photo_factory(**kwargs: Any) -> Any:
        import tkinter

        return tkinter.PhotoImage(**kwargs)

    def encode_for_tk(self, frame: Any) -> str:
        png = rgba_to_png(frame.width, frame.height, frame.pixels)
        return base64.b64encode(png).decode("ascii")

    def render(self, frame: Any) -> Any:
        if not hasattr(frame, "width") or not hasattr(frame, "height") or not hasattr(frame, "pixels"):
            raise DisplayViewerError("frame must expose width/height/pixels")
        png = rgba_to_png(frame.width, frame.height, frame.pixels)
        import hashlib

        self.last_png_sha256 = hashlib.sha256(png).hexdigest()
        data = base64.b64encode(png).decode("ascii")
        image = self.photo_factory(data=data, format="png")
        self.rendered_count += 1
        self.current_image = image
        return image


class DisplayViewerController:
    """Widget-agnostic viewer/status adapter testable with fake widgets."""

    def __init__(
        self,
        queue: BoundedFrameQueue,
        adapter: FrameImageAdapter,
        *,
        image_area: Any,
        status_label: Any,
        mode_label: Any,
        source_label: Any,
        mode: str = "probe",
        source_description: str | None = None,
        pacer: PlaybackPacer | None = None,
        clock: Callable[[], float] = time.monotonic,
        metrics: Any | None = None,
    ) -> None:
        if mode not in {"probe", "video"}:
            raise DisplayViewerError("mode must be 'probe' or 'video'")
        self.queue = queue
        self.adapter = adapter
        self.image_area = image_area
        self.status_label = status_label
        self.mode_label = mode_label
        self.source_label = source_label
        self.mode = mode
        self.clock = clock
        self.pacer = pacer
        self.metrics = metrics
        self.state = "paused"
        self.last_record: Any | None = None
        self.polled = 0
        self.displayed_count = 0
        self.rendered_count = 0
        self.closed = False
        if source_description is None:
            if mode == "probe":
                source_description = "ARM GLES2/Mesa softpipe synthetic probe"
            else:
                source_description = "synthetic FFV1 host decode + ARM GLES2 texture"
        self.source_description = source_description
        self.mode_label.set_text(f"mode={mode}")
        self.source_label.set_text(f"source={source_description} (synthetic only)")
        self._set_status("paused", "waiting for frames")

    def _set_status(self, state: str, detail: str) -> None:
        self.state = state
        self.status_label.set_text(f"state={state} {detail}")

    def display_record(self, record: Any) -> bool:
        if self.closed:
            return False
        image = self.adapter.render(record)
        self.image_area.set_image(image)
        self.rendered_count += 1
        self.displayed_count += 1
        if self.metrics is not None:
            self.metrics.record_rendered(1)
            self.metrics.record_displayed(1)
        self.last_record = record
        pts = (
            f"{record.pts_numerator}/{record.pts_denominator}"
            if hasattr(record, "pts_numerator")
            else str(getattr(record, "pts_seconds", ""))
        )
        self._set_status(
            self.state,
            f"seq={getattr(record, 'sequence', '?')} pts={pts} "
            f"{record.width}x{record.height} origin=top-left "
            f"displayed={self.displayed_count} queue={self.queue.qsize()}",
        )
        return True

    def poll(self, timeout: float = 0.0) -> bool:
        """Non-blocking (default timeout 0) queue poll for the GUI thread."""
        if self.closed:
            return False
        item = self.queue.get(timeout=timeout)
        if item is None:
            return False
        self.polled += 1
        self.display_record(item)
        return True

    # Controls intentionally only update state / pacer; Tk callbacks call them.
    def play(self) -> bool:
        if self.closed:
            return False
        if self.pacer is not None:
            started = self.pacer.play(self.clock())
        else:
            started = True
        if started or self.state == "playing":
            self._set_status("playing", "controls=play")
        return started

    def pause(self) -> bool:
        if self.closed:
            return False
        if self.pacer is not None:
            paused = self.pacer.pause(self.clock())
        else:
            paused = self.state == "playing"
        if paused or self.state == "paused":
            self._set_status("paused", "controls=pause")
        return paused

    def restart(self) -> bool:
        if self.closed:
            return False
        if self.pacer is not None:
            self.pacer.restart(self.clock())
        self.displayed_count = 0
        self._set_status("paused", "controls=restart")
        return True

    def single_step(self) -> Any | None:
        if self.closed:
            return None
        frame = self.pacer.step(self.clock()) if self.pacer is not None else None
        if frame is not None:
            self.display_record(frame)
        else:
            self._set_status("paused", "controls=step")
        return frame

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        if self.pacer is not None:
            self.pacer.close()
        self.queue.close(discard=True)
        self._set_status("closed", "controls=close")


def _make_widget_adapters(root: Any, tk: Any) -> tuple[Any, ...]:
    """Small Tk adapters for controller text/image targets."""

    class TextWidget:
        def __init__(self, widget: Any) -> None:
            self.widget = widget
            self.text = ""

        def set_text(self, text: str) -> None:
            self.text = text
            self.widget.configure(text=text)

    class ImageWidget:
        def __init__(self, widget: Any) -> None:
            self.widget = widget
            self.image = None
            self.item = None
            if hasattr(widget, "create_image"):
                self.item = widget.create_image(0, 0, anchor="nw")

        def set_image(self, image: Any) -> None:
            self.image = image
            if self.item is not None:
                self.widget.itemconfigure(self.item, image=image)
            else:
                self.widget.configure(image=image)

    image_area = tk.Canvas(
        root,
        width=DISPLAY_WIDTH,
        height=DISPLAY_HEIGHT,
        bg="#101010",
        highlightthickness=0,
        bd=0,
    )
    image_area.pack(side="top", anchor="n")
    status_frame = tk.Frame(root)
    status_frame.pack(side="top", fill="x")
    mode_widget = tk.Label(status_frame, anchor="w", text="mode=")
    mode_widget.pack(fill="x")
    source_widget = tk.Label(status_frame, anchor="w", text="source=")
    source_widget.pack(fill="x")
    status_widget = tk.Label(status_frame, anchor="w", text="state=paused")
    status_widget.pack(fill="x")
    controls = tk.Frame(root)
    controls.pack(side="top", fill="x")
    return (
        image_area,
        ImageWidget(image_area),
        TextWidget(status_widget),
        TextWidget(mode_widget),
        TextWidget(source_widget),
        controls,
    )


class TkDisplayViewer:
    """Real Tk viewer prepared for Codex GUI smoke checks.

    No Tk root is created on import.  Construction opens the current display;
    only run this under ``--gui-smoke`` on a machine prepared for GUI tests.
    """

    def __init__(
        self,
        command: list[str],
        *,
        env: dict[str, str] | None = None,
        mode: str = "probe",
        expected_frames: int = 3,
        timeout_s: float = 20.0,
        smoke_seconds: float | None = None,
        input_data: bytes | None = None,
    ) -> None:
        import tkinter as tk

        self.tk = tk
        self.root = tk.Tk()
        self.root.title("EntryNavLab synthetic ARM display viewer")
        self.root.resizable(False, False)
        (
            self.image_widget,
            image_area,
            self.status_text,
            self.mode_text,
            self.source_text,
            controls,
        ) = _make_widget_adapters(self.root, tk)
        self.queue = BoundedFrameQueue(maxsize=2)
        self.adapter = FrameImageAdapter()
        self.pacer: PlaybackPacer | None = None
        self.history: list[Any] = []
        self.worker = QueueStreamWorker(
            command,
            queue=self.queue,
            env=env,
            expected_frames=expected_frames,
            timeout_s=timeout_s,
            input_data=input_data,
        )
        self.controller = DisplayViewerController(
            self.queue,
            self.adapter,
            image_area=image_area,
            status_label=self.status_text,
            mode_label=self.mode_text,
            source_label=self.source_text,
            mode=mode,
            pacer=None,
        )
        for label, callback in (
            ("Play", self._on_play),
            ("Pause", self._on_pause),
            ("Restart", self._on_restart),
            ("Step", self._on_step),
            ("Close", self.close),
        ):
            tk.Button(controls, text=label, command=callback).pack(side="left")
        self._after_id: str | None = None
        self._smoke_after_id: str | None = None
        self._closed = False
        if smoke_seconds is not None:
            if smoke_seconds <= 0:
                raise DisplayViewerError("smoke_seconds must be positive")
            self._smoke_after_id = self.root.after(
                int(smoke_seconds * 1000), self.close
            )

    def start(self) -> None:
        self.worker.start()
        self._after_id = self.root.after(DEFAULT_POLL_MS, self._poll)
        self.controller.play()

    def _poll(self) -> None:
        if self._closed:
            return
        # Poll at most one frame per tick; queue.get(0) never blocks the GUI.
        self.controller.state = "playing"
        displayed = self.controller.poll(timeout=0.0)
        if displayed and self.controller.last_record is not None:
            self.history.append(self.controller.last_record)
            if len(self.history) == 1:
                self.pacer = PlaybackPacer(self.history)
                self.pacer.play(self.controller.clock())
                self.controller.pacer = self.pacer
        status = self.worker.status()
        if not displayed:
            self.status_text.set_text(
                f"state={self.controller.state} queue={self.queue.qsize()} "
                f"worker={status['state']}"
            )
        if status["state"] in {"error", "timeout", "early_eof"} and not displayed:
            self.status_text.set_text(
                f"state={status['state']} error={status.get('error_code')} "
                f"decoded={status.get('decoded')}"
            )
        if not self._closed:
            self._after_id = self.root.after(DEFAULT_POLL_MS, self._poll)

    def _on_play(self) -> None:
        self.controller.play()

    def _on_pause(self) -> None:
        self.controller.pause()

    def _on_restart(self) -> None:
        self.controller.restart()
        self.history.clear()

    def _on_step(self) -> None:
        self.controller.single_step()

    def run(self) -> dict[str, Any]:
        self.start()
        self.root.mainloop()
        status = self.worker.status()
        self.controller.close()
        self.worker.close()
        return {
            "schema": VIEWER_SCHEMA,
            "status": "closed",
            "mode": self.controller.mode,
            "displayed": self.controller.displayed_count,
            "worker_state": status["state"],
            "worker_error": status.get("error_code"),
            "synthetic_sources_only": True,
        }

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._smoke_after_id is not None:
            try:
                self.root.after_cancel(self._smoke_after_id)
            except Exception:
                pass
        if self._after_id is not None:
            try:
                self.root.after_cancel(self._after_id)
            except Exception:
                pass
        self.controller.close()
        self.worker.close()
        try:
            self.root.destroy()
        except Exception:
            pass


def _probe_command(project_root: Path, temp_dir: Path) -> tuple[list[str], dict[str, str], Path]:
    from tools.display_arm import build_display_probe, _qemu_env
    from tools.display_arm import MESA_ROOT_REL
    from tools.gfx_build import tool_paths

    mesa = project_root / MESA_ROOT_REL
    built = build_display_probe(temp_dir / "viewer-build", project_root=project_root)
    if built.status != "built" or built.artifact_path is None:
        raise DisplayViewerError(
            f"ARM probe build failed: {built.reason} {built.missing_prerequisites}"
        )
    tools = tool_paths(project_root)
    command = [
        tools["qemu_arm"],
        "-cpu",
        "cortex-a9",
        "-L",
        str(mesa),
        "-E",
        f"LD_LIBRARY_PATH={mesa / 'usr/lib/arm-linux-gnueabihf'}:{mesa / 'lib/arm-linux-gnueabihf'}",
        str(built.artifact_path),
    ]
    return command, _qemu_env(mesa=mesa, home=temp_dir), temp_dir


def _video_command(project_root: Path, temp_dir: Path) -> tuple[list[str], dict[str, str]]:
    from tools.display_arm import _qemu_env, build_video_probe, MESA_ROOT_REL
    from tools.gfx_build import tool_paths

    mesa = project_root / MESA_ROOT_REL
    built = build_video_probe(temp_dir / "viewer-video-build", project_root=project_root)
    if built.status != "built" or built.artifact_path is None:
        raise DisplayViewerError(
            f"ARM video probe build failed: {built.reason} {built.missing_prerequisites}"
        )
    tools = tool_paths(project_root)
    command = [
        tools["qemu_arm"],
        "-cpu",
        "cortex-a9",
        "-L",
        str(mesa),
        "-E",
        f"LD_LIBRARY_PATH={mesa / 'usr/lib/arm-linux-gnueabihf'}:{mesa / 'lib/arm-linux-gnueabihf'}",
        str(built.artifact_path),
    ]
    return command, _qemu_env(mesa=mesa, home=temp_dir)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m tools.display_viewer",
        description="Host Tk viewer for original synthetic ARM display output.",
    )
    parser.add_argument("--help-notes", action="store_true")
    parser.add_argument("--mode", choices=("probe", "video"), default="probe")
    parser.add_argument("--video-clip", help="explicit FFV1 clip for video mode (optional; fresh synthetic clip otherwise)")
    parser.add_argument("--smoke-seconds", type=float, default=None)
    parser.add_argument("--timeout", type=float, default=20.0)
    args = parser.parse_args(argv)
    if args.smoke_seconds is None:
        parser.print_help()
        return 0
    # Real GUI smoke is opt-in for Codex only; this path creates a Tk root.
    project_root = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="entrynav-display-viewer-") as folder:
        temp_dir = Path(folder)
        try:
            input_data: bytes | None = None
            if args.mode == "video":
                from tools.display_video import decode_clip_frames, generate_ffv1_clip

                if args.video_clip:
                    clip_path = Path(args.video_clip)
                else:
                    clip_path = generate_ffv1_clip(temp_dir).path
                decoded = decode_clip_frames(clip_path)
                input_data = b"".join(decoded.frames)
                command, env = _video_command(project_root, temp_dir)
            else:
                command, env, _home = _probe_command(project_root, temp_dir)
            viewer = TkDisplayViewer(
                command,
                env=env,
                mode=args.mode,
                timeout_s=args.timeout,
                smoke_seconds=args.smoke_seconds,
                input_data=input_data,
            )
            summary = viewer.run()
        except Exception as exc:  # GUI smoke failure is reported explicitly
            print(
                json.dumps(
                    {
                        "schema": VIEWER_SCHEMA,
                        "status": "failed",
                        "error": str(exc),
                    },
                    sort_keys=True,
                ),
                file=sys.stderr,
            )
            return 1
    print(json.dumps(summary, sort_keys=True))
    return 0 if summary.get("displayed", 0) > 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
