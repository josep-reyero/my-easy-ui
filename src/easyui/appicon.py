"""Home-screen and app icons: easy-ui's mark on the project's colour, as a PNG, in pure Python.

The mark is the three rising bars of ``web/assets/icon.svg``, drawn as plain
rectangles on whole-pixel edges in white on a full-bleed square of the
project's accent. Phones round the corners themselves, so the square has
none. With no curves there is nothing to smooth: every row holds at most two
colours, and the same inputs always give the same bytes.

When white is too faint on the square (contrast under 3:1), the mark is drawn
in ``ink`` instead (easy-ui's dark text colour unless the caller gives the
theme's own). A maskable icon (Android crops it to a circle or another shape)
keeps the mark inside the central safe zone: the circle of 80 % of the width.

The PNG is 8-bit RGB, written with ``zlib`` and ``binascii.crc32``. A 512 px
icon takes a few milliseconds; a 1024 px one (the native app's icon) a few more.

Public API
----------
``DEFAULT_ACCENT`` (easy-ui's blue), ``DEFAULT_INK`` (easy-ui's dark text colour), ``WHITE``,
``MIN_CONTRAST`` (3.0), ``MIN_SIZE``, ``MAX_SIZE``, ``MASKABLE_SCALE`` (0.8).
``render_png(size, *, accent, background=None, maskable=False, ink=None) -> bytes``
    ``size`` px square; ``background`` is the square's colour when it should differ from the accent;
    colours are ``#rgb`` or ``#rrggbb``. Raises ``ValueError`` for a size or colour it cannot draw.
``hex_colour(colour, what) -> str``   ``#rrggbb`` in lower case; ``ValueError`` naming ``what`` otherwise.
``mark_colour(fill, ink=None) -> str``   white, or ``ink`` when white is under 3:1 on ``fill``.
``mark_boxes(size, *, maskable=False) -> list[(x0, y0, x1, y1)]``   the three bars in pixels (end exclusive).
"""

from __future__ import annotations

import binascii
import re
import struct
import zlib

from easyui.theme import contrast

DEFAULT_ACCENT = "#3d6fb6"
DEFAULT_INK = "#1a212b"
WHITE = "#ffffff"
MIN_CONTRAST = 3.0
MIN_SIZE = 16
MAX_SIZE = 2048
MASKABLE_SCALE = 0.8

_HEX_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})\Z")
_GRID = 32  # icon.svg's viewBox
# The bars of icon.svg (strokes 3 wide with round caps, centred at x = 9, 16, 23, from y = 22 up to 17, 10 and 14),
# as the rectangles their caps fill: (x0, y0, x1, y1) in the 32-unit grid. The mark is centred on (16, 16).
_BARS = ((7.5, 15.5, 10.5, 23.5), (14.5, 8.5, 17.5, 23.5), (21.5, 12.5, 24.5, 23.5))
_PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def hex_colour(colour: str, what: str) -> str:
    if not isinstance(colour, str) or not _HEX_RE.match(colour):
        raise ValueError(f"{what} {str(colour)[:40]!r} is not a colour written as # and three or six hex digits.")
    h = colour[1:].lower()
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return "#" + h


def _rgb_bytes(colour: str) -> bytes:
    return bytes.fromhex(colour[1:])


def mark_colour(fill: str, ink: str | None = None) -> str:
    """White, or ``ink`` (easy-ui's dark text colour by default) when white reads at under 3:1 on ``fill``."""
    fill = hex_colour(fill, "The icon colour")
    if contrast(WHITE, fill) >= MIN_CONTRAST:
        return WHITE
    return hex_colour(ink, "The mark colour") if ink is not None else DEFAULT_INK


def _check_size(size: int) -> int:
    if isinstance(size, bool) or not isinstance(size, int) or not MIN_SIZE <= size <= MAX_SIZE:
        raise ValueError(f"An icon is {MIN_SIZE} to {MAX_SIZE} px square, not {size!r}.")
    return size


def mark_boxes(size: int, *, maskable: bool = False) -> list[tuple[int, int, int, int]]:
    """The three bars in whole pixels, ``(x0, y0, x1, y1)`` with the ends excluded."""
    _check_size(size)
    scale = MASKABLE_SCALE if maskable else 1.0
    centre = _GRID / 2

    def px(v: float) -> int:
        return int(round((centre + (v - centre) * scale) * size / _GRID))

    out = []
    for x0, y0, x1, y1 in _BARS:
        a, b, c, d = px(x0), px(y0), px(x1), px(y1)
        out.append((a, b, max(c, a + 1), max(d, b + 1)))
    return out


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", binascii.crc32(kind + data) & 0xFFFFFFFF)


def render_png(size: int, *, accent: str, background: str | None = None, maskable: bool = False,
               ink: str | None = None) -> bytes:
    """A ``size`` px square PNG: the mark on a full square of ``background`` (the accent unless given)."""
    _check_size(size)
    accent = hex_colour(accent, "The accent")
    fill = hex_colour(background, "The icon background") if background is not None else accent
    mark = mark_colour(fill, ink)
    bg_px, mark_px = _rgb_bytes(fill), _rgb_bytes(mark)
    boxes = mark_boxes(size, maskable=maskable)

    rows: dict[tuple[tuple[int, int], ...], bytes] = {}
    raw = bytearray()
    for y in range(size):
        spans = tuple((x0, x1) for x0, y0, x1, y1 in boxes if y0 <= y < y1)
        row = rows.get(spans)
        if row is None:
            line = bytearray(b"\x00")  # filter type 0 (none) for every row
            x = 0
            for x0, x1 in spans:
                line += bg_px * (x0 - x) + mark_px * (x1 - x0)
                x = x1
            line += bg_px * (size - x)
            row = rows[spans] = bytes(line)
        raw += row

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0)  # 8-bit RGB, no interlace
    return (_PNG_SIGNATURE + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", zlib.compress(bytes(raw), 9))
            + _chunk(b"IEND", b""))
