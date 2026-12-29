# Serial protocol handler for the synthetic lab guest (POSIX sh / BusyBox).
# Manual keys and usb: commands keep their original behavior. VEH lines are
# parsed by the bounded /bin/vehicle-input helper and never interpreted as
# shell code.

vehicle_input_bin="${VEHICLE_INPUT_BIN:-/bin/vehicle-input}"
last_t_ms=""

init_serial_state() {
    position=0
    menu=0
    page=0
    phone=0
    play=0
    volume=5
    ignition=1
    speed=0
    rpm=800
    last_t_ms=""
}

state() {
    echo "STATE $menu $page $phone $play $volume $ignition $speed $rpm $position"
}

handle_vehicle_line() {
    veh_line=$1
    veh_result=$(printf '%s\n' "$veh_line" | "$vehicle_input_bin")
    veh_status=$?
    case "$veh_status" in
        0|1) ;;
        *) echo "VEH ERROR syntax"; return ;;
    esac
    case "$veh_result" in
        RESET)
            if [ "$veh_status" != 0 ]; then
                echo "VEH ERROR syntax"
                return
            fi
            last_t_ms=""
            echo "VEH OK RESET"
            state
            return
            ;;
        "FRAME "*)
            if [ "$veh_status" != 0 ]; then
                echo "VEH ERROR syntax"
                return
            fi
            if ! IFS=' ' read -r veh_tag veh_t_ms veh_ignition veh_speed_kmh veh_rpm <<EOF
$veh_result
EOF
            then
                echo "VEH ERROR syntax"
                return
            fi
            if [ "$veh_tag" != "FRAME" ]; then
                echo "VEH ERROR syntax"
                return
            fi
            for veh_value in "$veh_t_ms" "$veh_ignition" "$veh_speed_kmh" "$veh_rpm"; do
                case "$veh_value" in
                    ""|*[!0-9]*) echo "VEH ERROR syntax"; return ;;
                esac
            done
            if [ "$veh_t_ms" -gt 86400000 ] || [ "$veh_ignition" -gt 1 ] \
                || [ "$veh_speed_kmh" -gt 300 ] || [ "$veh_rpm" -gt 12000 ]; then
                echo "VEH ERROR bounds"
                return
            fi
            if [ "$veh_ignition" = 0 ] && { [ "$veh_speed_kmh" != 0 ] || [ "$veh_rpm" != 0 ]; }; then
                echo "VEH ERROR transition"
                return
            fi
            if [ -n "$last_t_ms" ] && [ "$veh_t_ms" -le "$last_t_ms" ]; then
                echo "VEH ERROR timestamp"
                return
            fi
            # All validation passed: apply only vehicle fields atomically.
            ignition=$veh_ignition
            speed=$veh_speed_kmh
            rpm=$veh_rpm
            last_t_ms=$veh_t_ms
            echo "VEH OK $veh_t_ms $veh_ignition $veh_speed_kmh $veh_rpm"
            state
            return
            ;;
        "ERROR "*)
            if [ "$veh_status" = 0 ]; then
                echo "VEH ERROR syntax"
                return
            fi
            veh_code=${veh_result#ERROR }
            case "$veh_code" in
                version|syntax|bounds|transition) ;;
                *) veh_code=syntax ;;
            esac
            echo "VEH ERROR $veh_code"
            return
            ;;
        *)
            echo "VEH ERROR syntax"
            return
            ;;
    esac
}

handle_serial_line() {
    key=$1
    case "$key" in
        usb:*)
            ceconn "$key"
            return
            ;;
        "VEH "*)
            handle_vehicle_line "$key"
            return
            ;;
    esac
    controller "$key"
    if [ "$key" = "power" ]; then
        last_t_ms=""
    fi
    state
}

serial_loop() {
    while IFS= read -r key; do
        if [ "$key" = "quit" ]; then
            echo "HALT"
            busybox poweroff -f
            while :; do busybox sleep 30; done
        fi
        handle_serial_line "$key"
    done
}
