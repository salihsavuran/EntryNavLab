#!/usr/bin/env bash
# Opt-in live check against the pre-existing synthetic ARM guest only.
# This script does NOT rebuild the guest. Rebuild it first with
#   bash scripts/guest-build.sh
# after guest source changes, then run:
#   bash scripts/check-replay.sh
# It remains unrun/not-passed until Codex executes it.
set -euo pipefail

if [[ ${1:-} == --help ]]; then
    cat <<'EOF'
Usage: bash scripts/check-replay.sh

Opt-in live check for the existing synthetic ARM guest. Does not rebuild the
guest or mark the live run passed automatically. Requires a guest rebuilt from
the current emulator/guest/ sources (serial_handler.sh and /bin/vehicle-input).
Expected success lines are documented in docs/scenario-replay.md.
EOF
    exit 0
fi
if [[ $# -ne 0 ]]; then
    echo "error: check-replay.sh takes no arguments (use --help)" >&2
    exit 2
fi

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
source scripts/env.sh

guest_artifacts=(
    .lab/guest/kernel
    .lab/guest/board.dtb
    .lab/guest/initrd.gz
)
for artifact in "${guest_artifacts[@]}"; do
    if [[ ! -f "$artifact" ]]; then
        echo "check-replay: missing pre-existing guest artifact: $artifact" >&2
        echo "check-replay: build the synthetic guest first; this script never rebuilds it" >&2
        exit 1
    fi
done
guest_before="$(sha256sum "${guest_artifacts[@]}")"

timeout 120 python3 - <<'PY'
from emulator.panel import Guest, State as PanelState
from sdk.forwarding import GuestForwarder
from sdk.vehicle_input import VehicleInput


def fields(state):
    return tuple(state)


def show(state):
    return " ".join(str(value) for value in fields(state))


guest = Guest()
try:
    lines = []
    while True:
        line = guest.read_line(60)
        lines.append(line)
        if line.startswith("STATE "):
            initial = PanelState(*(int(part) for part in line.split()[1:]))
            break
    assert initial == PanelState(0, 0, 0, 0, 5, 1, 0, 800, 0), initial
    print(f"REPLAY initial=ok state={show(initial)}", flush=True)

    forwarder = GuestForwarder(guest, timeout_s=5.0)

    response = forwarder.send(VehicleInput(100, 1, 30, 1800))
    assert response.accepted and response.ack == "VEH OK 100 1 30 1800", response
    assert response.state_fields == (0, 0, 0, 0, 5, 1, 30, 1800, 0), response
    print(
        "REPLAY frame1=ok state=" + " ".join(map(str, response.state_fields)),
        flush=True,
    )

    response = forwarder.send(VehicleInput(200, 0, 0, 0))
    assert response.accepted and response.ack == "VEH OK 200 0 0 0", response
    assert response.state_fields == (0, 0, 0, 0, 5, 0, 0, 0, 0), response
    print(
        "REPLAY frame2=ok state=" + " ".join(map(str, response.state_fields)),
        flush=True,
    )

    response = forwarder.send(VehicleInput(150, 1, 20, 1400))
    assert not response.accepted, response
    assert response.error_code == "timestamp", response
    assert response.state_fields is None
    print("REPLAY reject-timestamp=ok", flush=True)

    guest.send("left")
    state = guest.next_state(5)
    assert state == PanelState(0, 0, 0, 0, 5, 0, 0, 0, 0), state
    print(f"REPLAY reject-state-preserved=ok state={show(state)}", flush=True)

    guest.write_line("VEH 1 300,1,301,0")
    malformed_line = guest.read_line(5)
    assert malformed_line == "VEH ERROR bounds", malformed_line
    print("REPLAY reject-bounds=ok", flush=True)
    guest.send("right")
    state = guest.next_state(5)
    assert state == PanelState(0, 0, 0, 0, 5, 0, 0, 0, 0), state
    print(
        f"REPLAY reject-bounds-state-preserved=ok state={show(state)}",
        flush=True,
    )

    response = forwarder.send_reset()
    assert response.accepted and response.ack == "VEH OK RESET", response
    assert response.state_fields == (0, 0, 0, 0, 5, 0, 0, 0, 0), response
    print(
        "REPLAY reset=ok state=" + " ".join(map(str, response.state_fields)),
        flush=True,
    )

    response = forwarder.send(VehicleInput(0, 1, 0, 900))
    assert response.accepted and response.ack == "VEH OK 0 1 0 900", response
    assert response.state_fields == (0, 0, 0, 0, 5, 1, 0, 900, 0), response
    print(
        "REPLAY after-reset-frame=ok state="
        + " ".join(map(str, response.state_fields)),
        flush=True,
    )

    guest.send("enter")
    state = guest.next_state(5)
    assert state == PanelState(0, 1, 0, 0, 5, 1, 0, 900, 0), state
    print(f"REPLAY manual-enter=ok state={show(state)}", flush=True)

    guest.send("back")
    state = guest.next_state(5)
    assert state == PanelState(0, 0, 0, 0, 5, 1, 0, 900, 0), state
    print(f"REPLAY manual-back=ok state={show(state)}", flush=True)

    guest.send("power")
    state = guest.next_state(5)
    assert state == PanelState(0, 0, 0, 0, 5, 0, 0, 0, 0), state
    print(f"REPLAY manual-power-off=ok state={show(state)}", flush=True)

    guest.send("power")
    state = guest.next_state(5)
    assert state == PanelState(0, 0, 0, 0, 5, 1, 0, 800, 0), state
    print(f"REPLAY manual-power-on=ok state={show(state)}", flush=True)

    response = forwarder.send(VehicleInput(0, 1, 0, 950))
    assert response.accepted and response.ack == "VEH OK 0 1 0 950", response
    assert response.state_fields == (0, 0, 0, 0, 5, 1, 0, 950, 0), response
    print(
        "REPLAY manual-timestamp-reset=ok state="
        + " ".join(map(str, response.state_fields)),
        flush=True,
    )

    guest.send("left")
    state = guest.next_state(5)
    assert state == PanelState(6, 0, 0, 0, 5, 1, 0, 950, 0), state
    print(f"REPLAY manual-return=ok state={show(state)}", flush=True)
    print("REPLAY live-guest=passed", flush=True)
finally:
    guest.close()
PY

guest_after="$(sha256sum "${guest_artifacts[@]}")"
if [[ "$guest_before" != "$guest_after" ]]; then
    echo "check-replay: pre-existing guest artifacts changed" >&2
    exit 1
fi
