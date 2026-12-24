# Synthetic headunit services for the lab serial protocol.
power_service() {
    ignition=$((1-ignition))
    speed=0
    rpm=$((800*ignition))
    phone=0
    play=0
    position=0
    page=0
    menu=0
}

media_service() {
    case "$1" in
        enter) if [ "$phone" = 1 ]; then play=$((1-play)); fi ;;
        left) if [ "$volume" -gt 0 ]; then volume=$((volume-1)); fi ;;
        right) if [ "$volume" -lt 10 ]; then volume=$((volume+1)); fi ;;
        tick) if [ "$play" = 1 ]; then position=$(((position+1)%180)); fi ;;
    esac
}

phone_service() {
    phone=$((1-phone))
    play=0
    position=0
}

vehicle_service() {
    speed=$((30-speed))
    rpm=$((800+speed*1000/30))
}

controller() {
    if [ "$1" = power ]; then power_service; return; fi
    [ "$ignition" = 1 ] || return 0
    case "$1" in
        tick) media_service tick ;;
        back) page=0 ;;
        left|right)
            if [ "$page" = 0 ]; then
                delta=1
                [ "$1" = left ] && delta=-1
                menu=$(((menu+delta+7)%7))
            elif [ "$menu" = 0 ]; then
                media_service "$1"
            fi ;;
        enter)
            if [ "$page" = 0 ]; then page=1
            elif [ "$menu" = 2 ]; then phone_service
            elif [ "$menu" = 0 ]; then media_service enter
            elif [ "$menu" = 5 ]; then vehicle_service
            fi ;;
    esac
}
