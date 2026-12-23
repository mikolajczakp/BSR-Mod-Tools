"""Minimap of a generated track: the picture (three sizes), the per size map parameters and the checkpoint dots of `<track>.bin`.

How the game places a car arrow on the minimap (`Minimap::Draw` 0x41B480 and the constructor 0x41B0xx, read from the exe):

    size S, M, L    images 256 x 128, 512 x 256, 512 x 256 pixels, drawn at their native size; origin = bottom left corner, y up
    scale           s = image width / extent width  and  image height / extent height   (pixels per metre; the extent is the
                    Vec2 of that size at `Race+0xC94 + 8 * size`, in the .bin at 0x384 + 8 * size)
    arrow centre    x = off_x - s * X - 1          y = off_y - s * Y - 2     (X, Y: position of the car in metres;
                    off = the Vec2 of that size, in the .bin at 0x350 + 8 * size)

So the picture is the plan view turned by 180 degrees: east is on the left and north is down. The original real80 values
confirm it: extent (62, 31) for the 62 m wide track and offsets (128, 46) = (w / 2 + s * Xc, h / 2 + s * Yc) with the track centre
(Xc, Yc) = (0, -4.5). The red checkpoint dots of gates 2 .. N are ints (x, y) in the same units at `.bin + 0x3A0 + 0x100 * size + 8 * (gate - 1)`;
the stock dots are placed by hand, here they are computed from the gate centres (dot = centre - 3, the way the HUD code in
this mod draws rings around dots).

Not yet verified in the game: the exact centre convention (a few pixels) and which of the .bin fields the loader copies where.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from pathlib import Path

import bsr_fsp
from bsr_crypto import xor_transform

Vec2 = tuple[float, float]

SIZES = {"S": (256, 128), "M": (512, 256), "L": (512, 256)}
OFFSET_FIELD = {"S": 0x350, "M": 0x358, "L": 0x360}
EXTENT_FIELD = {"S": 0x384, "M": 0x38C, "L": 0x394}
DOT_TABLE = {"S": 0x3A0, "M": 0x4A0, "L": 0x5A0}
SUPERSAMPLE = 2
# Where the originals keep the track inside the picture (columns x0..x1, rows y0..y1 as decoded; real80, mach, baanbreker, evmc:
# `EXPERIMENTS\minimap_bbox.py`): the HUD puts the left and top of the large pictures off the screen, so a centred track is cut.
TARGET = {"S": (6.0, 8.0, 250.0, 120.0), "M": (166.0, 10.0, 506.0, 162.0), "L": (142.0, 12.0, 506.0, 175.0)}


@dataclass
class MapSpec:
    tag: str
    w: int
    h: int
    scale: float
    off_x: float
    off_y: float

    @property
    def extent(self) -> Vec2:
        return self.w / self.scale, self.h / self.scale

    def centre_hud(self, x: float, y: float) -> Vec2:
        """Arrow centre for a world point, in HUD units from the bottom left corner of the picture (y up)."""
        return self.off_x - self.scale * x - 1.0, self.off_y - self.scale * y - 2.0

    def pixel(self, x: float, y: float) -> Vec2:
        """The same point as a pixel (column, row) of the picture as `bsr_fsp` decodes it. The HUD counts y upwards from the
        bottom of the picture and the stock pictures confirm that the row number of the decoded picture is that same height
        (real80 L: the track fills columns 137..511 and rows 9..179 where the formula gives 138..512 and 8..171), so the
        picture is stored upside down and `cy` is used directly."""
        return self.centre_hud(x, y)


def plan(points: list[Vec2], pad: float = 0.0) -> dict[str, MapSpec]:
    """Fit the bounding box of `points` (plus `pad` metres) into every picture size, centred."""
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    bw = max(xs) - min(xs) + 2 * pad
    bh = max(ys) - min(ys) + 2 * pad
    xc, yc = (max(xs) + min(xs)) / 2, (max(ys) + min(ys)) / 2
    specs = {}
    for tag, (w, h) in SIZES.items():
        x0, y0, x1, y1 = TARGET[tag]
        s = min((x1 - x0) / bw, (y1 - y0) / bh)
        tx, ty = (x0 + x1) / 2, (y0 + y1) / 2                       # centre of the wanted area
        specs[tag] = MapSpec(tag, w, h, s, tx + s * xc + 1.0, ty + s * yc + 2.0)
    return specs


def render(spec: MapSpec, centre_line: list[Vec2], road_width: float, start: tuple[Vec2, Vec2] | None = None) -> bytes:
    """RGBA picture (top down) of the track: grey outline, white road, a black start line."""
    ss = SUPERSAMPLE
    w, h = spec.w * ss, spec.h * ss
    outline = bytearray(w * h)
    fill = bytearray(w * h)
    mark = bytearray(w * h)
    fill_r = max(2.0, 0.5 * road_width * spec.scale * 0.55) * ss
    out_r = fill_r + 1.6 * ss

    def stamp(layer: bytearray, cx: float, cy: float, r: float) -> None:
        x0, x1 = max(0, int(cx - r)), min(w - 1, int(cx + r + 1))
        y0, y1 = max(0, int(cy - r)), min(h - 1, int(cy + r + 1))
        r2 = r * r
        for y in range(y0, y1 + 1):
            row = y * w
            dy = (y + 0.5 - cy) ** 2
            for x in range(x0, x1 + 1):
                if (x + 0.5 - cx) ** 2 + dy <= r2:
                    layer[row + x] = 255

    pts = [spec.pixel(x, y) for x, y in centre_line]
    pts.append(pts[0])
    path = []
    for a, b in zip(pts, pts[1:]):
        n = max(1, int(math.dist(a, b) * ss * 2))
        path += [((a[0] + (b[0] - a[0]) * k / n) * ss, (a[1] + (b[1] - a[1]) * k / n) * ss) for k in range(n)]
    for cx, cy in path:
        stamp(outline, cx, cy, out_r)
    for cx, cy in path:
        stamp(fill, cx, cy, fill_r)
    if start is not None:
        a, b = (spec.pixel(*start[0]), spec.pixel(*start[1]))
        n = max(2, int(math.dist(a, b) * ss * 2))
        for k in range(n + 1):
            stamp(mark, (a[0] + (b[0] - a[0]) * k / n) * ss, (a[1] + (b[1] - a[1]) * k / n) * ss, 1.0 * ss)
    rgba = bytearray(spec.w * spec.h * 4)
    for y in range(spec.h):
        for x in range(spec.w):
            o = f = m = 0
            for sy in range(ss):
                base = (y * ss + sy) * w + x * ss
                for sx in range(ss):
                    o += outline[base + sx]
                    f += fill[base + sx]
                    m += mark[base + sx]
            n = ss * ss
            alpha = o / n
            if alpha <= 0:
                continue
            mix = min(1.0, f / max(o, 1))        # fraction of the covered samples that are road
            black = min(1.0, m / max(o, 1))
            grey = 105 * (1 - mix) + 250 * mix
            grey = grey * (1 - black) + 10 * black
            i = (y * spec.w + x) * 4
            g = max(0, min(255, int(grey)))
            rgba[i:i + 4] = bytes((g, g, g, max(0, min(255, int(alpha)))))
    return bytes(rgba)


def encode_fsp(w: int, h: int, fmt: int, flags: int, rgba: bytes) -> bytes:
    """.fsp from top down RGBA: header `<5I w, h, fmt, flags, payload size>` + xor of the run length coded pixels."""
    n = w * h
    if fmt == 11:
        px = b"".join(bytes((rgba[4 * i + 2], rgba[4 * i + 1], rgba[4 * i], rgba[4 * i + 3])) for i in range(n))
    elif fmt == 7:
        px = b"".join(bytes((rgba[4 * i + 2], rgba[4 * i + 1], rgba[4 * i])) for i in range(n))
    elif fmt == 5:
        px = b"".join(struct.pack("<H", ((rgba[4 * i + 3] >> 4) << 12) | ((rgba[4 * i] >> 4) << 8) | ((rgba[4 * i + 1] >> 4) << 4) | (rgba[4 * i + 2] >> 4)) for i in range(n))
    elif fmt == 4:
        px = b"".join(struct.pack("<H", (0x8000 if rgba[4 * i + 3] >= 128 else 0) | ((rgba[4 * i] >> 3) << 10) | ((rgba[4 * i + 1] >> 3) << 5) | (rgba[4 * i + 2] >> 3)) for i in range(n))
    elif fmt == 2:
        px = b"".join(struct.pack("<H", ((rgba[4 * i] >> 3) << 11) | ((rgba[4 * i + 1] >> 2) << 5) | (rgba[4 * i + 2] >> 3)) for i in range(n))
    else:
        raise ValueError(f"unsupported .fsp format {fmt}")
    payload = xor_transform(bsr_fsp._rle_encode(px, bsr_fsp.FMT_BPP[fmt]), 0)
    return struct.pack("<5I", w, h, fmt, flags, len(payload)) + payload


NUM_CP_FIELD = 0x39C     # number of checkpoints (the regular gates and the bonus gate), u32


def patch_bin(raw_encrypted: bytes, specs: dict[str, MapSpec], gate_centres: list[Vec2], num_cp_delta: int = 0) -> bytes:
    """`<track>.bin` with the map parameters of every size and the checkpoint dots of gates 2 .. N replaced.
    `gate_centres[k]` is the centre of regular gate k + 1. `num_cp_delta` is added to the stored number of checkpoints
    (a track with more or fewer regular gates than the donor)."""
    raw = bytearray(xor_transform(raw_encrypted))
    if num_cp_delta:
        struct.pack_into("<I", raw, NUM_CP_FIELD, struct.unpack_from("<I", raw, NUM_CP_FIELD)[0] + num_cp_delta)
    for tag, spec in specs.items():
        struct.pack_into("<2f", raw, OFFSET_FIELD[tag], spec.off_x, spec.off_y)
        struct.pack_into("<2f", raw, EXTENT_FIELD[tag], *spec.extent)
        for k in range(1, 32):
            struct.pack_into("<2i", raw, DOT_TABLE[tag] + 8 * k, 0, 0)
        for k, (x, y) in enumerate(gate_centres[1:], start=1):          # gates 2 .. N are dots 1 .. N-1
            cx, cy = spec.centre_hud(x, y)
            struct.pack_into("<2i", raw, DOT_TABLE[tag] + 8 * k, round(cx - 3), round(cy - 3))
    return xor_transform(bytes(raw))


def self_check() -> str:
    """The map of the original real80: the stock values must agree with the formula."""
    s = MapSpec("S", 256, 128, 256 / 62.0, 128.0, 46.0)
    cx, cy = s.centre_hud(0.0, -4.5)
    return f"stock real80 S: centre of the track at hud ({cx:.1f}, {cy:.1f}), picture centre (128, 64)"
