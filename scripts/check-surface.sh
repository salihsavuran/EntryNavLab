#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if (( $# > 1 )) || [[ $# == 1 && $1 != --arm ]]; then echo "Usage: $0 [--arm]" >&2; exit 2; fi
rev=1b9b997f829c0d7c357d66865480ce3e8e3ed9e3
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
git -C .lab/surface-upstream archive "$rev" | tar -xf - -C "$work"
cp emulator/surface/rgba_sink.c "$work/lab.c"
timeout 45 bwrap --unshare-all --die-with-parent --clearenv --setenv PATH /usr/bin  --ro-bind /usr /usr --symlink usr/bin /bin --symlink usr/lib /lib  --symlink usr/lib64 /lib64 --dev /dev --proc /proc --tmpfs /tmp  --bind "$work" /work --chdir /work /bin/bash -ec '
set -o pipefail
ulimit -f 20000
make CC="cc -fuse-ld=bfd"
cc -fuse-ld=bfd -std=c11 -Wall -Wextra -Werror -fPIC -shared -Iinclude lab.c -o build/lab.so
build/cp_testgen --frames 5 > input.rgba
for sink in cp_hash_plugin lab; do
 CP_HASH_OUT=manifest.txt build/cp_ilm_adapter --source - --width 800 --height 480  --backend external --adapter "build/$sink.so" --frames 5 <input.rgba > /dev/null 3>"$sink.rgba"
done
test "$(stat -c %s lab.rgba)" = 7680000
cmp input.rgba lab.rgba
head -c 1535999 input.rgba > short.rgba
if build/cp_ilm_adapter --source - --width 800 --height 480 --backend external --adapter build/lab.so --frames 1 <short.rgba 3>rejected.rgba > /dev/null 2>negative.log; then
    echo "truncated frame accepted" >&2
    exit 1
fi
grep -q "truncated/incomplete frame" negative.log
test ! -s rejected.rgba
echo "truncation rejected"
cat manifest.txt
grep -Fxq "frames=5 all_hash=99770828870d5d34" manifest.txt
'
timeout 30 python3 -m tools.surface_layout "$work/lab.rgba"
if [[ ${1:-} == --arm ]]; then
  timeout 120 .lab/venv/bin/python -m tools.surface_verify "$work/lab.rgba"
fi
