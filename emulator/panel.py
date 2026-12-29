"""Local display and controller for the lab guest. All state lives in ARM Linux."""
import os
import queue
import stat
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, NamedTuple

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__" and not __package__:
    sys.path.insert(0, str(ROOT))

from sdk.guest_transport import GuestTransport, validate_serial_key
from sdk.playback import PlaybackController
from simulation.vehicle.model import State as VehicleState
from simulation.vehicle.scenario import ScenarioEvent, parse_scenario


class ScenarioFileError(ValueError):
    """Raised when an optional --scenario file cannot be used."""


CANVAS_WIDTH = 800
CANVAS_HEIGHT = 480
PREVIEW_STRIP_Y = 486
PREVIEW_STRIP_HEIGHT = 30
PREVIEW_CONTROLS_Y = 520
PREVIEW_CONTROLS_HEIGHT = 32
BUTTON_ROW_Y = 560
WINDOW_HEIGHT = 620
PREVIEW_SMOKE_TIMEOUT_MS = 25000


def format_preview_strip(
    preview_state: VehicleState | None,
    position_ms: int = 0,
    *,
    configured: bool = True,
) -> dict[str, str]:
    """Format host synthetic preview values without reading guest state."""
    values = {"title": "SYNTHETIC PREVIEW"}
    if not configured or preview_state is None:
        values.update(
            {
                "ignition": "Ignition: --",
                "speed": "Speed: -- km/h",
                "rpm": "RPM: -- rpm",
                "position": f"Timeline: {position_ms} ms" if configured else "Timeline: -- ms",
            }
        )
        return values
    values.update(
        {
            "ignition": "Ignition: ON" if preview_state.ignition else "Ignition: OFF",
            "speed": f"Speed: {preview_state.speed_kmh} km/h",
            "rpm": f"RPM: {preview_state.rpm} rpm",
            "position": f"Timeline: {position_ms} ms",
        }
    )
    return values


def load_scenario_path(path: str | Path) -> tuple[ScenarioEvent, ...]:
    """Validate a regular local JSON scenario file before any guest launch."""
    raw = str(path)
    if not raw or "\x00" in raw or "://" in raw:
        raise ScenarioFileError("scenario must be a regular local JSON file path")
    scenario_path = Path(raw)
    try:
        info = os.lstat(scenario_path)
    except OSError as exc:
        raise ScenarioFileError(f"scenario file unavailable: {exc}") from exc
    if not stat.S_ISREG(info.st_mode):
        raise ScenarioFileError("scenario path must be a regular local file")
    try:
        text = scenario_path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ScenarioFileError(f"cannot read scenario JSON: {exc}") from exc
    try:
        return parse_scenario(text)
    except ValueError as exc:
        raise ScenarioFileError(f"invalid scenario JSON: {exc}") from exc



class State(NamedTuple):
    menu: int
    page: int
    phone: int
    play: int
    volume: int
    ignition: int
    speed: int
    rpm: int
    position: int


class Guest:
    def __init__(self):
        self.events = queue.Queue()
        self.process = subprocess.Popen(
            [ROOT / "scripts/guest-run.sh"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, text=True, errors="replace", bufsize=1)
        self.log = []
        threading.Thread(target=self.read, daemon=True).start()

    def read(self):
        for line in self.process.stdout:
            self.events.put(line.strip())
        self.events.put(None)

    def send(self, key):
        self.process.stdin.write(key + "\n")
        self.process.stdin.flush()

    def write_line(self, line: str) -> None:
        """Write one logical line (no embedded newline) to guest stdin."""
        if not isinstance(line, str) or "\n" in line or "\r" in line:
            raise ValueError("guest line must be a single text line without newline")
        self.send(line)

    def read_line(self, timeout: float = 60) -> str:
        """Read one stripped guest line, raising TimeoutError/EOFError."""
        if timeout < 0:
            raise ValueError("timeout must be non-negative")
        end = time.monotonic() + timeout
        while True:
            remaining = end - time.monotonic()
            try:
                if remaining <= 0:
                    line = self.events.get_nowait()
                else:
                    line = self.events.get(timeout=remaining)
            except queue.Empty as exc:
                raise TimeoutError("guest line timeout") from exc
            if line is None:
                raise EOFError("guest stream ended")
            self.log.append(line)
            return line

    def next_state(self, timeout=60):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            try:
                line = self.read_line(max(0, end - time.monotonic()))
            except (TimeoutError, EOFError):
                break
            if line.startswith("STATE "):
                return State(*map(int, line.split()[1:]))
        raise RuntimeError("ARM guest unavailable\n" + "\n".join(self.log[-20:]))

    def close(self):
        if self.process.poll() is None:
            try:
                self.send("quit")
                self.process.wait(timeout=3)
            except (BrokenPipeError, subprocess.TimeoutExpired):
                self.process.terminate()
                self.process.wait(timeout=5)
        self.process.stdin.close()
        self.process.stdout.close()


class GuestDisconnected(RuntimeError):
    """Raised when a panel adapter tries to use a disconnected guest transport."""


class PanelAdapter:
    """Optional headless/panel adapter with distinct guest and preview state.

    ``guest_state`` is the existing panel ``State`` reported by a guest
    transport; ``preview_state`` is a separate ``simulation.vehicle.model.State``
    produced by optional synthetic scenario playback. The two states never
    share fields or overwrite each other. No QEMU/Tk process is required.
    """

    def __init__(
        self,
        preview_events: tuple[ScenarioEvent, ...] = (),
        clock: Callable[[], int] | None = None,
        guest: GuestTransport | None = None,
        on_preview: Callable[[ScenarioEvent], None] | None = None,
        forwarder: Any | None = None,
    ) -> None:
        if preview_events and clock is None:
            raise ValueError("clock is required when preview_events are provided")
        self._preview = (
            PlaybackController(preview_events, clock) if clock is not None else None
        )
        self._guest = guest
        self._guest_disconnected = guest is None
        self._preview_cancelled = False
        self._on_preview = on_preview
        self._forwarder = forwarder
        self.forwarded_responses: list[Any] = []
        self.guest_state: State | None = None
        self.preview_state: VehicleState | None = None

    @property
    def guest_connected(self) -> bool:
        return self._guest is not None and not self._guest_disconnected

    @property
    def preview_cancelled(self) -> bool:
        return self._preview_cancelled

    @property
    def preview_playing(self) -> bool:
        return bool(self._preview and self._preview.playing and not self._preview_cancelled)

    @property
    def preview_configured(self) -> bool:
        return self._preview is not None

    @property
    def preview_now_ms(self) -> int:
        return self._preview.now_ms if self._preview is not None else 0

    @property
    def preview_ended(self) -> bool:
        return bool(self._preview is not None and self._preview.ended)

    @property
    def forwarding_enabled(self) -> bool:
        return self._forwarder is not None

    def preview_play(self) -> None:
        if self._preview is None:
            raise ValueError("preview playback is not configured")
        self._preview_cancelled = False
        self._preview.play()

    def preview_pause(self) -> None:
        if self._preview is not None:
            self._preview.pause()

    def preview_restart(self) -> None:
        if self._preview is None:
            raise ValueError("preview playback is not configured")
        self._preview.restart()
        self.preview_state = None
        self._preview_cancelled = False

    def preview_seek(self, t_ms: int) -> VehicleState | None:
        if self._preview is None:
            raise ValueError("preview playback is not configured")
        state = self._preview.seek(t_ms)
        self.preview_state = state
        self._preview_cancelled = False
        return state

    def preview_set_speed(self, rate: int | float) -> None:
        if self._preview is None:
            raise ValueError("preview playback is not configured")
        self._preview.set_speed(rate)

    def cancel_preview(self) -> None:
        """Cancel pending preview playback without touching guest state."""
        if self._preview is not None:
            self._preview.pause()
            self._preview.discard_pending_events()
            self._preview_cancelled = True

    def poll_preview(self) -> tuple[ScenarioEvent, ...]:
        """Poll preview controller and return emitted events; never reads guest.

        Preview remains local unless an explicit ``forwarder`` was supplied to
        this adapter; only then are emitted synthetic events forwarded one by
        one through it. Local ``preview_state`` is always updated first.
        """
        if self._preview is None or self._preview_cancelled:
            return ()
        emitted = self._preview.poll()
        for event in emitted:
            self.preview_state = event.state
            if self._on_preview is not None:
                self._on_preview(event)
            if self._forwarder is not None:
                from sdk.vehicle_input import VehicleInput

                frame = VehicleInput(
                    event.t_ms,
                    int(bool(event.state.ignition)),
                    event.state.speed_kmh,
                    event.state.rpm,
                )
                self.forwarded_responses.append(self._forwarder.send(frame))
        return emitted

    def send_guest(self, key: str) -> State:
        """Send one supported serial key to the separate guest transport."""
        if not self.guest_connected or self._guest is None:
            raise GuestDisconnected("guest transport disconnected")
        validate_serial_key(key)
        if key == "quit":
            self.disconnect_guest()
            raise GuestDisconnected("guest closed without a state reply")
        self._guest.send(key)
        state = self._guest.next_state()
        self.guest_state = state
        return state

    def disconnect_guest(self) -> None:
        """Close the guest transport once without changing preview state."""
        if self._guest is not None:
            transport = self._guest
            self._guest = None
            transport.close()
        self._guest_disconnected = True

    def cancel_guest(self) -> None:
        """Cancel guest interaction by closing the transport; preview unaffected."""
        self.disconnect_guest()


class PreviewUiController:
    """Single-timer preview polling controller driven by Tk/fake ``after``.

    The controller only talks to ``PanelAdapter`` preview methods; it never
    sends guest keys or changes guest state. ``_ensure_timer`` guarantees at
    most one pending scheduler callback, and ``close`` cancels it on window
    close.
    """

    def __init__(
        self,
        adapter: PanelAdapter,
        scheduler,
        on_update: Callable[[], None],
        *,
        interval_ms: int = 50,
    ) -> None:
        if isinstance(interval_ms, bool) or not isinstance(interval_ms, int) or interval_ms < 1:
            raise ValueError("interval_ms must be a positive integer")
        self.adapter = adapter
        self.scheduler = scheduler
        self.on_update = on_update
        self.interval_ms = interval_ms
        self._timer_id = None
        self._closed = False

    @property
    def timer_pending(self) -> bool:
        return self._timer_id is not None

    @property
    def closed(self) -> bool:
        return self._closed

    def _cancel_timer(self) -> None:
        if self._timer_id is not None:
            timer_id = self._timer_id
            self._timer_id = None
            self.scheduler.after_cancel(timer_id)

    def _ensure_timer(self) -> None:
        if self._closed or self._timer_id is not None:
            return
        if not self.adapter.preview_configured or not self.adapter.preview_playing:
            return
        self._timer_id = self.scheduler.after(self.interval_ms, self._tick)

    def _tick(self) -> None:
        self._timer_id = None
        if self._closed:
            return
        if self.adapter.preview_configured and self.adapter.preview_playing:
            self.adapter.poll_preview()
        self.on_update()
        if self.adapter.preview_configured and self.adapter.preview_playing:
            self._ensure_timer()

    def play(self) -> None:
        if self._closed or not self.adapter.preview_configured:
            return
        self.adapter.preview_play()
        self.adapter.poll_preview()
        self.on_update()
        self._ensure_timer()

    def pause(self) -> None:
        if self._closed or not self.adapter.preview_configured:
            return
        self.adapter.preview_pause()
        self.adapter.poll_preview()
        self._cancel_timer()
        self.on_update()

    def restart(self) -> None:
        if self._closed or not self.adapter.preview_configured:
            return
        self.adapter.preview_restart()
        self.on_update()
        if self.adapter.preview_playing:
            self._ensure_timer()
        else:
            self._cancel_timer()

    def seek(self, t_ms: int) -> None:
        if self._closed or not self.adapter.preview_configured:
            return
        self.adapter.preview_seek(int(t_ms))
        self.on_update()
        if self.adapter.preview_playing:
            self._ensure_timer()
        else:
            self._cancel_timer()

    def set_rate(self, rate: int | float) -> None:
        if self._closed or not self.adapter.preview_configured:
            return
        self.adapter.preview_set_speed(rate)
        self.adapter.poll_preview()
        self.on_update()
        if self.adapter.preview_playing:
            self._ensure_timer()
        else:
            self._cancel_timer()

    def cancel(self) -> None:
        """Cancel pending preview playback and its timer without closing UI."""
        self._cancel_timer()
        if self.adapter.preview_configured:
            self.adapter.cancel_preview()
        self.on_update()

    def close(self) -> None:
        """Window-close path: cancel timer/playback once and stop callbacks."""
        if self._closed:
            return
        self._closed = True
        self._cancel_timer()
        if self.adapter.preview_configured:
            self.adapter.cancel_preview()
        self.on_update()


def check():
    guest = Guest()
    try:
        s = guest.next_state()
        print("\n".join(guest.log))
        boot = next(row for row in guest.log if row.startswith("BOOT ")).split()
        assert boot[1] == "armv7l" and boot[3] == "2" and 900000 < int(boot[4]) <= 1048576
        assert "GLIBC 2.36" in guest.log
        assert s == State(0, 0, 0, 0, 5, 1, 0, 800, 0)
        def exercise(keys, **expected):
            for key in keys.split():
                guest.send(key)
                state = guest.next_state(5)
            print(keys, state)
            assert all(getattr(state, k) == v for k, v in expected.items())

        exercise("enter enter", page=1, play=0)
        exercise("back right right enter enter", phone=1)
        exercise("back left left enter enter right", volume=6, play=1)
        exercise("tick tick", position=2)
        exercise("enter tick", play=0, position=2)
        exercise("left " * 7, volume=0)
        exercise("right " * 11, volume=10)
        exercise("enter tick", play=1, position=3)
        exercise("back right right enter enter", phone=0, play=0, position=0)
        exercise("back right right right enter enter", speed=30, rpm=1800)
        exercise("power right enter", ignition=0, menu=0, page=0, speed=0, rpm=0)
        exercise("power left", ignition=1, menu=6, rpm=800)
    finally:
        guest.close()


def display(smoke=False, scenario_events=(), preview_smoke=False):
    if preview_smoke and not scenario_events:
        raise ValueError("--preview-smoke requires a scenario")
    import tkinter as tk
    from emulator.id4 import render
    root = tk.Tk()
    root.title("EntryNavLab   /   ARM Linux")
    root.resizable(False, False)
    def ensure_visible():
        if not root.winfo_viewable():
            root.withdraw()
            root.overrideredirect(True)
            root.geometry(f"{CANVAS_WIDTH}x{WINDOW_HEIGHT}+30+30")
            root.deiconify()
            root.bind("<Control-q>", lambda event: on_close())
            tk.Button(root, text="×", command=on_close, relief="flat",
                      bg="#24272e", fg="white").place(x=763, y=4, width=32, height=28)

    root.after(1000, ensure_visible)
    c = tk.Canvas(root, width=CANVAS_WIDTH, height=CANVAS_HEIGHT, bg="#0b141f", highlightthickness=0)
    c.pack()
    root.geometry(f"{CANVAS_WIDTH}x{WINDOW_HEIGHT}")
    root.configure(bg="#101115")
    preview_clock = lambda: int(time.monotonic() * 1000)
    adapter = (
        PanelAdapter(preview_events=scenario_events, clock=preview_clock)
        if scenario_events
        else PanelAdapter()
    )
    strip = tk.Frame(root, bg="#16202b", height=PREVIEW_STRIP_HEIGHT)
    strip.place(x=0, y=PREVIEW_STRIP_Y, width=CANVAS_WIDTH, height=PREVIEW_STRIP_HEIGHT)
    strip_labels = {}
    for key, x, width in (
        ("title", 12, 170),
        ("ignition", 184, 145),
        ("speed", 334, 150),
        ("rpm", 488, 145),
        ("position", 636, 156),
    ):
        strip_label = tk.Label(
            strip, text="", anchor="w", bg="#16202b", fg="#d8e9f7",
            font=("DejaVu Sans", -13, "bold" if key == "title" else "normal"),
        )
        strip_label.place(x=x, y=5, width=width, height=20)
        strip_labels[key] = strip_label

    def update_preview_strip():
        values = format_preview_strip(
            adapter.preview_state,
            adapter.preview_now_ms,
            configured=adapter.preview_configured,
        )
        for key, strip_label in strip_labels.items():
            strip_label.config(text=values[key])

    update_preview_strip()
    preview_ui = PreviewUiController(adapter, root, update_preview_strip, interval_ms=50)

    def on_close():
        preview_ui.close()
        root.quit()

    controls = tk.Frame(root, bg="#101115", height=PREVIEW_CONTROLS_HEIGHT)
    controls.place(x=0, y=PREVIEW_CONTROLS_Y, width=CANVAS_WIDTH, height=PREVIEW_CONTROLS_HEIGHT)
    preview_enabled = adapter.preview_configured
    control_state = "normal" if preview_enabled else "disabled"

    def preview_button(text, x, width, command):
        button = tk.Button(
            controls, text=text, command=command, state=control_state,
            font=("DejaVu Sans", -14), fg="#edf6ff", bg="#24272e",
            activebackground="#bb230e", relief="flat", borderwidth=0,
        )
        button.place(x=x, y=2, width=width, height=28)
        return button

    preview_buttons = {
        "play": preview_button("Play", 12, 64, preview_ui.play),
        "pause": preview_button("Pause", 82, 64, preview_ui.pause),
        "restart": preview_button("Restart", 152, 76, preview_ui.restart),
    }
    max_preview_t = max((event.t_ms for event in scenario_events), default=0)
    seek_scale = tk.Scale(
        controls, from_=0, to=max_preview_t, orient="horizontal", resolution=1,
        showvalue=True, state=control_state, bg="#24272e", fg="#edf6ff",
        troughcolor="#16202b", highlightthickness=0, font=("DejaVu Sans", -11),
    )
    seek_scale.place(x=236, y=1, width=270, height=30)
    seek_scale.set(0)
    seek_scale.configure(command=lambda value: preview_ui.seek(int(float(value))))
    rate_buttons = {}
    for x, rate, text in (
        (520, 0.5, "0.5x"),
        (570, 1, "1x"),
        (620, 2, "2x"),
        (670, 4, "4x"),
    ):
        rate_buttons[text] = preview_button(
            text, x, 44, lambda r=rate: preview_ui.set_rate(r)
        )
    guest = Guest()
    current = None
    pending = True
    ready = queue.Queue()
    smoke_steps = iter(["right", "right", "enter", "enter", "back", "left", "left", "enter", "enter"])
    passed = False
    preview_passed = False
    preview_failed = None
    preview_started = False

    def receive():
        try:
            ready.put(guest.next_state())
        except Exception as exc:
            ready.put(exc)

    def send(key):
        nonlocal pending
        if not pending and current is not None:
            pending = True
            guest.send(key)
            threading.Thread(target=receive, daemon=True).start()

    def label(x, y, value, size=15, color="#eaf3fb", bold=False):
        c.create_text(x, y, text=value, anchor="w", fill=color,
                      font=("DejaVu Sans", -round(size*1.25), "bold" if bold else "normal"))

    def draw(s):
        c.delete("all")
        image = render(s)
        c.frame = tk.PhotoImage(data=b"P6\n800 480\n255\n" + image.tobytes(), format="PPM")
        c.create_image(0, 0, image=c.frame, anchor="nw")

    buttons = {}
    for i, (key, name) in enumerate((("left", "← Links"), ("enter", "Drücken"),
                                     ("right", "Rechts →"), ("back", "Zurück"),
                                     ("power", "Zündung"))):
        button = tk.Button(root, text=name, font=("DejaVu Sans", -18),
                           fg="#edf6ff", bg="#24272e", activebackground="#bb230e",
                           relief="flat", borderwidth=0, command=lambda k=key: send(k))
        button.place(x=20+154*i, y=BUTTON_ROW_Y, width=144, height=50)
        buttons[key] = button

    def click(key):
        button = buttons[key]
        if button.winfo_viewable():
            button.event_generate("<Enter>", x=50, y=30)
            button.event_generate("<ButtonPress-1>", x=50, y=30)
            button.event_generate("<ButtonRelease-1>", x=50, y=30)
        else:
            print("Window not mapped", flush=True)
            root.quit()

    def preview_smoke_labels():
        return {
            key: strip_labels[key].cget("text")
            for key in ("title", "ignition", "speed", "rpm", "position")
        }

    def preview_smoke_fail(message):
        nonlocal preview_failed
        if preview_failed is None:
            preview_failed = message
            print("PREVIEW-SMOKE error=" + message, flush=True)
            on_close()

    def preview_smoke_wait_manual(guest_before, paused_labels, paused_state, attempts):
        nonlocal preview_passed
        if preview_failed is not None:
            return
        if current != guest_before:
            try:
                assert current == State(6, 0, 0, 0, 5, 1, 0, 800, 0), current
                assert adapter.preview_state == paused_state, adapter.preview_state
                assert preview_smoke_labels() == paused_labels, preview_smoke_labels()
                print(
                    "PREVIEW-SMOKE manual-guest=ok state="
                    + " ".join(str(value) for value in current),
                    flush=True,
                )
            except AssertionError as exc:
                preview_smoke_fail(str(exc))
                return
            preview_smoke_step3()
            return
        if attempts >= 100:
            preview_smoke_fail("manual guest state did not change")
            return
        root.after(
            50,
            lambda: preview_smoke_wait_manual(
                guest_before, paused_labels, paused_state, attempts + 1
            ),
        )

    def preview_smoke_step4():
        nonlocal preview_passed
        if preview_failed is not None:
            return
        try:
            labels = preview_smoke_labels()
            assert labels["ignition"] == "Ignition: ON", labels
            assert labels["speed"] == "Speed: 50 km/h", labels
            assert labels["rpm"] == "RPM: 2400 rpm", labels
            millis = int(labels["position"].split()[1])
            assert millis >= 1000, labels
            assert adapter.preview_state == VehicleState(True, 50, 2400)
            assert current == State(6, 0, 0, 0, 5, 1, 0, 800, 0), current
            print("PREVIEW-SMOKE rate2x=ok labels=" + repr(labels), flush=True)
            preview_passed = True
            print("PREVIEW-SMOKE passed", flush=True)
            on_close()
        except (AssertionError, ValueError) as exc:
            preview_smoke_fail(str(exc))

    def preview_smoke_step3():
        nonlocal preview_passed
        if preview_failed is not None:
            return
        try:
            guest_snapshot = current
            preview_buttons["restart"].invoke()
            labels = preview_smoke_labels()
            assert labels["ignition"] == "Ignition: --", labels
            assert labels["speed"] == "Speed: -- km/h", labels
            assert labels["rpm"] == "RPM: -- rpm", labels
            assert labels["position"] == "Timeline: 0 ms", labels
            assert current == guest_snapshot
            seek_scale.set(1000)
            root.update_idletasks()  # Tk dispatches Scale commands at idle.
            labels = preview_smoke_labels()
            assert labels["ignition"] == "Ignition: ON", labels
            assert labels["speed"] == "Speed: 50 km/h", labels
            assert labels["rpm"] == "RPM: 2400 rpm", labels
            assert labels["position"] == "Timeline: 1000 ms", labels
            assert adapter.preview_state == VehicleState(True, 50, 2400)
            assert current == guest_snapshot
            print("PREVIEW-SMOKE restart-seek=ok labels=" + repr(labels), flush=True)
            preview_buttons["restart"].invoke()
            rate_buttons["2x"].invoke()
            assert adapter._preview.rate == 2
            preview_buttons["play"].invoke()
            labels = preview_smoke_labels()
            assert labels["ignition"] == "Ignition: OFF", labels
            assert labels["speed"] == "Speed: 0 km/h", labels
            assert labels["rpm"] == "RPM: 0 rpm", labels
            assert labels["position"] == "Timeline: 0 ms", labels
            assert current == guest_snapshot
            root.after(550, preview_smoke_step4)
        except (AssertionError, ValueError) as exc:
            preview_smoke_fail(str(exc))

    def preview_smoke_step2():
        nonlocal preview_started
        if preview_failed is not None:
            return
        try:
            labels = preview_smoke_labels()
            assert labels["ignition"] == "Ignition: ON", labels
            assert labels["speed"] == "Speed: 20 km/h", labels
            assert labels["rpm"] == "RPM: 1400 rpm", labels
            assert int(labels["position"].split()[1]) >= 500, labels
            assert current == State(0, 0, 0, 0, 5, 1, 0, 800, 0), current
            print("PREVIEW-SMOKE timeline=ok labels=" + repr(labels), flush=True)
            preview_buttons["pause"].invoke()
            assert not adapter.preview_playing
            assert not preview_ui.timer_pending
            paused_labels = preview_smoke_labels()
            paused_state = adapter.preview_state
            guest_before = current
            buttons["left"].invoke()
            preview_smoke_wait_manual(
                guest_before, paused_labels, paused_state, 0
            )
        except (AssertionError, ValueError) as exc:
            preview_smoke_fail(str(exc))

    def preview_smoke_start():
        nonlocal preview_started
        if preview_failed is not None or preview_passed:
            return
        if current is None:
            root.after(50, preview_smoke_start)
            return
        preview_started = True
        try:
            initial_guest = State(0, 0, 0, 0, 5, 1, 0, 800, 0)
            assert current == initial_guest, current
            labels = preview_smoke_labels()
            assert labels["title"] == "SYNTHETIC PREVIEW", labels
            assert labels["ignition"] == "Ignition: --", labels
            assert labels["speed"] == "Speed: -- km/h", labels
            assert labels["rpm"] == "RPM: -- rpm", labels
            assert labels["position"] == "Timeline: 0 ms", labels
            print("PREVIEW-SMOKE initial=ok labels=" + repr(labels), flush=True)
            preview_buttons["play"].invoke()
            changed = preview_smoke_labels()
            assert changed["ignition"] == "Ignition: OFF", changed
            assert changed["speed"] == "Speed: 0 km/h", changed
            assert changed["rpm"] == "RPM: 0 rpm", changed
            assert changed["position"] == "Timeline: 0 ms", changed
            assert changed != labels
            assert current == initial_guest
            print("PREVIEW-SMOKE play=ok labels=" + repr(changed), flush=True)
            root.after(650, preview_smoke_step2)
        except (AssertionError, ValueError) as exc:
            preview_smoke_fail(str(exc))

    def preview_smoke_timeout():
        if not preview_passed and preview_failed is None:
            preview_smoke_fail("timeout")

    def poll():
        nonlocal current, pending, passed
        update_preview_strip()
        if not ready.empty():
            result = ready.get()
            if isinstance(result, Exception):
                print(result, file=sys.stderr)
                c.delete("all")
                label(40, 210, "Gast nicht erreichbar. Startprotokoll im Terminal prüfen.", 17)
                if preview_smoke:
                    preview_smoke_fail("guest unavailable: " + str(result))
                elif smoke:
                    root.quit()
                return
            current, pending = result, False
            draw(current)
            if smoke:
                print("GUI", current, flush=True)
                for item in c.find_all():
                    x0, y0, x1, y1 = c.bbox(item)
                    if x0 < 0 or y0 < 0 or x1 > 800 or y1 > 480:
                        print("Out of bounds", item, c.bbox(item))
                        root.quit()
                        return
                key = next(smoke_steps, None)
                if key:
                    root.after(100, lambda: click(key))
                else:
                    passed = current.play == 1 and current.phone == 1
                    root.after(200, root.quit)
        root.after(25, poll)

    for event, key in (("Left","left"),("Right","right"),("Return","enter"),
                       ("Escape","back"),("p","power")):
        root.bind("<" + event + ">", lambda event, k=key: send(k))
    root.bind("<Button-4>", lambda event: send("left"))
    root.bind("<Button-5>", lambda event: send("right"))
    label(45, 240, "ARM Linux startet …", 22)
    root.protocol("WM_DELETE_WINDOW", on_close)
    threading.Thread(target=receive, daemon=True).start()
    def clock():
        if current and current.play and not smoke:
            send("tick")
        root.after(1000, clock)

    root.after(1000, clock)
    root.after(25, poll)
    if preview_smoke:
        root.after(50, preview_smoke_start)
        root.after(PREVIEW_SMOKE_TIMEOUT_MS, preview_smoke_timeout)
    if smoke:
        root.after(25000, root.quit)
    try:
        root.mainloop()
    finally:
        preview_ui.close()
        guest.close()
        root.destroy()
    if smoke and not passed:
        raise RuntimeError("Display interaction failed")
    if preview_smoke and (not preview_passed or preview_failed is not None):
        raise RuntimeError(
            "Preview smoke failed or timed out"
            + (f": {preview_failed}" if preview_failed else "")
        )


def _usage() -> str:
    return (
        "Usage: python3 emulator/panel.py [--check | --smoke | "
        "--preview-smoke] [--scenario PATH]\n"
        "  --preview-smoke requires --scenario PATH (Tk display required)"
    )


def main(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    if "--help" in arguments:
        print(_usage())
        return 0
    check_mode = "--check" in arguments
    smoke_mode = "--smoke" in arguments
    preview_smoke_mode = "--preview-smoke" in arguments
    scenario_value = None
    remaining = []
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument == "--scenario":
            if index + 1 >= len(arguments):
                print("error: --scenario requires a PATH", file=sys.stderr)
                return 2
            if scenario_value is not None:
                print("error: --scenario may be given only once", file=sys.stderr)
                return 2
            scenario_value = arguments[index + 1]
            index += 2
            continue
        if argument.startswith("--scenario="):
            if scenario_value is not None:
                print("error: --scenario may be given only once", file=sys.stderr)
                return 2
            scenario_value = argument.split("=", 1)[1]
            index += 1
            continue
        if argument in ("--check", "--smoke", "--preview-smoke"):
            index += 1
            continue
        remaining.append(argument)
        index += 1
    if remaining:
        print(f"error: unsupported argument(s): {' '.join(remaining)}", file=sys.stderr)
        return 2
    if preview_smoke_mode and (check_mode or smoke_mode):
        print(
            "error: --preview-smoke cannot be combined with --check or --smoke",
            file=sys.stderr,
        )
        return 2
    if preview_smoke_mode and scenario_value is None:
        print("error: --preview-smoke requires --scenario PATH", file=sys.stderr)
        return 2
    scenario_events = ()
    if scenario_value is not None:
        try:
            scenario_events = load_scenario_path(scenario_value)
        except ScenarioFileError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
    if check_mode:
        check()
        return 0
    display(smoke_mode, scenario_events, preview_smoke=preview_smoke_mode)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
