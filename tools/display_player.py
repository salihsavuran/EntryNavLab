"""Headless playback pacing and bounded subprocess frame-source worker.

No Tk or display is used here.  The worker reads a binary display stream on a
background thread, pushes frames into a bounded queue and drains stderr so a
GUI/main thread never performs blocking I/O.  Child timeouts and closes are
bounded and always clean up the process.
"""
from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

from tools.display_stream import DisplayStreamError, DisplayStreamReader

PLAYER_MAX_LATE_SECONDS = 0.5
DEFAULT_WORKER_TIMEOUT_S = 15.0
DEFAULT_STDERR_LIMIT = 64 * 1024


class DisplayPlayerError(ValueError):
    """Raised for invalid playback/worker inputs."""


class BoundedFrameQueue:
    """Thread-safe frame queue with bounded capacity and oldest-drop policy."""

    def __init__(self, maxsize: int = 2) -> None:
        if isinstance(maxsize, bool) or not isinstance(maxsize, int) or maxsize < 1:
            raise DisplayPlayerError("maxsize must be a positive integer")
        self.maxsize = maxsize
        self._items: list[Any] = []
        self._condition = threading.Condition()
        self._closed = False
        self.total_put = 0
        self.total_dropped = 0
        self.peak_size = 0
        self.closed = False

    def put(self, item: Any) -> dict[str, Any]:
        with self._condition:
            if self._closed:
                raise DisplayPlayerError("queue is closed")
            dropped = None
            if len(self._items) >= self.maxsize:
                dropped = self._items.pop(0)
                self.total_dropped += 1
            self._items.append(item)
            self.total_put += 1
            self.peak_size = max(self.peak_size, len(self._items))
            self._condition.notify_all()
            return {
                "accepted": True,
                "dropped": dropped is not None,
                "queue_size": len(self._items),
                "total_put": self.total_put,
                "total_dropped": self.total_dropped,
                "peak_size": self.peak_size,
            }

    def put_blocking(self, item: Any, timeout: float | None = None) -> bool:
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._condition:
            while len(self._items) >= self.maxsize and not self._closed:
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return False
                self._condition.wait(remaining)
            if self._closed:
                raise DisplayPlayerError("queue is closed")
            self._items.append(item)
            self.total_put += 1
            self.peak_size = max(self.peak_size, len(self._items))
            self._condition.notify_all()
            return True

    def get(self, timeout: float | None = None) -> Any | None:
        with self._condition:
            if not self._items and not self._closed:
                self._condition.wait(timeout)
            if self._items:
                item = self._items.pop(0)
                self._condition.notify_all()
                return item
            return None

    def qsize(self) -> int:
        with self._condition:
            return len(self._items)

    def close(self, *, discard: bool = False) -> None:
        with self._condition:
            if discard:
                self._items.clear()
            self._closed = True
            self._condition.notify_all()

    def is_closed(self) -> bool:
        with self._condition:
            return self._closed


class PlaybackPacer:
    """Deterministic monotonic scheduling for frame sequences with rational PTS.

    Frame objects must expose ``pts_seconds`` and ideally ``sequence``.
    A single ``advance(now)`` delivers at most one frame: if several frames are
    due, stale frames are dropped and only the latest non-stale frame is
    delivered.  Frames older than ``max_late_seconds`` are dropped without
    display.  Calling ``pause``/``play`` repeatedly preserves the remaining
    interval using an injectable monotonic clock.
    """

    def __init__(
        self,
        frames: list[Any] | tuple[Any, ...],
        *,
        clock: Callable[[], float] = time.monotonic,
        max_late_seconds: float = PLAYER_MAX_LATE_SECONDS,
    ) -> None:
        if isinstance(max_late_seconds, bool) or not isinstance(max_late_seconds, (int, float)) or max_late_seconds < 0:
            raise DisplayPlayerError("max_late_seconds must be non-negative")
        self.frames = list(frames)
        self.clock = clock
        self.max_late_seconds = float(max_late_seconds)
        pts = [float(getattr(frame, "pts_seconds", 0.0)) for frame in self.frames]
        if any(b < a for a, b in zip(pts, pts[1:])):
            raise DisplayPlayerError("frame presentation timestamps must be non-decreasing")
        self._pts = pts
        self.index = 0
        self.playing = False
        self.closed = False
        self.eof = len(self.frames) == 0
        self.state = "eof" if not self.frames else "paused"
        self.paused_pts = pts[0] if pts else 0.0
        self._anchor_wall: float | None = None
        self._anchor_pts = self.paused_pts
        self.late_dropped = 0
        self.delivered_count = 0
        self.restart_count = 0

    def _resolve_now(self, now: float | None) -> float:
        return self.clock() if now is None else float(now)

    def _virtual_pts(self, now: float) -> float:
        if self.playing and self._anchor_wall is not None:
            return self._anchor_pts + max(0.0, now - self._anchor_wall)
        return self.paused_pts

    def play(self, now: float | None = None) -> bool:
        if self.closed or self.eof:
            return False
        current = self._resolve_now(now)
        if self.playing:
            return False
        if self.index >= len(self.frames):
            self.eof = True
            self.state = "eof"
            return False
        self._anchor_wall = current
        self._anchor_pts = self.paused_pts
        self.playing = True
        self.state = "playing"
        return True

    def pause(self, now: float | None = None) -> bool:
        current = self._resolve_now(now)
        if not self.playing:
            return False
        self.paused_pts = self._virtual_pts(current)
        self.playing = False
        self._anchor_wall = None
        if not self.eof:
            self.state = "paused"
        return True

    def advance(self, now: float | None = None) -> list[Any]:
        if self.closed or not self.playing or self.index >= len(self.frames):
            return []
        current = self._resolve_now(now)
        virtual = self._virtual_pts(current)
        due_indices = [
            index
            for index in range(self.index, len(self.frames))
            if self._pts[index] <= virtual + 1e-9
        ]
        if not due_indices:
            return []
        latest = due_indices[-1]
        if len(due_indices) > 1:
            self.late_dropped += len(due_indices) - 1
        self.index = latest + 1
        if virtual - self._pts[latest] > self.max_late_seconds:
            self.late_dropped += 1
            if self.index >= len(self.frames):
                self.eof = True
                self.playing = False
                self.state = "eof"
                self.paused_pts = virtual
            return []
        frame = self.frames[latest]
        self.delivered_count += 1
        if self.index >= len(self.frames):
            self.eof = True
            self.playing = False
            self.state = "eof"
            self.paused_pts = virtual
        return [frame]

    def step(self, now: float | None = None) -> Any | None:
        if self.closed or self.eof or self.index >= len(self.frames):
            return None
        current = self._resolve_now(now)
        if self.playing:
            self.pause(current)
        frame = self.frames[self.index]
        self.paused_pts = max(self.paused_pts, self._pts[self.index])
        self.index += 1
        self.delivered_count += 1
        self.eof = self.index >= len(self.frames)
        self.state = "eof" if self.eof else "paused"
        return frame

    def restart(self, now: float | None = None) -> bool:
        if self.closed:
            return False
        current = self._resolve_now(now)
        was_playing = self.playing
        self.index = 0
        self.paused_pts = self._pts[0] if self._pts else 0.0
        self.late_dropped = 0
        self.eof = not self.frames
        self.restart_count += 1
        if was_playing and self.frames:
            self._anchor_wall = current
            self._anchor_pts = self.paused_pts
            self.playing = True
            self.state = "playing"
        else:
            self.playing = False
            self._anchor_wall = None
            self.state = "eof" if self.eof else "paused"
        return True

    def close(self) -> None:
        self.closed = True
        self.playing = False
        self._anchor_wall = None
        self.state = "closed"

    def snapshot(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "frame_count": len(self.frames),
            "playing": self.playing,
            "state": self.state,
            "eof": self.eof,
            "closed": self.closed,
            "paused_pts": round(self.paused_pts, 9),
            "late_dropped": self.late_dropped,
            "delivered_count": self.delivered_count,
            "restart_count": self.restart_count,
        }


class QueueStreamWorker:
    """Background display-stream reader with bounded output/timeouts/stderr."""

    def __init__(
        self,
        command: list[str],
        *,
        queue: BoundedFrameQueue,
        env: dict[str, str] | None = None,
        cwd: str | Path | None = None,
        expected_frames: int = 3,
        timeout_s: float = DEFAULT_WORKER_TIMEOUT_S,
        max_stderr_bytes: int = DEFAULT_STDERR_LIMIT,
        input_data: bytes | None = None,
        metrics: Any | None = None,
        process_factory: Callable[..., Any] = subprocess.Popen,
    ) -> None:
        if not command:
            raise DisplayPlayerError("command must be non-empty")
        if isinstance(expected_frames, bool) or not isinstance(expected_frames, int) or expected_frames < 1:
            raise DisplayPlayerError("expected_frames must be a positive integer")
        if isinstance(timeout_s, bool) or not isinstance(timeout_s, (int, float)) or timeout_s <= 0:
            raise DisplayPlayerError("timeout_s must be positive")
        if isinstance(max_stderr_bytes, bool) or not isinstance(max_stderr_bytes, int) or max_stderr_bytes < 0:
            raise DisplayPlayerError("max_stderr_bytes must be non-negative")
        self.command = list(command)
        self.queue = queue
        self.env = env
        self.cwd = cwd
        self.expected_frames = expected_frames
        self.timeout_s = float(timeout_s)
        self.max_stderr_bytes = max_stderr_bytes
        self.input_data = input_data
        self.metrics = metrics
        self.process_factory = process_factory
        self._process: Any | None = None
        self._stdin_thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._stdout_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None
        self._timer: threading.Timer | None = None
        self._decoded = 0
        self._state = "idle"
        self._error_code: str | None = None
        self._timed_out = False
        self._early_eof = False
        self._stderr = bytearray()
        self._stderr_truncated = False
        self._returncode: int | None = None
        self._closed = False

    def start(self) -> None:
        with self._lock:
            if self._state != "idle":
                raise DisplayPlayerError("worker already started")
            self._state = "running"
        self._process = self.process_factory(
            self.command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.PIPE if self.input_data is not None else subprocess.DEVNULL,
            cwd=self.cwd,
            env=self.env,
        )
        if self.input_data is not None:
            self._stdin_thread = threading.Thread(
                target=self._stdin_loop, name="display-stdin", daemon=True
            )
            self._stdin_thread.start()
        self._stdout_thread = threading.Thread(
            target=self._stdout_loop, name="display-stdout", daemon=True
        )
        self._stderr_thread = threading.Thread(
            target=self._stderr_loop, name="display-stderr", daemon=True
        )
        self._timer = threading.Timer(self.timeout_s, self._on_timeout)
        self._timer.daemon = True
        self._stderr_thread.start()
        self._stdout_thread.start()
        self._timer.start()

    def _on_timeout(self) -> None:
        with self._lock:
            if self._state == "running":
                self._timed_out = True
                self._state = "timeout"
                self._error_code = "timeout"
            process = self._process
        if process is not None and process.poll() is None:
            try:
                process.kill()
            except OSError:
                pass

    def _stdin_loop(self) -> None:
        assert self._process is not None and self._process.stdin is not None
        data = self.input_data or b""
        try:
            view = memoryview(data)
            offset = 0
            while offset < len(view) and not self._stop_event.is_set():
                chunk = view[offset : offset + 65536]
                self._process.stdin.write(chunk)
                offset += len(chunk)
            self._process.stdin.flush()
            self._process.stdin.close()
        except (BrokenPipeError, OSError, ValueError):
            try:
                self._process.stdin.close()
            except (OSError, ValueError):
                pass

    def _stdout_loop(self) -> None:
        assert self._process is not None and self._process.stdout is not None
        reader = DisplayStreamReader(self._process.stdout)
        error_code: str | None = None
        try:
            while not self._stop_event.is_set():
                record = reader.read_record()
                if record is None:
                    break
                with self._lock:
                    self._decoded += 1
                    if self._state == "timeout":
                        break
                if self.metrics is not None:
                    self.metrics.record_produced(1)
                    self.metrics.record_decoded(1)
                try:
                    put_result = self.queue.put(record)
                except DisplayPlayerError:
                    break
                if self.metrics is not None:
                    self.metrics.record_submitted(1)
                    if put_result.get("dropped"):
                        self.metrics.record_dropped(1)
                    self.metrics.update_queue_peak(put_result.get("queue_size", 0))
        except DisplayStreamError as exc:
            error_code = exc.code
        except (OSError, ValueError) as exc:
            error_code = f"read_error:{type(exc).__name__}"
        finally:
            if self._timer is not None:
                self._timer.cancel()
            with self._lock:
                stopped = self._stop_event.is_set()
                if self._state == "running":
                    if error_code is not None:
                        self._state = "error"
                        self._error_code = error_code
                    else:
                        self._early_eof = self._decoded < self.expected_frames
                        self._state = "early_eof" if self._early_eof else "eof"
                elif self._state == "timeout":
                    if error_code is not None and self._error_code is None:
                        self._error_code = "timeout"
                elif stopped and self._state not in {"closed"}:
                    self._state = "closed"
            if not stopped and self._state not in {"closed"}:
                self.queue.close()
            else:
                self.queue.close(discard=True)

    def _stderr_loop(self) -> None:
        assert self._process is not None and self._process.stderr is not None
        try:
            while True:
                chunk = self._process.stderr.read(4096)
                if not chunk:
                    break
                if isinstance(chunk, bytes):
                    with self._lock:
                        remaining = self.max_stderr_bytes - len(self._stderr)
                        if remaining > 0:
                            self._stderr.extend(chunk[:remaining])
                        if len(chunk) > max(remaining, 0):
                            self._stderr_truncated = True
        except (OSError, ValueError):
            pass

    def close(self) -> None:
        """Close playback/queue, kill child if needed, and join bounded threads."""
        if self._process is None and self._state == "idle":
            self._closed = True
            self.queue.close(discard=True)
            with self._lock:
                self._state = "closed"
            return
        self._stop_event.set()
        if self._timer is not None:
            self._timer.cancel()
        with self._lock:
            was_terminal = self._state in {"eof", "early_eof", "timeout", "error"}
        process = self._process
        if process is not None and process.poll() is None and not was_terminal:
            try:
                process.kill()
            except OSError:
                pass
        self.queue.close(discard=True)
        if self._stdin_thread is not None:
            self._stdin_thread.join(timeout=2.0)
        if self._stdout_thread is not None:
            self._stdout_thread.join(timeout=2.0)
        if self._stderr_thread is not None:
            self._stderr_thread.join(timeout=2.0)
        if process is not None:
            try:
                self._returncode = process.wait(timeout=2.0)
            except Exception:
                self._returncode = process.poll()
            for stream in (process.stdin, process.stdout, process.stderr):
                try:
                    if stream is not None:
                        stream.close()
                except OSError:
                    pass
        with self._lock:
            self._closed = True
            if not was_terminal:
                self._state = "closed"

    def wait_closed(self, timeout: float = 5.0) -> bool:
        """Wait for stdout thread to finish (normal EOF/error/timeout)."""
        thread = self._stdout_thread
        if thread is None:
            return True
        thread.join(timeout=timeout)
        return not thread.is_alive()

    def status(self) -> dict[str, Any]:
        with self._lock:
            process = self._process
            poll = process.poll() if process is not None else None
            if self._returncode is None and poll is not None:
                self._returncode = poll
            return {
                "state": self._state,
                "decoded": self._decoded,
                "expected_frames": self.expected_frames,
                "timed_out": self._timed_out,
                "early_eof": self._early_eof,
                "error_code": self._error_code,
                "stderr_bytes": len(self._stderr),
                "stderr_truncated": self._stderr_truncated,
                "stderr": bytes(self._stderr).decode("utf-8", "replace"),
                "returncode": self._returncode,
                "closed": self._closed,
                "queue_size": self.queue.qsize(),
                "queue_dropped": self.queue.total_dropped,
                "queue_peak": self.queue.peak_size,
            }
