#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.9"
# dependencies = []
# ///
"""Renders the menu bar icons into assets/ from assets/menubar.svg (the MiqiPet fox-bot glyph).

    menubar.png / menubar@2x.png        black, used as a macOS template image (follows light/dark)
    menubar-waiting*.png, -error*.png   Amber Alert / Error Red tints shown while an agent waits
                                        for approval or has failed

The colours are from the brand palette: Amber Alert #FFB800 for waiting, Error Red #EF4444 for errors. The SVG is rendered once
per size in black with rsvg-convert (librsvg, `brew install librsvg`); the tints are made here by
rewriting the RGB of every pixel while keeping its alpha, so all six files share exactly the same
shape and the tints contain only their colour (cairo's premultiplied output would otherwise leave
rounded off-colours on the antialiased edges). 1x is 18x18 and 2x is 36x36, matching what
desktop_mac.py and desktop_tray.py load.
"""
import shutil
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path

ASSETS = Path(__file__).resolve().parents[1] / "assets"
SOURCE = ASSETS / "menubar.svg"
COLOURS = {"": (0x00, 0x00, 0x00), "-waiting": (0xFF, 0xB8, 0x00), "-error": (0xEF, 0x44, 0x44)}
SIZES = {"": 18, "@2x": 36}


def render(rsvg, size) -> bytes:
    """Rasterise the black source SVG at size x size and return the PNG bytes."""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "icon.png"
        subprocess.run([rsvg, "-w", str(size), "-h", str(size), str(SOURCE), "-o", str(out)], check=True)
        return out.read_bytes()


def alpha_of(png_bytes: bytes):
    """Decode an 8-bit RGBA, non-interlaced PNG and return (width, height, alpha rows)."""
    if png_bytes[:8] != b"\x89PNG\r\n\x1a\n":
        sys.exit("rsvg-convert did not produce a PNG")
    pos, width, height = 8, 0, 0
    idat = b""
    while pos < len(png_bytes):
        length, tag = struct.unpack(">I4s", png_bytes[pos:pos + 8])
        data = png_bytes[pos + 8:pos + 8 + length]
        if tag == b"IHDR":
            width, height, depth, colour, _, _, interlace = struct.unpack(">IIBBBBB", data)
            if (depth, colour, interlace) != (8, 6, 0):
                sys.exit(f"unexpected PNG layout from rsvg-convert: depth={depth} colour={colour} interlace={interlace}")
        elif tag == b"IDAT":
            idat += data
        pos += 12 + length
    raw = zlib.decompress(idat)
    stride = width * 4
    previous = bytearray(stride)
    rows = []
    for y in range(height):
        start = y * (stride + 1)
        kind, line = raw[start], bytearray(raw[start + 1:start + 1 + stride])
        for i in range(stride):
            a = line[i - 4] if i >= 4 else 0
            b = previous[i]
            c = previous[i - 4] if i >= 4 else 0
            if kind == 1:
                line[i] = (line[i] + a) & 0xFF
            elif kind == 2:
                line[i] = (line[i] + b) & 0xFF
            elif kind == 3:
                line[i] = (line[i] + (a + b) // 2) & 0xFF
            elif kind == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 0xFF
            elif kind != 0:
                sys.exit(f"unknown PNG filter {kind}")
        rows.append(bytes(line[3::4]))
        previous = line
    return width, height, rows


def png(width, height, rgba_rows) -> bytes:
    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    raw = b"".join(b"\0" + bytes(row) for row in rgba_rows)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def tinted(width, height, alpha_rows, colour) -> bytes:
    """Flat colour everywhere, with the rendered glyph's alpha."""
    rows = []
    for alpha in alpha_rows:
        row = bytearray()
        for a in alpha:
            row += bytes(colour) + bytes([a]) if a else b"\0\0\0\0"
        rows.append(row)
    return png(width, height, rows)


def main():
    rsvg = shutil.which("rsvg-convert")
    if rsvg is None:
        sys.exit("rsvg-convert not found: install librsvg first (`brew install librsvg`), then rerun.")
    if not SOURCE.is_file():
        sys.exit(f"missing {SOURCE}")
    ASSETS.mkdir(parents=True, exist_ok=True)
    for scale, size in SIZES.items():
        width, height, alpha = alpha_of(render(rsvg, size))
        for suffix, colour in COLOURS.items():
            (ASSETS / f"menubar{suffix}{scale}.png").write_bytes(tinted(width, height, alpha, colour))
    print("wrote", ", ".join(sorted(p.name for p in ASSETS.glob("menubar*.png"))))


if __name__ == "__main__":
    main()
