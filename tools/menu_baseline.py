"""Offline cross-lab pixel and input checks. Never read a physical framebuffer."""
import argparse
import hashlib
import json
import tempfile

WIDTH, HEIGHT = 800, 480
ROW = WIDTH * 4


def xrgb(rgba: bytes, *, stride: int = ROW, filler: int = 0,
         bottom_up: bool = False) -> bytes:
    """Pack RGBA into little-endian XRGB8888. Output rows start at the top."""
    if len(rgba) != ROW * HEIGHT:
        raise ValueError("expected exactly one 800x480 RGBA frame")
    if type(stride) is not int or not ROW <= stride <= 16384 or stride % 4:
        raise ValueError("invalid destination stride")
    if type(filler) is not int or not 0 <= filler <= 255:
        raise ValueError("invalid X byte")
    out = bytearray(stride * HEIGHT)
    for y in range(HEIGHT):
        start = (HEIGHT - 1 - y if bottom_up else y) * ROW
        row = rgba[start:start + ROW]
        pos = y * stride
        for dst, src in enumerate((2, 1, 0)):
            out[pos + dst:pos + ROW:4] = row[src::4]
        out[pos + 3:pos + ROW:4] = bytes([filler]) * WIDTH
    return bytes(out)


def controller_step() -> list[int]:
    from emulator.panel import Guest
    guest = Guest()
    try:
        before = guest.next_state()
        guest.send("right")
        after = guest.next_state(5)
        if before.menu != 0 or before.page != 0 or after != before._replace(menu=1):
            raise RuntimeError(f"unexpected synthetic step: {before} -> {after}")
        return [before.menu, after.menu]
    finally:
        guest.close()


def pixel_check() -> list[str]:
    from tools.display_arm import run_display_validation
    with tempfile.TemporaryDirectory() as work:
        result = run_display_validation(work, include_records=True)
    if result["status"] != "passed" or len(result["records"]) != 3:
        raise RuntimeError(result.get("error_code") or "invalid ARM frame count")
    hashes = []
    for record in result["records"]:
        frame = xrgb(record.pixels)
        for offset, expected in enumerate((2, 1, 0)):
            if frame[offset::4] != record.pixels[expected::4]:
                raise RuntimeError("pixel channel mismatch")
        if any(frame[3::4]):
            raise RuntimeError("nonzero X channel")
        hashes.append(hashlib.sha256(frame).hexdigest())
    if len(set(hashes)) != 3:
        raise RuntimeError("expected three distinct frames")
    return hashes


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", action="store_true", help="run both synthetic QEMU checks")
    args = parser.parse_args()
    evidence = {
        "stock_hmi": "not_run", "physical_hardware": "not_run",
        "target": ["Multimedia", "Radio"], "synthetic": "not_run",
        "layout_assumption": "800x480 top-left BGRX stride=3200 X=0",
    }
    if args.arm:
        evidence.update(xrgb_sha256=pixel_check(), menu_indices=controller_step(),
                        synthetic="passed")
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    main()
