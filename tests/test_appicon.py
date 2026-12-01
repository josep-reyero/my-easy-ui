"""easyui.appicon: the mark on the project's colour, as a valid, deterministic PNG drawn with rectangles only."""

from __future__ import annotations

import binascii
import math
import struct
import time
import zlib

import pytest

from easyui import appicon
from easyui.theme import contrast

SIGNATURE = b"\x89PNG\r\n\x1a\n"


def decode(png: bytes) -> tuple[int, int, list[list[tuple[int, int, int]]], list[bytes]]:
    """Width, height, pixel rows and chunk kinds of an 8-bit RGB PNG; asserts every chunk's CRC."""
    assert png[:8] == SIGNATURE
    pos, kinds, idat, ihdr = 8, [], b"", None
    while pos < len(png):
        (length,) = struct.unpack(">I", png[pos:pos + 4])
        kind = png[pos + 4:pos + 8]
        data = png[pos + 8:pos + 8 + length]
        (crc,) = struct.unpack(">I", png[pos + 8 + length:pos + 12 + length])
        assert crc == binascii.crc32(kind + data) & 0xFFFFFFFF, kind
        kinds.append(kind)
        if kind == b"IHDR":
            ihdr = data
        elif kind == b"IDAT":
            idat += data
        pos += 12 + length
    assert pos == len(png)
    width, height, depth, ctype, comp, filt, interlace = struct.unpack(">IIBBBBB", ihdr)
    assert (depth, ctype, comp, filt, interlace) == (8, 2, 0, 0, 0)
    raw = zlib.decompress(idat)
    stride = 1 + 3 * width
    assert len(raw) == stride * height
    rows = []
    for y in range(height):
        line = raw[y * stride:(y + 1) * stride]
        assert line[0] == 0
        rows.append([tuple(line[1 + 3 * x:4 + 3 * x]) for x in range(width)])
    return width, height, rows, kinds


def rgb(colour: str) -> tuple[int, int, int]:
    return tuple(bytes.fromhex(colour[1:]))  # type: ignore[return-value]


WHITE = (255, 255, 255)


@pytest.mark.parametrize("size", [180, 192, 512])
def test_valid_png_of_the_asked_size(size):
    png = appicon.render_png(size, accent="#2a7f62")
    width, height, rows, kinds = decode(png)
    assert (width, height) == (size, size)
    assert kinds == [b"IHDR", b"IDAT", b"IEND"]
    colours = {px for row in rows for px in row}
    assert colours == {rgb("#2a7f62"), WHITE}


def test_same_bytes_for_the_same_inputs():
    a = appicon.render_png(512, accent="#2a7f62", maskable=True)
    assert a == appicon.render_png(512, accent="#2A7F62", maskable=True)
    assert a != appicon.render_png(512, accent="#2a7f63", maskable=True)
    assert a != appicon.render_png(512, accent="#2a7f62")


def test_full_bleed_square_and_three_bars():
    _, _, rows, _ = decode(appicon.render_png(192, accent="#3d6fb6"))
    accent = rgb("#3d6fb6")
    for x, y in ((0, 0), (191, 0), (0, 191), (191, 191)):  # no rounded corners: phones round them
        assert rows[y][x] == accent
    boxes = appicon.mark_boxes(192)
    assert len(boxes) == 3
    for x0, y0, x1, y1 in boxes:
        assert rows[(y0 + y1) // 2][(x0 + x1) // 2] == WHITE
        assert rows[y0][x0] == WHITE and rows[y1 - 1][x1 - 1] == WHITE
        assert rows[y0 - 1][x0] == accent and rows[y0][x0 - 1] == accent
    # rising bars of one bottom line, ordered left to right, middle tallest
    assert len({b[3] for b in boxes}) == 1
    heights = [b[3] - b[1] for b in boxes]
    assert heights[1] > heights[2] > heights[0]
    assert boxes[0][2] < boxes[1][0] and boxes[1][2] < boxes[2][0]


def test_every_row_has_at_most_two_colours():
    _, _, rows, _ = decode(appicon.render_png(180, accent="#a8321f"))
    assert all(len(set(row)) <= 2 for row in rows)


def _mark_pixels(rows, background):
    return [(x, y) for y, row in enumerate(rows) for x, px in enumerate(row) if px != background]


def test_maskable_mark_inside_the_safe_zone_and_smaller():
    size = 512
    _, _, rows, _ = decode(appicon.render_png(size, accent="#2a7f62", maskable=True))
    marked = _mark_pixels(rows, rgb("#2a7f62"))
    assert marked
    centre, radius = size / 2, 0.4 * size
    for x, y in marked:
        for cx, cy in ((x, y), (x + 1, y), (x, y + 1), (x + 1, y + 1)):  # every corner of the pixel
            assert math.hypot(cx - centre, cy - centre) <= radius
    _, _, plain, _ = decode(appicon.render_png(size, accent="#2a7f62"))
    assert len(marked) < len(_mark_pixels(plain, rgb("#2a7f62")))


def test_mark_is_centred():
    for maskable in (False, True):
        boxes = appicon.mark_boxes(512, maskable=maskable)
        left, right = boxes[0][0], 512 - boxes[2][2]
        top, bottom = boxes[1][1], 512 - boxes[1][3]
        assert abs(left - right) <= 1 and abs(top - bottom) <= 1


def test_low_contrast_accent_draws_the_mark_in_dark_ink():
    pale = "#f2d64b"
    assert contrast("#ffffff", pale) < 3
    _, _, rows, _ = decode(appicon.render_png(192, accent=pale))
    assert {px for row in rows for px in row} == {rgb(pale), rgb(appicon.DEFAULT_INK)}
    _, _, rows, _ = decode(appicon.render_png(192, accent=pale, ink="#202020"))
    assert {px for row in rows for px in row} == {rgb(pale), rgb("#202020")}
    # a dark enough accent keeps white even when an ink is given
    _, _, rows, _ = decode(appicon.render_png(192, accent="#2a7f62", ink="#202020"))
    assert {px for row in rows for px in row} == {rgb("#2a7f62"), WHITE}


def test_mark_colour_threshold():
    assert appicon.mark_colour("#000000") == "#ffffff"
    assert appicon.mark_colour("#ffffff") == appicon.DEFAULT_INK
    assert appicon.mark_colour("#ffffff", "#123") == "#112233"


def test_background_replaces_the_square_colour():
    _, _, rows, _ = decode(appicon.render_png(180, accent="#2a7f62", background="#101820"))
    assert rows[0][0] == rgb("#101820")


def test_512_px_under_100_ms():
    appicon.render_png(512, accent="#2a7f62")  # warm imports
    best = min(_timed(lambda: appicon.render_png(512, accent="#2a7f62", maskable=m)) for m in (False, True, False))
    assert best < 0.1


def test_1024_px_for_the_native_app():
    width, height, _, _ = decode(appicon.render_png(1024, accent="#2a7f62"))
    assert (width, height) == (1024, 1024)


def _timed(fn) -> float:
    t = time.perf_counter()
    fn()
    return time.perf_counter() - t


@pytest.mark.parametrize("size", [0, 15, 4097, 2049, 512.0, True, "512", None])
def test_refuses_sizes_it_cannot_draw(size):
    with pytest.raises(ValueError):
        appicon.render_png(size, accent="#2a7f62")


@pytest.mark.parametrize("colour", ["2a7f62", "#2a7f6", "#gggggg", "red", "", None, "#2a7f62 "])
def test_refuses_colours_it_does_not_understand(colour):
    with pytest.raises(ValueError):
        appicon.render_png(180, accent=colour)
    with pytest.raises(ValueError):
        appicon.render_png(180, accent="#2a7f62", background=colour if colour is not None else 5)
