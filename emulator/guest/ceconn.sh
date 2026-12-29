# Synthetic serial commands only. No system bus, device, file or mount access.
kdz=empty sia=empty seq=0 history=
ceconn() {
    case "$1" in
        usb:history) echo "LAB HISTORY$history"; return ;;
        usb:Info_GetConnectedDevices) echo "LAB KDZ=$kdz SIA=$sia"; return ;;
        usb:KDZ:*) host=KDZ current=$kdz ;;
        usb:SIA:*) host=SIA current=$sia ;;
        *) echo "LAB ERROR unsupported"; return ;;
    esac
    op=${1#usb:*:}
    case "$op" in
        MSD|MTP|PTP|iAP|AOA|Serial)
            if [ "$current" != empty ]; then echo "LAB ERROR occupied"; return; fi
            next=$op ;;
        detach)
            if [ "$current" = empty ]; then echo "LAB ERROR absent"; return; fi
            next=empty ;;
        Info_GetDeviceInfo|Info_GetDeviceName)
            if [ "$current" = empty ]; then echo "LAB ERROR absent"; return; fi
            mount=none
            if [ "$current" = MSD ]; then mount="/media/mass-storage-$host,ro"; fi
            case "$op" in
                Info_GetDeviceName) echo "LAB synthetic-$host-$current" ;;
                *) echo "LAB $host class=$current mount=$mount" ;;
            esac
            return ;;
        Diag_USBHubTestStatus) echo "LAB SIMULATED $host occupied_by=$current test=unavailable"; return ;;
        *) echo "LAB ERROR unsupported"; return ;;
    esac
    if [ "$host" = KDZ ]; then kdz=$next; else sia=$next; fi
    seq=$((seq+1))
    if [ $((seq%33)) = 0 ]; then history=; fi
    history="$history $seq:$host:$op"
    echo "LAB DLT $seq $host $op"
}
