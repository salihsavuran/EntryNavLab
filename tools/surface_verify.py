"""Verify the five-frame external sink capture on the local ARM Mesa probe."""
from pathlib import Path
import io
import sys
import tempfile

FRAME = 800 * 480 * 4


def split_capture(data: bytes) -> list[bytes]:
    if len(data) != 5 * FRAME:
        raise ValueError("expected exactly five packed RGBA frames")
    return [data[i:i + FRAME] for i in range(0, len(data), FRAME)]


def verify(path: Path) -> None:
    from tools.display_arm import build_video_probe, run_built_video_probe
    from tools.display_stream import DisplayStreamReader
    with path.open("rb") as stream:
        frames = split_capture(stream.read(5 * FRAME + 1))
    with tempfile.TemporaryDirectory() as work:
        probe = build_video_probe(Path(work) / "build")
        # Existing ARM probe accepts exactly three frames. Overlap frame 2.
        for start in (0, 2):
            batch = frames[start:start + 3]
            run = run_built_video_probe(probe, batch)
            if any(run[key] for key in ("returncode", "timed_out", "output_limit_exceeded", "stderr_limit_exceeded")):
                raise RuntimeError(f"ARM batch {start} failed: {run['stderr']}")
            records = DisplayStreamReader(io.BytesIO(run["stdout"])).iter_records()
            if [record.pixels for record in records] != batch:
                raise RuntimeError(f"ARM pixel mismatch in batch {start}")
            print(f"ARM validated frames {start}..{start + 2}")


if __name__ == "__main__":
    verify(Path(sys.argv[1]))
