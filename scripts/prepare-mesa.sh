#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p .lab
if [[ -d .lab/mesa/root ]]; then
    LC_ALL=C sort -k2 .lab/mesa/packages.lock | cmp scripts/mesa.lock -
    echo "Existing Mesa tree. Run bash scripts/check-mesa.sh to verify rendering."
    exit 0
fi
stage=$(mktemp -d .lab/mesa-stage.XXXXXXXX)
trap 'rm -rf "$stage"' EXIT
cp scripts/mesa.lock "$stage/"
podman run --rm -v "$PWD/$stage:/out:Z" docker.io/library/debian@sha256:89752e4ca018819124905ecbc6990f385c0e2aab3b7cf7ccb104d7ad3fc5ab5b sh -ec '
dpkg --add-architecture armhf
apt-get -o APT::Update::Error-Mode=any update
apt-get -y --download-only --no-install-recommends install libegl-dev:armhf libgles-dev:armhf libegl-mesa0:armhf libgl1-mesa-dri:armhf libc6-dev:armhf
cd /var/cache/apt/archives
sha256sum -c /out/mesa.lock
while read -r hash file; do dpkg-deb -x "$file" /out/root; done < /out/mesa.lock'
mv "$stage/mesa.lock" "$stage/packages.lock"
mv -T "$stage" .lab/mesa
