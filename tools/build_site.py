"""Render site/*.md into deployable HTML at /tmp/yamin-site.

The pages are the public site at yamin.io (home, /privacy, /terms, /support).
front/ serves join.yamin.io, not these pages. This script does not publish
anything. Copying the output onto the host that serves yamin.io is a separate
step and needs approval.

Logo, favicon, and apple-touch icon are the iOS app icon (white sparkle on
#101C38), downscaled from the asset catalog PNG.
"""

from __future__ import annotations

import re
import struct
import zlib
from pathlib import Path

import markdown

SITE = Path(__file__).resolve().parents[1] / "site"
ICON = Path(__file__).resolve().parents[1] / (
    "ios/JarvisApp/JarvisApp/Assets.xcassets/AppIcon.appiconset/AppIcon-1024.png"
)
OUT = Path("/tmp/yamin-site")

PAGES = (
    ("index.md", "index.html", "Yamin — AI assistant for real-estate teams"),
    ("privacy.md", "privacy.html", "Privacy policy — Yamin"),
    ("terms.md", "terms.html", "Terms of service — Yamin"),
    ("support.md", "support.html", "Support — Yamin"),
)

INTERNAL = {
    "index.md": "/",
    "privacy.md": "/privacy",
    "terms.md": "/terms",
    "support.md": "/support",
}

NAV = (
    ("/", "Home"),
    ("/privacy", "Privacy"),
    ("/terms", "Terms"),
    ("/support", "Support"),
)

LIMITED_USE = (
    "Yamin's use and transfer to any other app of information received from "
    "Google APIs will adhere to the Google API Services User Data Policy, "
    "including the Limited Use requirements"
)

LEFTOVER_LINK = re.compile(r"\[([^\]]+)\]\(([^)]+)\)")
INTERNAL_HREF = re.compile(
    r'href="(' + "|".join(re.escape(name) for name in INTERNAL) + r')"'
)

CSS = """\
:root {
  --navy: #101C38;
  --ink: #172033;
  --muted: #4c5870;
  --line: #e3e6ee;
  --paper: #f4f6f8;
  --card: #ffffff;
  --link: #1a3f86;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--paper);
  color: var(--ink);
  font: 17px/1.55 "Segoe UI", ui-sans-serif, system-ui, -apple-system, sans-serif;
}
a { color: var(--link); }
header {
  background: var(--navy);
  color: #fff;
}
.bar {
  max-width: 880px;
  margin: 0 auto;
  padding: 16px 20px;
  display: flex;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
}
.brand {
  display: flex;
  align-items: center;
  gap: 12px;
  color: #fff;
  text-decoration: none;
  font-weight: 650;
  font-size: 20px;
  letter-spacing: 0.01em;
}
.brand img {
  width: 40px;
  height: 40px;
  border-radius: 8px;
  display: block;
}
nav { margin-left: auto; display: flex; gap: 18px; }
nav a {
  color: #fff;
  text-decoration: none;
  font-size: 15px;
  font-weight: 600;
}
nav a[aria-current="page"] { text-decoration: underline; text-underline-offset: 4px; }
main {
  max-width: 880px;
  margin: 0 auto;
  padding: 28px 20px 48px;
}
article {
  background: var(--card);
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 28px 28px 12px;
}
h1 { font-size: 32px; line-height: 1.2; margin: 0 0 16px; color: var(--navy); }
h2 { font-size: 22px; margin: 28px 0 8px; color: var(--navy); }
h3 { font-size: 18px; margin: 22px 0 6px; }
p, li { color: var(--ink); }
.muted, header + main p.lede { color: var(--muted); }
table { border-collapse: collapse; width: 100%; margin: 12px 0 20px; font-size: 15px; }
th, td { border: 1px solid var(--line); text-align: left; padding: 8px 10px; vertical-align: top; }
th { background: #eef2f7; color: var(--navy); }
footer {
  border-top: 1px solid var(--line);
  background: #fff;
}
.foot {
  max-width: 880px;
  margin: 0 auto;
  padding: 20px;
  display: flex;
  flex-wrap: wrap;
  gap: 12px 20px;
  align-items: center;
  color: var(--muted);
  font-size: 14px;
}
.foot a { font-weight: 600; }
@media (max-width: 640px) {
  nav { margin-left: 0; width: 100%; }
  article { padding: 20px 16px 8px; }
  h1 { font-size: 28px; }
}
"""

TEMPLATE = """\
<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="theme-color" content="#101C38">
<link rel="icon" href="/favicon.ico" sizes="any">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<style>
{css}</style>
</head>
<body>
<header>
  <div class="bar">
    <a class="brand" href="/"><img src="/logo.png" width="40" height="40" alt="">Yamin</a>
    <nav aria-label="Site">
      {nav}
    </nav>
  </div>
</header>
<main>
<article>
{body}
</article>
</main>
<footer>
  <div class="foot">
    <span>34 DEV, LLC</span>
    <a href="mailto:support@yamin.io">support@yamin.io</a>
    <a href="/privacy">Privacy</a>
    <a href="/terms">Terms</a>
    <a href="/support">Support</a>
  </div>
</footer>
</body>
</html>
"""


def leftover_to_anchor(html: str) -> str:
    return LEFTOVER_LINK.sub(r'<a href="\2">\1</a>', html)


def rewrite_internal(html: str) -> str:
    return INTERNAL_HREF.sub(lambda m: f'href="{INTERNAL[m.group(1)]}"', html)


def nav_html(current: str) -> str:
    parts = []
    for href, label in NAV:
        if href == current:
            parts.append(f'<a href="{href}" aria-current="page">{label}</a>')
        else:
            parts.append(f'<a href="{href}">{label}</a>')
    return "\n      ".join(parts)


def render(source: str, title: str, current: str) -> str:
    body = markdown.markdown(source, extensions=["tables"])
    body = leftover_to_anchor(body)
    body = rewrite_internal(body)
    return TEMPLATE.format(css=CSS, title=title, nav=nav_html(current), body=body)


def _paeth(a: int, b: int, c: int) -> int:
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    if pb <= pc:
        return b
    return c


def read_rgb_png(path: Path) -> tuple[int, int, list[bytes]]:
    """Decode a non-interlaced 8-bit RGB PNG. The iOS icon is that format."""
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise SystemExit(f"{path} is not a PNG")
    pos = 8
    width = height = 0
    idat = b""
    while pos + 8 <= len(data):
        n = struct.unpack(">I", data[pos:pos + 4])[0]
        tag = data[pos + 4:pos + 8]
        chunk = data[pos + 8:pos + 8 + n]
        pos += 12 + n
        if tag == b"IHDR":
            width, height, depth, color, _comp, _filt, interlace = struct.unpack(">IIBBBBB", chunk[:13])
            if (depth, color, interlace) != (8, 2, 0):
                raise SystemExit(f"{path} is not 8-bit RGB, non-interlaced")
        elif tag == b"IDAT":
            idat += chunk
        elif tag == b"IEND":
            break
    raw = zlib.decompress(idat)
    stride = width * 3
    rows: list[bytes] = []
    i = 0
    prev = bytearray(stride)
    for _y in range(height):
        filt = raw[i]
        i += 1
        row = bytearray(raw[i:i + stride])
        i += stride
        if filt == 1:
            for x in range(stride):
                left = row[x - 3] if x >= 3 else 0
                row[x] = (row[x] + left) & 255
        elif filt == 2:
            for x in range(stride):
                row[x] = (row[x] + prev[x]) & 255
        elif filt == 3:
            for x in range(stride):
                left = row[x - 3] if x >= 3 else 0
                row[x] = (row[x] + ((left + prev[x]) // 2)) & 255
        elif filt == 4:
            for x in range(stride):
                left = row[x - 3] if x >= 3 else 0
                up_left = prev[x - 3] if x >= 3 else 0
                row[x] = (row[x] + _paeth(left, prev[x], up_left)) & 255
        elif filt != 0:
            raise SystemExit(f"unsupported PNG filter {filt}")
        prev = row
        rows.append(bytes(row))
    return width, height, rows


def _box(rows: list[bytes], width: int, size: int) -> list[bytes]:
    """Average blocks. width and height are equal, and size divides neither
    requirement: any positive size works."""
    height = len(rows)
    out = []
    for y in range(size):
        y0 = y * height // size
        y1 = max(y0 + 1, (y + 1) * height // size)
        row = bytearray()
        for x in range(size):
            x0 = x * width // size
            x1 = max(x0 + 1, (x + 1) * width // size)
            acc = [0, 0, 0]
            n = 0
            for yy in range(y0, y1):
                src = rows[yy]
                for xx in range(x0, x1):
                    i = xx * 3
                    acc[0] += src[i]
                    acc[1] += src[i + 1]
                    acc[2] += src[i + 2]
                    n += 1
            row.extend(c // n for c in acc)
        out.append(bytes(row))
    return out


def _png(size: int, rows: list[bytes]) -> bytes:
    raw = b"".join(b"\x00" + row for row in rows)
    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)

    def chunk(tag: bytes, payload: bytes) -> bytes:
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(
            ">I", zlib.crc32(tag + payload) & 0xFFFFFFFF
        )

    return b"".join([
        b"\x89PNG\r\n\x1a\n",
        chunk(b"IHDR", ihdr),
        chunk(b"IDAT", zlib.compress(raw, 9)),
        chunk(b"IEND", b""),
    ])


def _ico(images: list[tuple[int, bytes]]) -> bytes:
    """ICO whose images are PNGs. Widths must be 1..256; 256 is stored as 0."""
    count = len(images)
    header = struct.pack("<HHH", 0, 1, count)
    entries = b""
    blobs = b""
    offset = 6 + 16 * count
    for size, png in images:
        dim = 0 if size == 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(png), offset)
        blobs += png
        offset += len(png)
    return header + entries + blobs


def write_icons(dest: Path) -> None:
    if not ICON.is_file():
        raise SystemExit(f"iOS app icon is missing: {ICON}")
    width, _height, rows = read_rgb_png(ICON)
    corner = rows[0][:3]
    if corner != bytes((16, 28, 56)):
        raise SystemExit(f"app icon corner is {tuple(corner)}, expected navy #101C38")
    sizes = {"logo.png": 512, "apple-touch-icon.png": 180}
    pngs = {}
    for name, size in sizes.items():
        pngs[name] = _png(size, _box(rows, width, size))
        (dest / name).write_bytes(pngs[name])
    ico_sizes = (16, 32, 48)
    ico = _ico([(s, _png(s, _box(rows, width, s))) for s in ico_sizes])
    (dest / "favicon.ico").write_bytes(ico)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    # Committed next to the markdown so the repo holds the files yamin.io
    # serves, regenerated from the iOS icon on every build.
    write_icons(SITE)
    write_icons(OUT)
    for src_name, dest_name, title in PAGES:
        current = INTERNAL[src_name]
        html = render((SITE / src_name).read_text(encoding="utf-8"), title, current)
        if 'href="/privacy"' not in html or 'href="/terms"' not in html or 'href="/support"' not in html:
            raise SystemExit(f"{dest_name} is missing a Privacy, Terms, or Support link")
        if 'src="/logo.png"' not in html or 'href="/favicon.ico"' not in html:
            raise SystemExit(f"{dest_name} is missing the logo or favicon")
        if "support@yamin.io" not in html:
            raise SystemExit(f"{dest_name} is missing the support address")
        if "ShowingSmart" in html:
            raise SystemExit(f"{dest_name} still describes ShowingSmart")
        (OUT / dest_name).write_text(html, encoding="utf-8")
        print(f"{dest_name}: {html.count('<a href')} links")
    privacy = (OUT / "privacy.html").read_text(encoding="utf-8")
    visible = re.sub(r"<[^>]+>", "", privacy)
    if LIMITED_USE not in visible:
        raise SystemExit("privacy page is missing the Limited Use sentence")
    if "https://developers.google.com/terms/api-services-user-data-policy" not in privacy:
        raise SystemExit("privacy page is missing the Limited Use link")
    if "Fernet" not in privacy:
        raise SystemExit("privacy page does not say how tokens are encrypted")
    print(f"icons: logo.png apple-touch-icon.png favicon.ico in {OUT}")


if __name__ == "__main__":
    main()
