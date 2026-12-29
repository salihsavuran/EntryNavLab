# Synthetic scenario replay

Deterministic, offline replay of synthetic vehicle scenarios, controller
inputs and host playback controls. No QEMU, vehicle bus, CAN, network, vehicle
identifiers, original BMW binaries or original HMI assets are required.

## Scenario schema

`simulation.vehicle.scenario.parse_scenario(text)` accepts a non-empty JSON
array of objects with exactly these keys:

```json
[
  {"t_ms": 0, "ignition": false, "speed_kmh": 0, "rpm": 0},
  {"t_ms": 100, "ignition": true, "speed_kmh": 0, "rpm": 800},
  {"t_ms": 500, "ignition": true, "speed_kmh": 20, "rpm": 1400}
]
```

- `t_ms`, `speed_kmh`, `rpm`: non-negative integers; booleans are rejected.
- `ignition`: strict JSON boolean; integers/strings are rejected.
- Timestamps: strictly increasing (`t_ms > previous t_ms`).
- Missing/extra keys, duplicate JSON keys, non-object records, malformed JSON,
  empty arrays and non-array roots are rejected with `ValueError`; record
  errors include the zero-based record index.
- `parse_scenario` returns `tuple[ScenarioEvent, ...]` where
  `ScenarioEvent(t_ms, state)` stores the timestamp and existing
  `simulation.vehicle.model.State`.
- `replay_scenario(events)` returns `tuple[State, ...]` without sleeping or
  reading a clock. `sdk.host.replay` and `State` remain unchanged.

Included synthetic fixtures:

- `tests/fixtures/scenario_idle_acceleration_stop.json` (duration 3200 ms)
- `tests/fixtures/scenario_city.json` (12000 ms)
- `tests/fixtures/scenario_stop_and_go.json` (6000 ms)
- `tests/fixtures/scenario_stationary.json` (5000 ms)

## CLI (JSON Lines)

```sh
python3 -m simulation.vehicle.cli validate tests/fixtures/scenario_city.json
python3 -m simulation.vehicle.cli replay tests/fixtures/scenario_idle_acceleration_stop.json
```

`validate` emits one compact sorted-key JSON object per fixture:

```json
{"command":"validate","duration_ms":12000,"events":10,"final_state":{"ignition":true,"rpm":800,"speed_kmh":0},"path":"tests/fixtures/scenario_city.json","valid":true}
```

`replay` emits one JSON object per emitted event, for example the first line:

```json
{"ignition":false,"rpm":0,"speed_kmh":0,"t_ms":0}
```

Invalid paths/JSON/schema exit nonzero with an `error:` line on stderr and no
stdout. JSON Lines formatting is deterministic.

## Timeline and playback APIs

```python
from pathlib import Path
from simulation.vehicle.scenario import parse_scenario
from simulation.vehicle.timeline import Timeline
from simulation.vehicle.metrics import compute_metrics
from sdk.playback import PlaybackController

events = parse_scenario(Path("tests/fixtures/scenario_idle_acceleration_stop.json").read_text())
timeline = Timeline(events)
assert timeline.tick(0) == (events[0],)          # t=0 emitted once
assert timeline.tick(500) == events[1:3]
print(timeline.now_ms, timeline.paused, timeline.ended, timeline.current_state)
```

- `Timeline.tick(delta_ms)` advances integer milliseconds and emits each event
  once in order; large jumps emit all due events; repeated ticks emit nothing.
  `tick(0)` emits due t=0 events.
- `pause()/resume()/restart()` control playback; after the last event `ended`
  is true and `current_state` stays at the final state.
- `set_rate(rate)` accepts exactly `0.5`, `1`, `2`, `4` with exact fractional
  carry; split ticks equal one single tick; other rates raise `ValueError`.
- `seek(t_ms)` positions at absolute time, clearing fractional carry,
  preserving pause, returning the state at/before the position (`None` before
  first event). `step()` emits the next pending event (works while paused) or
  returns `None` at end.
- `compute_metrics(events)` returns `ScenarioMetrics(duration_ms,
  peak_speed_kmh, peak_rpm, distance_km)`. **Hold convention:** event state
  `i` is held over `[t_i, t_{i+1})`; the final event has zero hold duration.
  Duration is `t_last - t_first`; distance is the exact rational sum
  `speed_kmh * delta_ms / 3_600_000` converted to km.
- `PlaybackController(events, clock)` uses an injected callable returning
  integer milliseconds: `play`, `pause`, `resume`, `restart`, `seek`,
  `set_speed`, `poll`/`tick`. It never sleeps or uses the system wall clock;
  paused time is discarded and reaching the end stops playback.

## Timestamped SDK callbacks and recordings

```python
import importlib
from sdk.callbacks import replay_timestamped

render = importlib.import_module("mods.hello-world.main").render
rows = replay_timestamped(events, render)
assert rows[0].output == "Hello EntryNavLab | 0 km/h | 0 rpm"
```

`replay_timestamped(events, render, on_event=None)` returns
`list[TimedOutput(t_ms, state, output)]` and optionally calls
`on_event(t_ms, state, output)` per event. `sdk.host.replay` is unchanged.

`simulation.recording` provides versioned canonical JSON recordings:

```python
from simulation.recording import Recording, encode_recording, decode_recording

recording = Recording(vehicle=events)
data = encode_recording(recording)
assert decode_recording(data) == recording
assert encode_recording(decode_recording(data)) == data  # canonical bytes
```

Recording format v1 has exact top-level keys `version` (`1`), `vehicle`, and
`controller`; canonical bytes are compact sorted-key ASCII JSON without a
trailing newline. Unknown versions and invalid records are rejected.

## Controller events and stream merge

`simulation.controller.events` models synthetic controller inputs:

| Action | Value | Phase | State effect |
|---|---|---|---|
| `rotate` | `left` / `right` | none | selection wraps over `menu_items` |
| `select` | none | none | records `last_selected` |
| `back` | none | none | closes menu |
| `menu` | none | none | toggles `menu_open` |
| `volume` | `up` / `down` | none | volume bounded 0..10 |
| `track` | `next` / `prev` | none | track index bounded by `track_count` |
| `steering` | `volume_up`, `volume_down`, `track_next`, `track_prev` | `press`/`release` | press applies once and marks held; repeated press ignored; release clears held |

`order_controller_events` stable-sorts by timestamp preserving equal-time input
order. `merge_streams(vehicle=None, controller=None)` merges optional streams
deterministically: vehicle before controller on equal timestamps, controller
tie order stable; missing streams are empty.

`simulation.bus.SubscriberBus` is an in-memory topic bus (no sockets/CAN):
subscribers run in registration order, unsubscribe is idempotent, subscriber
`Exception`s are returned in `PublishReport.failures` and `failure_log` while
later subscribers still run.

## Optional panel/guest integration

### Two independent modes and response contract

`emulator/panel.py` separates two independent modes:

1. **Guest mode (ARM Linux state).** `Guest` starts
   `scripts/guest-run.sh` over pipes, writes one newline-terminated serial key
   (`left`, `right`, `enter`, `back`, `power`, `tick`, `quit`), and waits for
   a line starting with `STATE `. The nine integer fields are
   `menu page phone play volume ignition speed rpm position`. The guest
   `/init` runs `/bin/runtime` as the GLIBC boot probe, sources `services.sh`
   and `ceconn.sh`, prints the initial `STATE` line, then applies each key in
   `controller` and prints a new `STATE` line. `usb:...` commands are handled
   by `ceconn` and return `LAB ...` lines without a `STATE`; `quit` prints
   `HALT` and powers off without a `STATE`. Unsupported keys are not part of
   the serial contract.
2. **Preview mode (host synthetic state).** `PanelAdapter` owns a local
   `PlaybackController` over scenario events. `preview_play`,
   `preview_pause`, `preview_restart`, `preview_seek`, `preview_set_speed`,
   `poll_preview` and `cancel_preview` update only `preview_state`
   (`simulation.vehicle.model.State`) using an injected clock; no QEMU, Tk,
   serial I/O or guest state is required. `poll_preview` returns emitted
   `ScenarioEvent`s and calls the optional `on_preview` callback. `send_guest`,
   `disconnect_guest` and `cancel_guest` update only `guest_state`/transport;
   they never change preview playback or state. The two modes may run side by
   side without sharing fields.

**Responses:** Guest operations return `panel.State` or raise
`GuestDisconnected`/`UnsupportedGuestOperation`; guest disconnect closes the
transport once (preview remains usable). Preview operations return
`ScenarioEvent` tuples or `VehicleState | None` (for seek); restart clears any
stale `preview_state`; cancelled preview emits nothing until play/seek/restart
clears cancellation.

### Versioned lab-only vehicle input (VEH 1, guest stdin)

In addition to the manual keys and `usb:...` commands above, the synthetic
guest stdin stream reserves newline-terminated lines starting with `VEH ` for
a versioned lab-only vehicle input protocol. Manual and USB handling remain
unchanged.

- Exact frame: `VEH 1 <t_ms>,<ignition:0|1>,<speed_kmh>,<rpm>\n`; exact reset:
  `VEH 1 RESET\n`.
- Whole frame length is 1..64 bytes including the single trailing `\n`; ASCII
  decimal digits only, no `\r`, no extra spaces or fields, no shell syntax.
- Bounds (inclusive): `t_ms` 0..86,400,000, `ignition` 0 or 1, `speed_kmh`
  0..300, `rpm` 0..12,000. `ignition=0` requires `speed_kmh=0` and `rpm=0`.
- Accepted numeric frame: atomically updates only the guest vehicle fields
  `ignition`, `speed`, `rpm`; menu/page/phone/play/volume/position remain
  unchanged. The guest emits `VEH OK <t_ms> <ignition> <speed_kmh> <rpm>`
  followed by the usual `STATE <menu> <page> <phone> <play> <volume> <ignition>
  <speed> <rpm> <position>` line.
- Timestamp rule: the first accepted frame after boot/reset establishes
  `last_t_ms`; later accepted frames require strictly increasing `t_ms`.
  Rejected frames change neither state nor `last_t_ms`.
- Timestamp reset: `VEH 1 RESET\n` clears only `last_t_ms` (state unchanged)
  and emits `VEH OK RESET` followed by `STATE ...`. The existing manual
  `power` key keeps its original behavior and also clears `last_t_ms`, so the
  next frame may start at any valid timestamp; other manual keys do not clear
  it. Manual keys and `usb:...` lines remain accepted between vehicle frames.
- Explicit rejection: unsupported version, malformed/truncated/overlong line,
  out-of-range/overflow value, out-of-order timestamp or invalid
  `ignition=0` transition emits exactly `VEH ERROR <code>` with code
  `version`, `syntax`, `bounds`, `timestamp` or `transition`; no `STATE` is
  emitted and state/timestamp are unchanged. Rejected input is never passed to
  shell evaluation.
- Host helper: `sdk.vehicle_input` holds the constants, strict parser,
  `VehicleInputSession` (bounds/timestamp/reset model) and encoder/error
  formatters; guest parser integration is implemented in the following tasks.

### Opt-in live synthetic guest check (DS-34)

`scripts/check-replay.sh` is a separate opt-in live check for Codex to run
against the existing synthetic ARM guest only. It never rebuilds the guest and
does not mark the live run passed until actually executed successfully:

```sh
bash scripts/guest-build.sh   # Codex: rebuild synthetic guest after guest changes
bash scripts/check-replay.sh
```

Expected successful output (exact state transitions; guest artifacts are
verified unchanged by SHA-256):

```text
REPLAY initial=ok state=0 0 0 0 5 1 0 800 0
REPLAY frame1=ok state=0 0 0 0 5 1 30 1800 0
REPLAY frame2=ok state=0 0 0 0 5 0 0 0 0
REPLAY reject-timestamp=ok
REPLAY reject-state-preserved=ok state=0 0 0 0 5 0 0 0 0
REPLAY reject-bounds=ok
REPLAY reject-bounds-state-preserved=ok state=0 0 0 0 5 0 0 0 0
REPLAY reset=ok state=0 0 0 0 5 0 0 0 0
REPLAY after-reset-frame=ok state=0 0 0 0 5 1 0 900 0
REPLAY manual-enter=ok state=0 1 0 0 5 1 0 900 0
REPLAY manual-back=ok state=0 0 0 0 5 1 0 900 0
REPLAY manual-power-off=ok state=0 0 0 0 5 0 0 0 0
REPLAY manual-power-on=ok state=0 0 0 0 5 1 0 800 0
REPLAY manual-timestamp-reset=ok state=0 0 0 0 5 1 0 950 0
REPLAY manual-return=ok state=6 0 0 0 5 1 0 950 0
REPLAY live-guest=passed
```

This delivery did not mark that live run passed; the synthetic guest must be
rebuilt by Codex before executing the opt-in check.

### Opt-in Tk preview smoke (DS-35)

For Codex on a graphical Tk desktop with the rebuilt synthetic guest:

```sh
timeout 45s python3 emulator/panel.py \
  --scenario tests/fixtures/scenario_idle_acceleration_stop.json \
  --preview-smoke
```

The path drives real Tk controls (`Play`, `Pause`, `Restart`, seek scale and
`2x`, plus the manual `left` button), asserts the visible synthetic preview
strip labels change (e.g. `Ignition: OFF`, `Speed: 20 km/h`, `RPM: 1400 rpm`,
`Timeline: 1000 ms`, `Speed: 50 km/h`), and asserts the manual guest state
changes independently (`PREVIEW-SMOKE manual-guest=ok state=6 0 0 0 5 1 0 800
0`) while preview controls do not alter guest state. It has an internal
25,000 ms shutdown timeout (`PREVIEW_SMOKE_TIMEOUT_MS`) and closes the
preview timer/guest in `finally`. Expected success prefixes:

```text
PREVIEW-SMOKE initial=ok labels=...
PREVIEW-SMOKE play=ok labels=...
PREVIEW-SMOKE timeline=ok labels=...
PREVIEW-SMOKE manual-guest=ok state=6 0 0 0 5 1 0 800 0
PREVIEW-SMOKE restart-seek=ok labels=...
PREVIEW-SMOKE rate2x=ok labels=...
PREVIEW-SMOKE passed
```

**Actual vs unrun checks:** headless/fake-scheduler tests cover the preview
controller, labels, cancellation, timer uniqueness and guest independence; the
actual Tk preview-smoke run and live QEMU guest replay (`check-replay.sh`) were
**not run** in this delivery and are not marked passed. Codex must execute
them after rebuilding the synthetic guest.

**Historical integration gaps traced before DS-26–DS-35:** `display()` in
`emulator/panel.py` originally created only `Guest` and drew guest states; it
did not instantiate `PanelAdapter`, accept `--scenario`, show a synthetic
preview strip or bind preview controls. `Guest`/`init` did not ingest bounded
vehicle input frames and `runtime.c`'s optional `parse_vehicle_input()` was
compiled only as an unused parser symbol. DS-26–DS-35 close these gaps:
`display()` accepts `--scenario`, shows the synthetic preview strip and
play/pause/restart/seek/rate controls through `PreviewUiController`, and has
an opt-in `--preview-smoke` path; `/init` sources `serial_handler.sh` and
invokes `/bin/vehicle-input` (wrapper over the bounded parser) for `VEH 1`
frames while manual/USB paths remain unchanged; `GuestForwarder` provides
explicit opt-in one-in-flight forwarding and `scripts/check-replay.sh` is the
opt-in live check for Codex. Actual live QEMU/Tk smoke runs remain unrun here.

`PanelAdapter` keeps two distinct states: `guest_state`
(`panel.State` from a `GuestTransport`) and `preview_state`
(`simulation.vehicle.model.State` from `PlaybackController`). Preview methods
(`preview_play`, `preview_pause`, `preview_restart`, `preview_seek`,
`preview_set_speed`, `poll_preview`, `cancel_preview`) never alter guest state;
`send_guest`, `disconnect_guest`/`cancel_guest` never alter preview state.
Default `Guest`/`display`/`check` behavior is unchanged.

`emulator/guest/runtime.c` still provides the freestanding glibc version probe
at `_start`. It also defines the bounded native parser
`parse_vehicle_input(data, length, out)` for ASCII
`<t_ms>,<ignition:0|1>,<speed_kmh>,<rpm>\n`, max 64 bytes with bounds
`t_ms<=86400000`, `speed_kmh<=300`, `rpm<=12000`; malformed input returns
nonzero. `emulator/guest/vehicle_input_tool.c` wraps that parser in the
versioned `VEH 1` line helper compiled into the guest as `/bin/vehicle-input`;
`emulator/guest/serial_handler.sh` is invoked by `/init` and applies validated
vehicle frames atomically with explicit `VEH OK`/`VEH ERROR` responses.
Original guest artifacts are not modified by the host checks; QEMU rebuild and
live validation remain with Codex. The guest serial protocol still accepts
manual keys `left`, `right`, `enter`, `back`, `power`, `tick`, `quit` and
`usb:...` commands; `sdk.guest_transport` rejects unsupported manual
operations explicitly.

## Compatibility and verification

- Python standard library only; tested with system Python 3.14.
- Existing `simulation.vehicle.model.State`/`drive`, `sdk.host.replay`,
  `mods.hello-world.main`, default panel behavior and existing tests remain
  compatible. Existing synthetic fixtures are unchanged.
- No private inputs, firmware, `.lab` artifacts, network tools or QEMU runs are
  needed for these examples/tests.

```sh
python3 -m simulation.vehicle.cli validate tests/fixtures/scenario_city.json
python3 -m simulation.vehicle.cli replay tests/fixtures/scenario_idle_acceleration_stop.json
python3 -m mods.hello-world.main
python3 -m unittest discover -s tests -p 'test_scenario.py' -v
python3 -m unittest discover -s tests -p 'test_timeline.py' -v
```

## Limitations

- All scenarios/controller inputs are synthetic; no real vehicle, CAN, USB,
  audio, HMI or guest hardware behaviour is verified.
- Replay is deterministic state stepping, not real-time scheduling; there are
  no sleeps, threads or acceleration dynamics. Metrics use piecewise-constant
  hold integration, not a vehicle physics model.
- GUI/Tk display and QEMU guest images are not exercised by these tests; the
  panel adapter is headless/optional. `runtime.c`'s bounded parser is tested
  only in a native temporary build and is not yet connected to guest init.
- Performance measurement (10,000 events) is a single local sample, not a
  portable throughput guarantee.
