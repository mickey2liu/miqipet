#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = ["pillow>=10"]
# ///
"""Makes build/AppIcon.ico for the Windows build (MiqiPet.spec's EXE icon) from assets/app-icon-1024.png.

    uv run tools/win_icon.py            -> build/AppIcon.ico
    uv run tools/win_icon.py --out x.ico

No rsvg-convert on the Windows runner, so the small sizes are downscaled from the 1024 px PNG instead
of being rendered from app-icon-small.svg as the macOS .icns is (assets/README.md). Runs anywhere
Pillow runs; tools/release_win.py calls it.
"""

import argparse
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "assets" / "app-icon-1024.png"
SIZES = [16, 24, 32, 48, 64, 128, 256]   # what Explorer, the taskbar and the title bar ask for


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=ROOT / "build" / "AppIcon.ico")
    args = ap.parse_args()
    image = Image.open(SOURCE).convert("RGBA")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    frames = [image.resize((n, n), Image.LANCZOS) for n in SIZES]
    frames[-1].save(args.out, format="ICO", sizes=[(n, n) for n in SIZES], append_images=frames[:-1])
    print(f"{args.out} ({args.out.stat().st_size:,} bytes, sizes {', '.join(map(str, SIZES))})")


if __name__ == "__main__":
    main()
