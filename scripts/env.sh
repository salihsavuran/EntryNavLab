root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$root"
export PATH="$root/.lab/root/usr/bin:$PATH"
export LD_LIBRARY_PATH="$root/.lab/root/usr/lib64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
