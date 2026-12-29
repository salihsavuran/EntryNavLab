#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
result=$({ sleep 5; printf '%s\n' usb:KDZ:MSD usb:SIA:MTP usb:KDZ:Info_GetDeviceInfo usb:SIA:Info_GetDeviceInfo usb:KDZ:write usb:KDZ:detach usb:Info_GetConnectedDevices usb:history quit; } | timeout 30 bash scripts/guest-run.sh | tr -d '\r')
for line in 'LAB KDZ class=MSD mount=/media/mass-storage-KDZ,ro' 'LAB SIA class=MTP mount=none' 'LAB ERROR unsupported' 'LAB KDZ=empty SIA=MTP' 'LAB HISTORY 1:KDZ:MSD 2:SIA:MTP 3:KDZ:detach' HALT; do
    grep -Fx "$line" <<< "$result"
done
