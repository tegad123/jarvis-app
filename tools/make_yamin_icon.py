#!/usr/bin/env python3
"""Draw the Yamin app icon: a dark navy square and a light four-point sparkle.

The mark matches the Google OAuth consent screen: one navy field, one white
sparkle, no words, no rounded corners (iOS masks the icon), no alpha.
App Store Connect refuses a 1024 icon that carries transparency.

Run from the repo root:

    python3 tools/make_yamin_icon.py

It writes ios/JarvisApp/JarvisApp/Assets.xcassets/AppIcon.appiconset/AppIcon-1024.png
and checks the file it wrote: 1024 by 1024, RGB, no alpha, no tRNS chunk.
"""

from __future__ import annotations

import struct
import zlib
from pathlib import Path

SIZE = 1024
NAVY = (16, 28, 56)       # #101C38, the same navy as the light-mode accent
LIGHT = (255, 255, 255)
# Main sparkle, then a smaller one up and to the right.
STARS = (
    (512, 532, 318, 34),
    (742, 286, 78, 11),
)

OUT = Path(__file__).resolve().parents[1] / (
    "ios/JarvisApp/JarvisApp/Assets.xcassets/AppIcon.appiconset/AppIcon-1024.png"
)


def _in_diamond(x: float, y: float, cx: float, cy: float, long: float, short: float) -> bool:
    return abs(x - cx) / long + abs(y - cy) / short <= 1


def _in_star(x: float, y: float, cx: float, cy: float, long: float, short: float) -> bool:
    # A four-point sparkle is the union of a horizontal diamond and a vertical one.
    return (
        _in_diamond(x, y, cx, cy, long, short)
        or _in_diamond(x, y, cx, cy, short, long)
    )


def _coverage(px: int, py: int) -> float:
    """How much of this pixel sits inside a sparkle. 4x4 samples, so the
    edge is a hard step of a quarter pixel and not a blur."""
    hit = 0
    for sy in range(4):
        y = py + (sy + 0.5) / 4
        for sx in range(4):
            x = px + (sx + 0.5) / 4
            if any(_in_star(x, y, *star) for star in STARS):
                hit += 1
    return hit / 16


def _pixels() -> bytes:
    rows = []
    for py in range(SIZE):
        row = bytearray([0])  # filter type None
        for px in range(SIZE):
            cover = _coverage(px, py)
            if cover <= 0:
                row.extend(NAVY)
            elif cover >= 1:
                row.extend(LIGHT)
            else:
                row.extend(
                    round(NAVY[i] * (1 - cover) + LIGHT[i] * cover) for i in range(3)
                )
        rows.append(bytes(row))
    return b"".join(rows)


def _chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def _png(raw: bytes) -> bytes:
    ihdr = struct.pack(">IIBBBBB", SIZE, SIZE, 8, 2, 0, 0, 0)
    return b"".join([
        b"\x89PNG\r\n\x1a\n",
        _chunk(b"IHDR", ihdr),
        _chunk(b"IDAT", zlib.compress(raw, 9)),
        _chunk(b"IEND", b""),
    ])


def _check(data: bytes) -> None:
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise SystemExit("not a png")
    if data[12:16] != b"IHDR":
        raise SystemExit("missing IHDR")
    width, height, depth, color = struct.unpack(">IIBB", data[16:26])
    if (width, height, depth, color) != (SIZE, SIZE, 8, 2):
        raise SystemExit(f"want {SIZE}x{SIZE} RGB 8-bit, got {width}x{height} depth {depth} color {color}")
    if b"tRNS" in data:
        raise SystemExit("png carries a tRNS chunk")
    # Colour type 2 has no alpha channel. 4 and 6 would.
    print(f"wrote {OUT} ({len(data)} bytes, {width}x{height}, color type {color}, no alpha)")


def main() -> None:
    data = _png(_pixels())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_bytes(data)
    _check(data)


if __name__ == "__main__":
    main()
