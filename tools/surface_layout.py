"""Reproduce coldos96's five-frame synthetic layout references, issue 4."""
import hashlib
from pathlib import Path
import sys
from tools.menu_baseline import xrgb, ROW, HEIGHT
from tools.surface_verify import split_capture, FRAME

EXPECTED = {
    (3200, False): "34c24effc74a983027529f17cf300312f5c9f02df03ae735bae7889c18363f4e",
    (3200, True): "17d790b5b85e860490faa60db95343bf3f98e057f6c1705d1c97101668956a2b",
    (3264, False): "2ebcf19ccd3547f3927ffc8f56b087380b2307c5a520047b664d43fd69ccfcb7",
    (3264, True): "ccf731c16eab4c70122a38413cc896abeeb8d2761515bf17941e4d0fb71cc0e7",
}
VISIBLE = "acaa25f99f968de40f0047e9826723baeeab39f4ca9ea04c38d9ca16df8a3723"


def compare(data: bytes) -> dict[str, str]:
    frames = split_capture(data)
    results = {}
    for (pitch, reverse), expected in EXPECTED.items():
        raw = hashlib.sha256()
        rgb = hashlib.sha256()
        for frame in frames:
            packed = xrgb(frame)
            rows = [packed[i:i + ROW] for i in range(0, FRAME, ROW)]
            if reverse:
                rows.reverse()
            pad = bytes([0xA5]) * (pitch - ROW)
            stored = b"".join(row + pad for row in rows)
            raw.update(stored)
            for y in range(HEIGHT):
                pos = (HEIGHT - 1 - y if reverse else y) * pitch
                row = stored[pos:pos + ROW]
                visible = bytearray(ROW // 4 * 3)
                for channel in range(3):
                    visible[channel::3] = row[2-channel::4]
                rgb.update(visible)
        label = f"{pitch} {'bottom-up' if reverse else 'top-down'}"
        if raw.hexdigest() != expected or rgb.hexdigest() != VISIBLE:
            raise ValueError(f"{label} mismatch: {raw.hexdigest()} {rgb.hexdigest()}")
        results[label] = raw.hexdigest()
    return results


if __name__ == "__main__":
    with Path(sys.argv[1]).open("rb") as stream:
        for name, digest in compare(stream.read(5 * FRAME + 1)).items():
            print(name, digest)
    print("visible RGB", VISIBLE)
