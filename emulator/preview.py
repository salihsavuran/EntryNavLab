"""Render deterministic, offline ID4 mod previews without running a guest."""
import argparse
from pathlib import Path

from id4 import MENU, render
from panel import State


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--slot", type=int, choices=range(1,8), default=1)
    parser.add_argument("--label")
    parser.add_argument("--guides", action="store_true")
    parser.add_argument("--page", action="store_true")
    parser.add_argument("--out", type=Path, default=Path(".lab/preview.png"))
    parser.add_argument("--icon", help="Imported icon SHA-256")
    parser.add_argument("--background", help="Imported 800x480 background SHA-256")
    args = parser.parse_args()
    assets = {}
    if args.icon or args.background:
        from resources import CACHE, load_asset
        if args.icon and args.slot == 7 and args.page:
            parser.error("The version page has a fixed navigation dial")
        if args.out == Path(".lab/preview.png"):
            args.out = CACHE / "preview.png"
        if not args.out.resolve().is_relative_to(CACHE.resolve()) or args.out.suffix != ".png":
            parser.error("Use a PNG output under reports/private/resources")
        assets = {k: load_asset(v) for k,v in (("icon",args.icon),("background",args.background)) if v}
    labels = list(MENU)
    if args.label:
        if args.page:
            parser.error("--label applies to the main menu only")
        labels[args.slot-1] = args.label
    state = State(args.slot-1, int(args.page), 1, 1, 5, 1, 30, 1800, 27)
    image = render(state, clock="17:56", labels=labels, guides=args.guides, **assets)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    image.save(args.out)


if __name__ == "__main__":
    main()
