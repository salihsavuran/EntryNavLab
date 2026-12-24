#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
source /etc/os-release
[[ $ID == fedora && $VERSION_ID == 44 && $(uname -m) == x86_64 ]] || exit 2
if [[ ! -x .lab/venv/bin/python ]]; then uv venv .lab/venv; fi
uv pip install --python .lab/venv/bin/python --require-hashes -r requirements.txt
mkdir -p .lab/{rpms,root}
cd .lab/rpms
dnf -q --repo=fedora --repo=updates download --resolve --arch=x86_64 qemu-user-static-arm qemu-user-static-aarch64 qemu-system-arm-core qemu-img dtc clang lld
for f in *.rpm; do
 rpmkeys --checksig "$f"
 rpm2cpio "$f" | (cd ../root && cpio -idmu --quiet --no-absolute-filenames)
done
rpm -qp *.rpm | sort > ../versions
