"""Generator of a new track layout from a closed spline (road, ground, collision, gates, grid, AI lines).

A new track borrows everything it cannot make itself from a donor track (default `real80`): the sky, the textures (by
material name), the sounds, the minimap picture. What is generated, for the three detail levels:

* `<donor>_<low|mid|high>.fso`  the scene of the donor without its scenery, plus a road ribbon (sub-material 0 asphalt,
  1 start stripe of the donor's `m_track` material) and one big grass quad (see `bsr_fso_geom`).
* `<donor>_<low|mid|high>.fst`  collision terrain: the road triangles with the donor's road surface index, one ground
  quad with the grass index, and a quadtree (see `bsr_fst`).
* `<donor>_meta.fso`            gates, the 32 grid slots, pits / podium / prize slots, AI corridor edges and AI lines, all
  placed from the spline (see `bsr_fso_meta`).

Units are metres, z up. The lap runs in the order of the control points; the start line is at the first control point.

    python bsr_track_gen.py gen <game_root> <out_dir> [layout.json]      generate into <out_dir> (nothing in the game is touched)
    python bsr_track_gen.py install <game_root> <out_dir> <backup_dir>   copy the files over the donor's (originals saved)
    python bsr_track_gen.py restore <game_root> <backup_dir>             copy the saved originals back
"""

from __future__ import annotations

import bisect
import json
import math
import random
import re
import shutil
import struct
import sys
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import bsr_fso_geom as G
import bsr_fso_meta as M
import bsr_fst as F
import bsr_editor_diagnostics as D

LODS = ("low", "mid", "high")
ROAD_W = 6.0            # visible road and gate width (m); the donor's start gate is 5.9 m
AI_HALF = 2.35          # half width of the AI corridor (donor: 4.7 m between aisl and aisr)
AI_LINE_OFFSETS = (0.0, 0.1, -0.1, -0.4, 0.25, -0.25)   # lateral offsets (m, left positive) of aii01..aii06 without a racing line
# Racing line: the shortest path through the AI corridor (cuts the corners, hugs the inside at the apex); every AI line takes a
# share of it plus a small shift, so the cars spread over the width. `Layout.racing_line` scales the shares (0 = centre lines).
AI_LINE_BLEND = (1.0, 0.7, 0.85, 0.45, 0.95, 0.6)
AI_LINE_SHIFT = (0.0, 0.15, -0.15, -0.35, 0.3, -0.25)
AI_LINE_MARGIN = 0.4    # the racing line stays this far (m) inside the corridor edges
AI_STEP = 1.8           # distance between AI anchors (donor: 1.7 - 2.1 m)
V_TILE = 5.0            # metres of road per texture repeat
STRIPE_T = 0.45         # thickness of the start stripe (m)
STRIPE_V = (0.2339, 0.7675)
GROUND_Z = -0.015       # grass level; 1.5 cm under the road, which is drawn as a decal over it (flags 0x50 like the donor's)
GROUND_TILE = 4.0       # metres of grass per texture repeat (the donor's far ground uses 15 m and looks blurred close up)
GROUND_MARGIN = 180.0
FIELD_CELL = 10.0       # cell size of the visible grass field (m)
COLLISION_MARGIN_WALLED = 30.0   # grass collision beyond the outermost road point when there is a fence (m)
FENCE_COLLISION_Z0 = -0.2   # the collision fence reaches under the ground: the donor's starts at 0.2 and a car drives under it
DONOR_GATES = 11        # regular gates of the donor `real80`
GATES = DONOR_GATES     # regular gates of the layout being built (`set_gates`, `Layout.gates`)
GRID_SLOTS = 32
ROAD_INDEX = 3          # .fst surface index of the road on 5 of 6 original tracks (`EXPERIMENTS\fst_under.py`)
GRASS_INDEX = 18
# The road and curbs carry the donor's shadow map as a second texture; one fixed point of it (a flat spot of brightness ~180 of
# 255, the stock road is 129 .. 212 between the 10th and 90th percentile; `EXPERIMENTS\road_shade.py`) gives an even shade.
LIGHTMAP_UV = {"real80": (0.2075, 0.4019)}
# The ground shadows: the donor's grass (`m_gras*`, material `mgrasMETshadow`) and road carry the lightmap `FX_realschaduw_<weather>`
# as UV2. In the donor u2 = 0.01332 x + 0.453, v2 = 0.01332 y + 0.633 (75 m per picture, positive axes), the same frame as its car
# shadow maps (offsets 233 / 325 px at 6.827 px/m, TD-33). A new track gets its own square frame (`shadow_frame`) in which the
# lightmap is the flat colour of LIGHTMAP_UV darkened by the shadows of trees, lamps and fence. Colour of that point per file (RGB):
LIGHTMAP_BASE = {("Maps_high", "A"): (187, 181, 168), ("Maps_high", "cloudy"): (150, 145, 136), ("Maps_high", "sunset"): (187, 181, 168),
                 ("Maps_high", "wet"): (120, 116, 107), ("Maps_high", "wet2"): (187, 181, 168),
                 ("Maps_low", "A"): (189, 182, 172), ("Maps_low", "cloudy"): (148, 145, 139), ("Maps_low", "sunset"): (189, 182, 172),
                 ("Maps_low", "wet"): (119, 119, 102), ("Maps_low", "wet2"): (187, 187, 170)}
LIGHTMAP_FILES = {"A": "FX_realschaduw_A[ha9nnxxxxxx.fsp", "cloudy": "FX_realschaduw_cloudy.fsp", "sunset": "FX_realschaduw_sunset.fsp",
                  "wet": "FX_realschaduw_wet.fsp", "wet2": "FX_realschaduw_wet2.fsp"}
LIGHTMAP_SHADOW = {"A": (1.0, 0.45), "cloudy": (1.0, 0.18), "sunset": (2.0, 0.5), "wet": (1.0, 0.2), "wet2": (1.0, 0.35)}   # stretch, darkness
LIT_UV = (0.01, 0.01)       # a corner of the new lightmap that never has a shadow (the cones keep a fixed spot)
GRASS_NODE = "m_gras02"     # the donor's near grass: mesh and material `mgrasMETshadow` (grass + lightmap), UV1 rotated by 45 degrees
GRASS_UV = (0.2357, 2.03, 3.68)     # u1 = k (x + y) + c1, v1 = k (y - x) + c2
# Hills: the road height is given per control point and runs as a smooth periodic curve along the lap. The ground follows it in a
# corridor: a flat shoulder up to the fence (+ SHOULDER_EXTRA), then an embankment down to the field level (slope 1 : E_SLOPE,
# at least E_MIN wide). Everything beyond is flat (`EXPERIMENTS` notes: TD-31).
SHOULDER_EXTRA = 0.6
E_MIN = 3.0
E_SLOPE = 3.0
MAX_GRADE = 0.12
HEIGHT_TOLERANCE = 0.03     # the collision surface may differ this much (m) from the road height of the layout
# Check tape: the donor's `m_track` has four sub-materials: 0 asphalt, 1 start stripe (chequered), 2 grid marks (`mat_startpos`),
# 3 `mat_alutapecheck` (texture `WE_checktape_A`, 512 x 8, a white band over the whole width: the line across the road at a gate).
GATE_TAPE_T = 0.3       # thickness of the tape across the road at gates 2 .. GATES (m)
TAPE_SUB = 3
# Grid marks: sub-material 2 `mat_startpos` (`WE_startpos_A`, 512 x 128: two brackets, the left one at u 0.25 .. 0.37, v 0.12 .. 0.35).
# In the donor's pit area one u unit is 2.0 m and one v unit 1.26 m (`EXPERIMENTS\startpos_chk.py`), so the crop below is 0.36 x 0.40 m.
GRID_MARK_SUB = 2
# Only the front bar of the left bracket (texture pixels x 129 .. 191, y 41 .. 47 of the white U that spans x 128 .. 192, y 16 .. 48):
# a thin white line instead of the square with asphalt around it (owner's test). The crop is 0.242 x 0.059 m.
GRID_MARK_UV = (0.252, 0.373, 0.3203, 0.3672)     # u0, u1, v0, v1
GRID_MARK_W, GRID_MARK_L = 0.242, 0.059
GRID_MARK_AHEAD = 0.57      # the middle of the line lies this far ahead of the slot position (m); the old bracket's bar was at 0.53 .. 0.61
GRID_MARK_LIFT = 0.01
GRID_MARK_FLIP = False                      # True turns the bracket round (the open side to the front)
CONE_OFFSET = 0.45      # distance of a gate cone from the road edge (m); the donor's cones stand on the ends of the gates
LIGHT_OFFSET = 0.8      # distance of a start light post from the road edge (m)
# spacing in metres along the lap for ads (per fence), trees and lamps (0 = none); cones and start lights: 1 = on, 0 = off
DECOR_DEFAULT = {"ads": 5.0, "trees": 12.0, "lamps": 36.0, "cones": 1, "lights": 1}
PROTECTED = ("m_dome02", "m_sunflare", "m_dome")
ROAD_NODE, GROUND_NODE = "m_track", "m_omggras"
# fence: the donor's `m_hek` is one quad 1 m high from z 0.2, facing the track, with a collision copy of the same quad
# (surface index 26) (`EXPERIMENTS\wall_probe.py`); the chain link texture repeats every 3.07 m along the fence
FENCE_NODES = ("m_hek", "m_hek01", "m_hek02", "m_hek03", "m_hek04")
FENCE_INDEX = 26
# Solid props (owner's test: cars drove through cones and start light posts). The donor's cones have a collision body of 24 triangles
# with surface 23 (a base plate of radius 0.38 m, a body from radius 0.18 m at 4 cm to 0.06 m at 0.79 m); its start lights have surface 29
# (`plastic_meubilai`) for the striped foot and 36 (`Metal_Industrie_`) for the lamp box (`EXPERIMENTS\fst_obj.py`).
CONE_INDEX, POST_FOOT_INDEX, POST_BOX_INDEX = 23, 29, 36
CONE_RINGS = ((0.38, 0.0), (0.18, 0.04), (0.06, 0.79))      # radius, height of the three rings of an 8 sided cone
POST_FOOT = (0.15, 0.13, 0.0, 0.75)                          # half width x, half width y, z0, z1 of the striped foot
POST_BOX = (0.26, 0.26, 0.73, 1.60)                          # the box with the three lights
FENCE_NO_ZWRITE = True      # mesh flag bit 0: no depth write for the fence (see build_scene)
FENCE_DOUBLE_SIDED = True   # a second copy of every fence quad with the opposite winding: visible from outside too
FENCE_Z1 = 1.2
FENCE_TILE = 3.07
FENCE_STEP = 1.5
# curb: material of the donor's `m_zijkanten` (sub-material 0, red and white 64 x 128 texture); square blocks
CURB_NODE = "m_zijkanten"
CURB_W = 0.4
CURB_TILE = 0.8
CURB_RADIUS = 30.0      # curbs on the inside of corners tighter than this (m)

Vec2 = tuple[float, float]
Vec3 = tuple[float, float, float]


@dataclass
class Layout:
    name: str
    ctrl: list[Vec2]
    width: float = ROAD_W
    donor: str = "real80"
    walls: bool = True           # fence on both sides, with collision
    fence_gap: float = 3.0       # distance of the fence from the road edge (m)
    curbs: bool = True           # red / white curb on the inside of corners
    decor: dict = field(default_factory=lambda: dict(DECOR_DEFAULT))   # spacing in metres along the lap, 0 = none
    heights: list = field(default_factory=list)                          # road height (m) at every control point; empty = flat
    gates: int = 11              # regular gates (4 .. 16; the donor has 11); one more bonus gate is always made
    grid_marks: bool = True      # white brackets on the road at the 32 grid slots
    racing_line: float = 0.7     # 0 = the AI lines run along the centre, 1 = the full racing line (corners cut up to the corridor edge)
    max_grade: float = 0.10      # largest road slope between two control points (height difference / distance); heights are fitted to it
    shadow_test: str = ""        # "" = real car shadow maps; "xy" = test pattern (sun: x > 0 dark, sunset: y > 0 dark) to check the map orientation
    mountains: int = 2           # hills in the distance: 0 none, 1 low, 2 medium, 3 high (visual only)
    crossings: list = field(default_factory=list)    # per crossing of two parts of the lap: {"a": point, "b": point, "mode": "most" | "poziom", "upper": 0 | 1}

    @classmethod
    def from_json(cls, path: Path) -> "Layout":
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(d["name"], [(float(p[0]), float(p[1])) for p in d["ctrl"]], float(d.get("width", ROAD_W)), d.get("donor", "real80"),
                   bool(d.get("walls", True)), float(d.get("fence_gap", 3.0)), bool(d.get("curbs", True)),
                   {**DECOR_DEFAULT, **d.get("decor", {})}, [float(h) for h in d.get("heights", [])],
                   gates=int(d.get("gates", 11)), grid_marks=bool(d.get("grid_marks", True)),
                   racing_line=float(d.get("racing_line", 0.7)), max_grade=float(d.get("max_grade", 0.10)),
                   shadow_test=str(d.get("shadow_test", "")), mountains=int(d.get("mountains", 2)), crossings=list(d.get("crossings", [])))

    def to_json(self) -> str:
        return json.dumps({"name": self.name, "donor": self.donor, "width": self.width, "walls": self.walls,
                           "fence_gap": self.fence_gap, "curbs": self.curbs, "decor": self.decor, "heights": self.heights,
                           "racing_line": self.racing_line, "max_grade": self.max_grade, "gates": self.gates, "grid_marks": self.grid_marks,
                           "shadow_test": self.shadow_test, "mountains": self.mountains, "crossings": self.crossings, "ctrl": [list(p) for p in self.ctrl]}, indent=1)


DEMO = Layout("demo", [(0, -15), (28, -15), (42, -12), (51, -4), (52, 7), (44, 16), (28, 19), (10, 15), (-2, 11), (-14, 15), (-30, 20),
                       (-46, 16), (-56, 8), (-57, -3), (-48, -11), (-32, -15), (-14, -15)])


# --- the centre line ------------------------------------------------------------------------------------------------------


def _mix(a: Vec2, b: Vec2, f: float) -> Vec2:
    """f * a + (1 - f) * b, the weights of the Barry-Goldman form of the Catmull-Rom spline."""
    return a[0] * f + b[0] * (1 - f), a[1] * f + b[1] * (1 - f)


class Ring:
    """A closed centre line (centripetal Catmull-Rom through the control points); `at(s)` gives position and heading."""

    def __init__(self, ctrl: list[Vec2], per_seg: int = 32, heights: list[float] | None = None):
        n = len(ctrl)
        if n < 4:
            raise ValueError("at least 4 control points are needed")
        dense: list[Vec2] = []
        for i in range(n):
            p0, p1, p2, p3 = ctrl[(i - 1) % n], ctrl[i], ctrl[(i + 1) % n], ctrl[(i + 2) % n]
            t0 = 0.0
            t1 = t0 + max(math.dist(p0, p1), 1e-6) ** 0.5
            t2 = t1 + max(math.dist(p1, p2), 1e-6) ** 0.5
            t3 = t2 + max(math.dist(p2, p3), 1e-6) ** 0.5
            for k in range(per_seg):
                t = t1 + (t2 - t1) * k / per_seg
                a1 = _mix(p0, p1, (t1 - t) / (t1 - t0))
                a2 = _mix(p1, p2, (t2 - t) / (t2 - t1))
                a3 = _mix(p2, p3, (t3 - t) / (t3 - t2))
                b1 = _mix(a1, a2, (t2 - t) / (t2 - t0))
                b2 = _mix(a2, a3, (t3 - t) / (t3 - t1))
                dense.append(_mix(b1, b2, (t2 - t) / (t2 - t1)))
        self.dense = dense
        self.cum = [0.0]
        for i in range(len(dense)):
            self.cum.append(self.cum[-1] + math.dist(dense[i], dense[(i + 1) % len(dense)]))
        self.length = self.cum[-1]
        # road height: a periodic cubic Hermite curve through the control point heights (tangents from the neighbours)
        self.knot_s = [self.cum[i * per_seg] for i in range(n)]
        if heights is not None and len(heights) not in (0, n):
            raise ValueError(f"{len(heights)} heights for {n} control points")
        self.knot_z = [float(h) for h in heights] if heights else [0.0] * n
        self.hilly = any(abs(z) > 1e-9 for z in self.knot_z)
        self.hills: "Hills | None" = None
        # crossings (`apply_crossings`): height patches (centre s, flat half length, ramp length, height), the stretches of the upper road of
        # a bridge and the stretches that are lifted a little where two roads cross on one level
        self.patches: list[tuple[float, float, float, float]] = []
        self.crossings: list = []
        self.bridge_zones: list[tuple[float, float]] = []
        self.level_zones: list[tuple[float, float]] = []

    def _knot(self, k: int) -> tuple[float, float]:
        n = len(self.knot_s)
        return self.knot_s[k % n] + (k // n) * self.length, self.knot_z[k % n]

    def _height(self, s: float) -> tuple[float, float]:
        """(z, dz/ds) of the road centre at arc length s."""
        if not self.hilly:
            return 0.0, 0.0
        s %= self.length
        i = max(0, bisect.bisect_right(self.knot_s, s) - 1)
        s0, z0 = self._knot(i)
        s1, z1 = self._knot(i + 1)
        sm, zm = self._knot(i - 1)
        sp, zp = self._knot(i + 2)
        h = s1 - s0
        m0, m1 = (z1 - zm) / (s1 - sm), (zp - z0) / (sp - s0)
        t = (s - s0) / h
        t2, t3 = t * t, t * t * t
        z = (2 * t3 - 3 * t2 + 1) * z0 + (t3 - 2 * t2 + t) * h * m0 + (-2 * t3 + 3 * t2) * z1 + (t3 - t2) * h * m1
        dz = ((6 * t2 - 6 * t) * z0 + (3 * t2 - 4 * t + 1) * h * m0 + (-6 * t2 + 6 * t) * z1 + (3 * t2 - 2 * t) * h * m1) / h
        for c, plat, ramp, target in self.patches:       # blend towards the height of a crossing: flat on the plateau, a cosine ramp beside it
            d = (s - c + self.length / 2) % self.length - self.length / 2
            u = abs(d)
            if u >= plat + ramp:
                continue
            if u <= plat:
                m, dm = 1.0, 0.0
            else:
                q = (u - plat) / ramp
                m = 0.5 * (1.0 + math.cos(math.pi * q))
                dm = -0.5 * math.pi / ramp * math.sin(math.pi * q) * (1.0 if d > 0 else -1.0)
            dz = (1.0 - m) * dz + dm * (target - z)
            z = (1.0 - m) * z + m * target
        return z, dz

    def z(self, s: float) -> float:
        return self._height(s)[0]

    def dz(self, s: float) -> float:
        return self._height(s)[1]

    def max_grade(self, step: float = 0.5) -> float:
        return max((abs(self.dz(k * step)) for k in range(int(self.length / step))), default=0.0)

    def pos(self, s: float) -> Vec2:
        s %= self.length
        i = min(bisect.bisect_right(self.cum, s) - 1, len(self.dense) - 1)
        seg = self.cum[i + 1] - self.cum[i] or 1.0
        a, b = self.dense[i], self.dense[(i + 1) % len(self.dense)]
        f = (s - self.cum[i]) / seg
        return a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f

    def at(self, s: float) -> tuple[float, float, float, float]:
        x, y = self.pos(s)
        x0, y0 = self.pos(s - 0.3)
        x1, y1 = self.pos(s + 0.3)
        tx, ty = x1 - x0, y1 - y0
        ln = math.hypot(tx, ty) or 1.0
        return x, y, tx / ln, ty / ln

    def offset(self, s: float, lateral: float) -> Vec2:
        """Point at arc length s, `lateral` metres to the left of the direction of travel (negative: right)."""
        x, y, tx, ty = self.at(s)
        return x - ty * lateral, y + tx * lateral

    def min_radius(self, step: float = 0.5) -> float:
        return self.min_radius_at(step)[0]

    def min_radius_at(self, step: float = 0.5) -> tuple[float, float, float]:
        """(smallest radius of curvature, x, y of the place)."""
        best = (1e9, 0.0, 0.0)
        for i in range(int(self.length / step)):
            a, b, c = self.pos(i * step), self.pos((i + 1) * step), self.pos((i + 2) * step)
            area2 = abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
            if area2 > 1e-9:
                r = math.dist(a, b) * math.dist(b, c) * math.dist(c, a) / (2 * area2)
                if r < best[0]:
                    best = (r, b[0], b[1])
        return best

    def closest_approach(self, width: float, step: float = 1.0) -> float:
        """Smallest distance between two parts of the lap that are far apart along the lap (should exceed the road width)."""
        n = int(self.length / step)
        pts = [self.pos(i * step) for i in range(n)]
        gap = int(3 * width / step) + 3
        best = 1e9
        for i in range(n):
            for j in range(i + gap, n):
                if min(j - i, n - (j - i)) >= gap:
                    best = min(best, math.dist(pts[i], pts[j]))
        return best


# --- tolerance for tight corners, fence clean-up, height editing, problem list ---------------------------------------------

CORNER_EXTRA = 0.8        # the centre line of a corner needs at least half the road width + this radius (m); tighter corners are relaxed
MOUNTAIN_PEAKS = (0.0, 14.0, 24.0, 38.0)     # crest height (m) of the hills in the distance for Layout.mountains 0 .. 3
# The donor's sky dome (`m_dome`, `m_dome02`) is a flattened sphere of radius 226 m around (17, 0) that hides everything outside of it, so the
# hills stand inside it: from 45 m beyond the lap (at least 120 m from the centre of the dome) to 12 m inside the dome.
DOME_CENTER = (17.0, 0.0)
DOME_R = 226.0


def mountain_range(layout: Layout, ring: Ring) -> "tuple[float, float] | None":
    """(inner, outer radius around the centre of the sky dome) of the hills in the distance, None when the lap is too big for them."""
    reach = max(math.hypot(p[0] - DOME_CENTER[0], p[1] - DOME_CENTER[1]) for p in ring.dense)
    r_in, r_out = max(120.0, reach + 45.0), DOME_R - 12.0
    return (r_in, r_out) if r_out - r_in >= 35.0 else None


def ctrl_index(ring: Ring, s: float) -> int:
    """Number of the control point nearest to the arc length s (0 = the start line)."""
    length = ring.length
    return min(range(len(ring.knot_s)), key=lambda i: min(abs(ring.knot_s[i] - s) % length, length - abs(ring.knot_s[i] - s) % length))


def ctrl_list(ring: Ring, svals: list[float], limit: int = 5) -> str:
    idx = sorted({ctrl_index(ring, s) for s in svals})
    return ", ".join(str(i) for i in idx[:limit]) + (" i inne" if len(idx) > limit else "")


def corner_limit(layout: Layout) -> float:
    return layout.width / 2 + CORNER_EXTRA


PINCH = 0.8        # on the inside of a tight corner the road edge stays at most this fraction of the radius from the centre line
MIN_RADIUS = 0.9   # a corner tighter than this cannot be built (the inner side would be narrower than MIN_EDGE)
MIN_EDGE = 0.6


class Edges:
    """Half widths (right, left) of the road at the stations of `road_svals`: layout.width / 2, but on the inside of a corner with a
    radius below width / 2 / PINCH only PINCH times the radius, so the inner edge does not fold over itself (the road narrows there)."""

    def __init__(self, layout: Layout, ring: Ring):
        self.ring = ring
        self.sv = road_svals(ring.length)
        w2 = layout.width / 2
        m = len(self.sv) - 1
        raw = []
        for s in self.sv[:m]:
            a, b, c = ring.pos(s - 1.0), ring.pos(s), ring.pos(s + 1.0)
            cross = (b[0] - a[0]) * (c[1] - b[1]) - (b[1] - a[1]) * (c[0] - b[0])
            r = _radius3(ring, s)
            right = left = w2
            if r < w2 / PINCH:
                inner = max(MIN_EDGE, PINCH * r)
                if cross > 0:
                    left = inner
                else:
                    right = inner
            raw.append((right, left))
        self.w = [(min(raw[(i + j) % m][0] for j in range(-2, 3)), min(raw[(i + j) % m][1] for j in range(-2, 3))) for i in range(m)]
        self.w.append(self.w[0])

    def at(self, s: float) -> tuple[float, float]:
        i = bisect.bisect_right(self.sv, s % self.ring.length) - 1
        return self.w[max(0, min(i, len(self.w) - 1))]


def lap_samples(ring: Ring) -> list[tuple[float, float, float]]:
    cached = getattr(ring, "_samples", None)
    if cached is None:
        cached = [(*ring.pos(float(k)), float(k)) for k in range(int(ring.length))]
        ring._samples = cached        # type: ignore[attr-defined]
    return cached


def deck_half(layout: Layout) -> float:
    """Half the width of a bridge deck: the road, the grass up to the fence (or 1 m without a fence) and the extra shoulder."""
    return layout.width / 2 + (layout.fence_gap if layout.walls else 1.0) + SHOULDER_EXTRA


def deck_underside(layout: Layout, ring: Ring, x: float, y: float) -> "float | None":
    """Height of the underside of a bridge deck over the plan point (x, y), or None where no deck is there."""
    if not ring.bridge_zones:
        return None
    cache = getattr(ring, "_deck_pts", None)
    if cache is None:
        cache = []
        for lo, hi in ring.bridge_zones:
            n = max(2, int((hi - lo) / 0.75))
            pts = []
            for k in range(n + 1):
                s = lo + (hi - lo) * k / n
                cx, cy, tx, ty = ring.at(s)
                pts.append((cx, cy, tx, ty, ring.z(s)))
            cache.append(pts)
        ring._deck_pts = cache                      # type: ignore[attr-defined]
    half = deck_half(layout)
    for pts in cache:
        k = min(range(len(pts)), key=lambda j: (x - pts[j][0]) ** 2 + (y - pts[j][1]) ** 2)
        cx, cy, tx, ty, z = pts[k]
        dx, dy = x - cx, y - cy
        along, lat = dx * tx + dy * ty, abs(-dx * ty + dy * tx)
        if lat < half and not ((k == 0 and along < 0.0) or (k == len(pts) - 1 and along > 0.0)):
            return z - DECK_T
    return None


def fence_ok(layout: Layout, ring: Ring, s: float, side: int) -> bool:
    """False where the fence would fold over (the inside of a tight corner) or would stand on another part of the road."""
    cache = getattr(ring, "_fence_ok", None)
    if cache is None:
        cache = ring._fence_ok = {}       # type: ignore[attr-defined]
    key = (round(s, 3), side, layout.width, layout.fence_gap)
    if key in cache:
        return cache[key]
    off = layout.width / 2 + layout.fence_gap
    x, y = ring.pos(s)
    p0, p2 = ring.pos(s - 2.0), ring.pos(s + 2.0)
    cross = (x - p0[0]) * (p2[1] - y) - (y - p0[1]) * (p2[0] - x)
    ok = True
    if abs(cross) > 1e-9:
        r = math.dist(p0, (x, y)) * math.dist((x, y), p2) * math.dist(p0, p2) / (2 * abs(cross))
        if (cross > 0) == (side > 0) and r < off + 0.8:
            ok = False
    if ok:
        fx, fy = ring.offset(s, side * off)
        length = ring.length
        for px, py, sk in lap_samples(ring):
            d_s = abs(sk - s) % length
            if min(d_s, length - d_s) <= 2 * off + 4.0:
                continue
            dz = ring.z(sk) - ring.z(s)
            # another road at the same height: the fence would stand on it; a road more than 0.6 m above (a bridge deck over this
            # road) or below does not matter: under a deck the fence runs on (`fence_quads` cuts its top under the deck)
            reach = layout.width / 2 + 0.7 if -0.6 < dz <= 0.6 else 0.0
            if reach and math.hypot(fx - px, fy - py) < reach:
                ok = False
                break
    cache[key] = ok
    return ok


def propagate_height(heights: list[float], knot_s: list[float], length: float, i: int, value: float, grade: float) -> list[float]:
    """Sets control point `i` to `value` and moves the others only as far as needed: going outward from `i` each point may differ
    from the previous one by `grade` times their distance, so a raised point gets a gentle ramp on both sides. The result is
    finally fitted to the same slope (pairs of points meeting on the far side of the lap)."""
    n = len(heights)
    span = _spans(knot_s, length)
    h = list(heights)
    h[i] = value
    for direction in (1, -1):
        j = i
        for _ in range(n - 1):
            k = (j + direction) % n
            dist = span[j] if direction == 1 else span[k]
            h[k] = min(h[j] + grade * dist, max(h[j] - grade * dist, h[k]))
            j = k
    return fit_heights(h, knot_s, length, grade)


def auto_heights(layout: Layout, amplitude: float, seed: int) -> list[float]:
    """Smooth random hills: a few slow waves along the lap, scaled to the height range 0 .. amplitude and fitted to 70 % of the slope limit."""
    ring = Ring(layout.ctrl)
    rng = random.Random(seed)
    comps = [(k, rng.uniform(0.35, 1.0) / k, rng.uniform(0.0, 2 * math.pi)) for k in (1, 2, 3, 4)]
    raw = [sum(a * math.sin(2 * math.pi * k * s / ring.length + ph) for k, a, ph in comps) for s in ring.knot_s]
    lo, hi = min(raw), max(raw)
    h = [(v - lo) / ((hi - lo) or 1.0) * amplitude for v in raw]
    return [round(v, 3) for v in fit_heights(h, ring.knot_s, ring.length, layout.max_grade * 0.7)]


def closest_pair(ring: Ring, width: float, step: float = 1.0) -> tuple[float, float, float]:
    """(distance, arc length a, arc length b) of the two parts of the lap that are far apart along the lap but closest in the plane.
    The neighbourhoods of the crossings (`ring.crossings`) are left out: there the roads meet on purpose."""
    n = int(ring.length / step)
    pts = [ring.pos(i * step) for i in range(n)]
    gap = int(3 * width / step) + 3
    skip = [(c.s1, c.s2, (width + 1.0) / max(0.3, math.sin(c.angle)) + 4.0) for c in ring.crossings]

    def circ(a: float, b: float) -> float:
        d = abs(a - b) % ring.length
        return min(d, ring.length - d)

    best = (1e9, 0.0, 0.0)
    for i in range(n):
        for j in range(i + gap, n):
            if min(j - i, n - (j - i)) >= gap:
                d = math.dist(pts[i], pts[j])
                if d < best[0] and not any(circ(i * step, s1) < z and circ(j * step, s2) < z for s1, s2, z in skip):
                    best = (d, i * step, j * step)
    return best


@dataclass
class Crossing:
    s1: float          # arc length of the crossing on the first part of the lap (the smaller one)
    s2: float          # ... and on the second part
    x: float
    y: float
    angle: float       # angle between the two roads, 0 .. pi / 2
    a: int             # control points nearest to s1 and s2
    b: int
    mode: str = "most"  # "most" (bridge) or "poziom" (both roads on one level)
    upper: int = 1      # which part is the upper one (bridge) or is drawn on top (one level): 0 = the part at s1, 1 = the part at s2


BRIDGE_CLEAR = 1.1     # the top of a bridge deck is this high above the road below (m)
DECK_T = 0.3           # thickness of a bridge deck (m)
PARAPET_H, PARAPET_T = 0.55, 0.25     # the wall along both edges of a deck: height and thickness (m); its inner face is solid (surface FENCE_INDEX)
LEVEL_LIFT = 0.012     # on a crossing on one level the upper road is drawn this much higher (m), so the two surfaces do not flicker


def _seg_hit(p0: Vec2, p1: Vec2, q0: Vec2, q1: Vec2) -> "tuple[float, float, float, float, float] | None":
    """(t, u, x, y, angle) when the segments p0 - p1 and q0 - q1 cross inside both."""
    rx, ry = p1[0] - p0[0], p1[1] - p0[1]
    sx, sy = q1[0] - q0[0], q1[1] - q0[1]
    den = rx * sy - ry * sx
    if abs(den) < 1e-12:
        return None
    t = ((q0[0] - p0[0]) * sy - (q0[1] - p0[1]) * sx) / den
    u = ((q0[0] - p0[0]) * ry - (q0[1] - p0[1]) * rx) / den
    if not (0.0 <= t < 1.0 and 0.0 <= u < 1.0):
        return None
    cos = abs(rx * sx + ry * sy) / ((math.hypot(rx, ry) * math.hypot(sx, sy)) or 1.0)
    return t, u, p0[0] + rx * t, p0[1] + ry * t, math.acos(min(1.0, cos))


def find_crossings(ring: Ring, width: float) -> list[Crossing]:
    """The places where two parts of the lap cross (centre lines, sampled every metre), in the order of the first part."""
    step = 1.0
    n = int(ring.length / step)
    pts = [ring.pos(i * step) for i in range(n)]
    gap = int(3 * width / step) + 3
    hits = []
    for i in range(n):
        a0, a1 = pts[i], pts[(i + 1) % n]
        for j in range(i + gap, n):
            if min(j - i, n - (j - i)) < gap:
                continue
            b0, b1 = pts[j], pts[(j + 1) % n]
            if max(a0[0], a1[0]) < min(b0[0], b1[0]) or max(b0[0], b1[0]) < min(a0[0], a1[0]) \
                    or max(a0[1], a1[1]) < min(b0[1], b1[1]) or max(b0[1], b1[1]) < min(a0[1], a1[1]):
                continue
            h = _seg_hit(a0, a1, b0, b1)
            if h is not None:
                hits.append(((i + h[0]) * step, (j + h[1]) * step, h[2], h[3], h[4]))
    out: list[Crossing] = []
    for s1, s2, x, y, ang in sorted(hits):
        if any(abs(s1 - o.s1) < 8.0 and abs(s2 - o.s2) < 8.0 for o in out):
            continue
        out.append(Crossing(s1, s2, x, y, ang, ctrl_index(ring, s1), ctrl_index(ring, s2)))
    return out


def crossing_entry(layout,cr):
    for row in layout.crossings:
        if (row.get('a'),row.get('b'))==(cr.a,cr.b):
            return row
    for row in layout.crossings:
        if not row.get('exact') and abs(int(row.get('a',-9))-cr.a)<=1 and abs(int(row.get('b',-9))-cr.b)<=1:
            return row
    return {}


def crossing_setting(layout: Layout, cr: Crossing) -> tuple[str, int]:
    """("most" | "poziom", upper part 0 | 1) chosen in the layout for a crossing near the control points a and b; default: a bridge, the second part above."""
    entry = crossing_entry(layout,cr)
    return ("poziom" if entry.get("mode") == "poziom" else "most"), (0 if int(entry.get("upper", 1)) == 0 else 1)


def in_zone(zones: list[tuple[float, float]], s: float, length: float) -> bool:
    return any((s - lo) % length <= hi - lo for lo, hi in zones)


def apply_crossings(layout: Layout, ring: Ring, *, crossings=None) -> None:
    """Finds the crossings and shapes the heights there: a bridge lifts the upper road to BRIDGE_CLEAR above the highest point of the
    lower road under it (flat on the deck, a ramp of at most about 7 % on both sides); on one level both roads are flattened to
    their mean height. The zones are remembered for the geometry (no shoulders under a deck, a small lift of the upper road)."""
    w2 = layout.width / 2
    ring.crossings = find_crossings(ring, layout.width) if crossings is None else crossings
    ring.patches, ring.bridge_zones, ring.level_zones = [], [], []
    ring.deck_limits = []
    for cr in ring.crossings:
        cr.mode, cr.upper = crossing_setting(layout, cr)
        sin_a = max(0.3, math.sin(cr.angle))
        s_up, s_lo = (cr.s1, cr.s2) if cr.upper == 0 else (cr.s2, cr.s1)
        if cr.mode == "most":
            half_lo = (deck_half(layout) + 0.5) / sin_a
            zl = max(ring.z(s_lo + d) for d in _frange(-half_lo, half_lo, 1.0))
            settings = crossing_entry(layout,cr)
            gap = settings['clearance']+DECK_T if 'clearance' in settings else BRIDGE_CLEAR
            need = zl + gap
            plat = (w2 + 6.5) / sin_a + 1.0          # the deck with the lower road's shoulder and embankment passing under it
            if min(ring.z(s_up + d) for d in _frange(-plat, plat, 1.0)) < need:
                delta = abs(need - ring.z(s_up))
                ramp = settings.get('ramp') or max(8.0, delta * math.pi / (2 * 0.07))
                _add_patch(ring, s_up, plat, ramp, need, layout.max_grade)
                ring.hilly = True
            ring.bridge_zones.append((s_up - plat, s_up + plat))
            ring.deck_limits.append(gap)
        else:
            plat = (w2 + 1.5) / sin_a + 2.0
            z1, z2 = ring.z(cr.s1), ring.z(cr.s2)
            if ring.hilly or abs(z1 - z2) > 0.003:
                target = (z1 + z2) / 2
                ring.hilly = True
                for s_c, z0 in ((cr.s1, z1), (cr.s2, z2)):
                    _add_patch(ring, s_c, plat, max(8.0, abs(target - z0) * math.pi / (2 * 0.07)), target, layout.max_grade)
            ring.level_zones.append((s_up - plat, s_up + plat))


def _add_patch(ring: Ring, c: float, plat: float, ramp: float, target: float, limit: float) -> None:
    """Adds a height patch; the ramps are made longer (up to 3.5 times) until the steepest slope in the patch is within `limit`."""
    for mult in (1.0, 1.4, 1.9, 2.6, 3.5):
        r = min(90.0, ramp * mult)
        ring.patches.append((c, plat, r, target))
        span = plat + r
        if max(abs(ring.dz(c + d)) for d in _frange(-span, span, 0.5)) <= limit or mult == 3.5:
            return
        ring.patches.pop()


def _frange(a: float, b: float, step: float) -> list[float]:
    out = []
    v = a
    while v <= b + 1e-9:
        out.append(v)
        v += step
    return out or [a]


def compute_gate_shifts(layout: Layout, ring: Ring, *, count=None) -> list[float]:
    """Shifts that keep the gates (except the start line) out of the crossings: a car under a bridge would otherwise pass through the
    checkpoint of the deck above it ("WRONG CHECKPOINT"). A gate inside a crossing zone moves to the nearer edge of the zone."""
    length, w2 = ring.length, layout.width / 2
    zones = []
    for cr in getattr(ring,'crossings',()):
        z = (w2 + 3.0) / max(0.3, math.sin(cr.angle)) + 4.0
        zones += [(cr.s1, z), (cr.s2, z)]
    if not zones:
        return []
    count = GATES if count is None else count
    base = [STRIPE_T / 2 + k * length / count for k in range(count)]
    final = list(base)
    for k in range(1, count):
        for _ in range(4):
            moved = False
            for c, z in zones:
                d = (final[k] - c + length / 2) % length - length / 2
                if abs(d) < z:
                    final[k] = c + (z + 0.5 if d >= 0 else -(z + 0.5))
                    moved = True
            if not moved:
                break
        final[k] %= length
        if final[k] < final[k - 1] + 6.0:
            final[k] = final[k - 1] + 6.0
    final[-1] = min(final[-1], length - 8.0)
    return [f - b for f, b in zip(final, base)]


def build_ring(layout: Layout, crossings: bool = True) -> Ring:
    """The centre line of a layout with its heights and (unless `crossings` is False) the shape of its crossings and the gate shifts
    (`set_gates` must have been called before)."""
    global GATE_SHIFT
    heights = layout.heights if layout.heights and len(layout.heights) == len(layout.ctrl) else None
    ring = Ring(layout.ctrl, heights=heights)
    if crossings:
        apply_crossings(layout, ring)
        GATE_SHIFT = compute_gate_shifts(layout, ring)
    return ring


def analyze(layout: Layout, ring: Ring, *, on_error=None) -> list[tuple[str, str, list[int]]]:
    """Problems of a layout as (level, text, control points). Level "błąd" stops the generator, "uwaga" and "info" do not."""
    out: list[tuple[str, str, list[int]]] = []
    n = len(layout.ctrl)
    w2 = layout.width / 2
    r, x, y = ring.min_radius_at()
    i = min(range(n), key=lambda k: math.dist(layout.ctrl[k], (x, y)))
    if r < MIN_RADIUS:
        out.append(("błąd", f"Punkt {i}: zakręt jest zbyt ciasny (promień {r:.1f} m, najmniej {MIN_RADIUS:.1f} m): nawet zwężona jezdnia się nie zmieści. "
                            f"Odsuń od siebie punkty {(i - 1) % n} i {(i + 1) % n} albo przesuń punkt {i} na zewnątrz zakrętu.", [i]))
    elif r < w2 / PINCH:
        out.append(("uwaga", f"Punkt {i}: ciasny zakręt (promień {r:.1f} m): wewnętrzna strona jezdni jest tam zwężona do {max(MIN_EDGE, PINCH * r):.1f} m. "
                             f"Dla pełnej szerokości potrzeba promienia co najmniej {w2 / PINCH:.1f} m.", [i]))
    elif layout.walls and r < w2 + layout.fence_gap + 0.8:
        out.append(("info", f"Punkt {i}: w ciasnym zakręcie (promień {r:.1f} m) płot po wewnętrznej stronie jest pomijany.", [i]))
    d, s1, s2 = closest_pair(ring, layout.width)
    if d < 1e8:
        a, b = ctrl_index(ring, s1), ctrl_index(ring, s2)
        if d < layout.width + 0.6:
            out.append(("błąd", f"Odcinki przy punktach {a} i {b} są za blisko siebie ({d:.1f} m): jezdnie nachodzą na siebie. "
                                f"Odsuń je tak, aby odstęp osi wynosił co najmniej {layout.width + 0.6:.1f} m.", [a, b]))
        elif d < layout.width + 2.0:
            out.append(("uwaga", f"Odcinki przy punktach {a} i {b} są blisko siebie ({d:.1f} m): między nimi nie ma miejsca na pobocze, płot jest tam pomijany.", [a, b]))
    for cr in getattr(ring, "crossings", []):
        deg = math.degrees(cr.angle)
        where = f"Punkty {cr.a} i {cr.b}"
        up = cr.a if cr.upper == 0 else cr.b
        if deg < 30.0:
            out.append(("błąd", f"{where}: odcinki przecinają się pod zbyt ostrym kątem ({deg:.0f}°). Skrzyżowanie wymaga kąta co najmniej 30°: obróć jeden z odcinków "
                                "albo przesuń punkty tak, aby przecinały się bardziej prostopadle.", [cr.a, cr.b]))
        else:
            what = "most (wyższy odcinek jedzie nad niższym)" if cr.mode == "most" else "skrzyżowanie bez mostu (obie drogi na jednej wysokości)"
            out.append(("info", f"{where}: skrzyżowanie pod kątem {deg:.0f}°, tryb: {what}, wyżej odcinek przy punkcie {up}. Zmienisz to w zakładce 'Skrzyżowania'.", [cr.a, cr.b]))
        if any((ring.length - s) % ring.length < 42.0 or s < 6.0 for s in (cr.s1, cr.s2)):
            out.append(("uwaga", f"{where}: skrzyżowanie leży przy linii startu (pola startowe zajmują 36 m za punktem 0): przesuń je dalej.", [cr.a, cr.b]))
    if ring.hilly:
        worst = max(range(int(ring.length)), key=lambda k: abs(ring.dz(float(k))))
        mg = abs(ring.dz(float(worst)))
        if mg > layout.max_grade * 1.02:
            j = ctrl_index(ring, float(worst))
            out.append(("uwaga", f"Punkt {j}: nachylenie {mg * 100:.1f} % przekracza limit {layout.max_grade * 100:.0f} %. Zmniejsz wysokość punktu {j} albo "
                                 "oddal go od sąsiednich punktów (generator i tak wyrówna wysokości).", [j]))
    if layout.mountains > 0 and mountain_range(layout, ring) is None:
        out.append(("uwaga", "Tor jest zbyt duży (albo leży zbyt daleko od środka nieba), żeby zmieściły się góry w tle: kopuła nieba ma promień 226 m wokół punktu (17, 0). "
                             "Góry nie zostaną zbudowane.", []))
    try:
        set_gates(layout.gates)
        if getattr(ring, "_decor_cut", None) is None:
            decor_plan(layout, ring)
        cut = getattr(ring, "_decor_cut", None) or {}
    except Exception:                                  # noqa: BLE001 - the check must never stop the editor
        if on_error:
            on_error("decor_budget_error")
        cut = {}
    if any(v[0] > v[1] for v in cut.values()):
        (nt, kt, _, _), (nl, kl, _, _), (na, ka, _, _) = cut["tree"], cut["lamp"], cut["ad"]
        total = sum(v[2] for v in cut.values())
        out.append(("uwaga", f"Dekoracje: przy tych odstępach wyszłoby około {total} obiektów (drzew {nt}, lamp {nl}, reklam {na}), a gra udźwignie około {DECOR_NODE_BUDGET}: "
                             f"przy większej liczbie wyrzuca grę. Zostawiam {kt} drzew, {kl} lamp i {ka} reklam rozmieszczonych równo wzdłuż toru. "
                             "Chcesz mieć wszystko gęściej? Zwiększ odstępy w zakładce Dekoracje.", []))
    spacing = ring.length / max(1, layout.gates)
    if spacing < 12.0:
        out.append(("uwaga", f"Bramki są co {spacing:.0f} m: to bardzo gęsto, zmniejsz liczbę bramek.", []))
    bend = min((_radius3(ring, ring.length - k) for k in range(2, 40, 2)), default=1e9)
    if bend < 20.0:
        out.append(("uwaga", f"Za linią startu (punkt 0) pola startowe zajmują około 36 m toru, a tam jest zakręt o promieniu {bend:.0f} m: auta na końcu stawki staną w zakręcie.", [0]))
    return out


def _radius3(ring: Ring, s: float) -> float:
    a, b, c = ring.pos(s - 1.0), ring.pos(s), ring.pos(s + 1.0)
    area2 = abs((b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]))
    return math.dist(a, b) * math.dist(b, c) * math.dist(c, a) / (2 * area2) if area2 > 1e-9 else 1e9


def mountain_mesh(layout: Layout, ring: Ring, base_z: float, template: bytes) -> "bytes | None":
    """A ring of hills in the distance (visual only): starts under the edge of the ground field and rises to a ragged crest."""
    level = int(layout.mountains)
    span = mountain_range(layout, ring)
    if level <= 0 or span is None:
        return None
    cx, cy = DOME_CENTER
    r_in, r_out = span
    na, nr = 96, 8
    rng = random.Random(zlib.crc32(layout.name.encode("utf-8")) ^ 0x4D4F554E)
    comps = [(k, rng.uniform(0.5, 1.0) / math.sqrt(k), rng.uniform(0.0, 2 * math.pi)) for k in (2, 3, 5, 8, 13)]
    norm = sum(a for _, a, _ in comps)
    peak = MOUNTAIN_PEAKS[min(level, 3)]
    pos: list[Vec3] = []
    for j in range(nr + 1):
        t = j / nr
        for i in range(na):
            ang = 2 * math.pi * i / na
            ridge = 0.35 + 0.65 * (0.5 + 0.5 * sum(a * math.sin(k * ang + ph) for k, a, ph in comps) / norm)
            smooth = t * t * (3 - 2 * t)
            z = base_z - 0.6 + peak * ridge * smooth ** 1.3 + rng.uniform(-0.05, 0.05) * peak * t
            r = r_in + (r_out - r_in) * t
            pos.append((cx + r * math.cos(ang), cy + r * math.sin(ang), z))
    tris: list[tuple[int, int, int]] = []
    for j in range(nr):
        for i in range(na):
            a, b = j * na + i, j * na + (i + 1) % na
            d, c = (j + 1) * na + i, (j + 1) * na + (i + 1) % na
            tris += [(a, d, c), (a, c, b)]
    nrm = [[0.0, 0.0, 0.0] for _ in pos]
    for a, b, c in tris:
        u = (pos[b][0] - pos[a][0], pos[b][1] - pos[a][1], pos[b][2] - pos[a][2])
        v = (pos[c][0] - pos[a][0], pos[c][1] - pos[a][1], pos[c][2] - pos[a][2])
        n = (u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0])
        for k in (a, b, c):
            for q in range(3):
                nrm[k][q] += n[q]
    normals: list[Vec3] = []
    for n in nrm:
        ln = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2) or 1.0
        normals.append((n[0] / ln, n[1] / ln, n[2] / ln))
    uv1 = [(0.05 * (p[0] + p[1]), 0.05 * (p[1] - p[0])) for p in pos]
    return G.build_mesh(template, pos, normals, uv1, [LIT_UV] * len(pos), tris)


def _spans(knot_s: list[float], length: float) -> list[float]:
    """Distance along the lap from every control point to the next one."""
    n = len(knot_s)
    return [((knot_s[(i + 1) % n] - knot_s[i]) % length) or length for i in range(n)]


def height_range(heights: list[float], knot_s: list[float], length: float, grade: float, i: int) -> tuple[float, float]:
    """The heights control point `i` may take (the others kept): within `grade` times the distance of both neighbours. A point
    close to its neighbours has a narrow range, a distant one a wide range (the editor shows it while the point is dragged)."""
    n = len(heights)
    d = _spans(knot_s, length)
    prev, nxt = heights[(i - 1) % n], heights[(i + 1) % n]
    dp, dn = d[(i - 1) % n], d[i]
    return max(prev - grade * dp, nxt - grade * dn), min(prev + grade * dp, nxt + grade * dn)


def fit_heights(heights: list[float], knot_s: list[float], length: float, grade: float, sweeps: int = 400) -> list[float]:
    """Heights changed as little as needed so that no two neighbouring control points differ by more than `grade` times their
    distance: the two points of a too steep pair move towards each other by the same amount."""
    n = len(heights)
    d = _spans(knot_s, length)
    out = [float(h) for h in heights]
    for _ in range(sweeps):
        moved = False
        for i in range(n):
            j = (i + 1) % n
            diff = out[j] - out[i]
            excess = abs(diff) - grade * d[i]
            if excess > 1e-9:
                step = excess / 2 * (1 if diff > 0 else -1)
                out[i] += step
                out[j] -= step
                moved = True
        if not moved:
            break
    return out


def racing_offsets(ring: "Ring", limit: float, n: int, sweeps: int = 1500) -> list[float]:
    """Lateral offset (m, left positive) at `n` places of the shortest path through the corridor of +- `limit` around the centre
    line: every point is moved to the middle of its two neighbours and kept inside the corridor, until the path is taut. It
    cuts the corners: outside before the corner, inside at the apex, outside after it."""
    cen, nrm = [], []
    for k in range(n):
        x, y, tx, ty = ring.at(k * ring.length / n)
        cen.append((x, y))
        nrm.append((-ty, tx))
    lat = [0.0] * n
    for _ in range(sweeps):
        for i in range(n):
            a, b = (i - 1) % n, (i + 1) % n
            mx = (cen[a][0] + nrm[a][0] * lat[a] + cen[b][0] + nrm[b][0] * lat[b]) / 2 - cen[i][0]
            my = (cen[a][1] + nrm[a][1] * lat[a] + cen[b][1] + nrm[b][1] * lat[b]) / 2 - cen[i][1]
            lat[i] = max(-limit, min(limit, mx * nrm[i][0] + my * nrm[i][1]))
    return lat


def set_gates(n: int) -> None:
    """The number of regular gates of the layout being built (module wide, read by the road, decoration and meta builders)."""
    global GATES, GATE_SHIFT
    if not 4 <= n <= 16:
        raise ValueError(f"{n} gates: the originals have 7 to 16, this generator 4 to 16")
    GATES = n
    GATE_SHIFT = []


GATE_SHIFT: list[float] = []       # per gate: shift (m) along the lap away from the crossings (`compute_gate_shifts`)


def gate_s(length: float, k: int) -> float:
    """Arc length of gate number k + 1 (k = 0 is the start line, whose middle is the middle of the start stripe)."""
    return STRIPE_T / 2 + k * length / GATES + (GATE_SHIFT[k] if k < len(GATE_SHIFT) else 0.0)


def road_svals(length: float) -> list[float]:
    """Arc lengths of the road sections: [0, STRIPE_T] is the start stripe, then about 1 m steps with a section of GATE_TAPE_T
    centred on every other gate, the last one is the lap length."""
    out = [0.0, STRIPE_T]
    pos = STRIPE_T
    for a, b in [(gate_s(length, k) - GATE_TAPE_T / 2, gate_s(length, k) + GATE_TAPE_T / 2) for k in range(1, GATES)] + [(length, length)]:
        m = max(1, math.ceil((a - pos) / 1.0))
        out += [pos + (a - pos) * j / m for j in range(1, m + 1)]
        if b > a:
            out.append(b)
        pos = b
    return out


def section_kinds(sv: list[float], length: float) -> list[int]:
    """Sub-material of every road section: 1 start stripe, TAPE_SUB check tape at a gate, 0 asphalt."""
    tapes = [gate_s(length, k) for k in range(1, GATES)]
    kinds = []
    for i in range(len(sv) - 1):
        mid = (sv[i] + sv[i + 1]) / 2
        kinds.append(1 if mid < STRIPE_T else TAPE_SUB if any(abs(mid - s) < GATE_TAPE_T / 2 for s in tapes) else 0)
    return kinds


def _surface_normal(tx: float, ty: float, dz: float) -> Vec3:
    """Unit normal of a road that climbs `dz` per metre along the heading (tx, ty) and is level across."""
    n = math.sqrt(1.0 + dz * dz)
    return -dz * tx / n + 0.0, -dz * ty / n + 0.0, 1.0 / n       # + 0.0 turns -0.0 into 0.0 (flat roads stay byte identical)


def _quad_normal(q: list[Vec3]) -> Vec3:
    """Upward unit normal of a quad given counter clockwise seen from above."""
    e1 = (q[1][0] - q[0][0], q[1][1] - q[0][1], q[1][2] - q[0][2])
    e2 = (q[3][0] - q[0][0], q[3][1] - q[0][1], q[3][2] - q[0][2])
    n = (e1[1] * e2[2] - e1[2] * e2[1], e1[2] * e2[0] - e1[0] * e2[2], e1[0] * e2[1] - e1[1] * e2[0])
    ln = math.sqrt(n[0] ** 2 + n[1] ** 2 + n[2] ** 2) or 1.0
    n = (n[0] / ln, n[1] / ln, n[2] / ln)
    return n if n[2] >= 0 else (-n[0], -n[1], -n[2])


class Hills:
    """The ground around a lap with hills (`ring.hilly`). For every road section (station) and side (0 right, 1 left) it holds the
    lateral distance from the centre line where the flat shoulder ends (`shoulder`) and where the embankment reaches the field
    (`foot`). The room is limited by the inside of tight corners (0.9 of the radius) and by other parts of the lap (half the
    distance); where that is not enough the embankment becomes steep and a warning is given. For a flat lap nothing is built."""

    def __init__(self, layout: Layout, ring: Ring):
        self.ring = ring
        self.on = ring.hilly
        self.w2 = layout.width / 2
        self.off = self.w2 + layout.fence_gap if layout.walls else self.w2 + 1.0
        self.sv = road_svals(ring.length)
        zmin = min((ring.z(k * 0.5) for k in range(int(ring.length * 2))), default=0.0)
        self.zf = min(0.0, zmin) + GROUND_Z          # field level: under the lowest part of the road
        self.warnings: list[str] = []
        n = len(self.sv)
        m = n - 1                                    # distinct stations: the last one is the start again
        self.shoulder = [[0.0, 0.0] for _ in range(n)]
        self.foot = [[0.0, 0.0] for _ in range(n)]
        self.near: list[tuple[float, float, float]] = []
        self.bridge = [in_zone(ring.bridge_zones, s, ring.length) for s in self.sv]     # stations on a bridge deck (grass up to `shoulder`, no embankment between them)
        if not self.on:
            return
        length = ring.length
        self.near = [(*ring.pos(float(k)), float(k)) for k in range(int(length))]
        zlap = [ring.z(float(k)) for k in range(int(length))]
        caps = []
        for s in self.sv[:m]:
            x, y = ring.pos(s)
            z_s = ring.z(s)
            d_other = min((math.hypot(x - px, y - py) for px, py, sk in self.near
                           if min(abs(sk - s) % length, length - abs(sk - s) % length) > 45.0 and abs(zlap[int(sk)] - z_s) < 0.8), default=1e9)
            cap_o = 0.5 * d_other - 0.3
            p0, p2 = ring.pos(s - 2.0), ring.pos(s + 2.0)
            cross = (x - p0[0]) * (p2[1] - y) - (y - p0[1]) * (p2[0] - x)
            r = math.dist(p0, (x, y)) * math.dist((x, y), p2) * math.dist(p0, p2) / (2 * abs(cross)) if abs(cross) > 1e-9 else 1e9
            cap_in = 0.9 * r
            # the inside of a corner is the side the lap turns to: left turn (cross > 0) = left side
            caps.append((min(cap_o, cap_in) if cross < 0 else cap_o, min(cap_o, cap_in) if cross > 0 else cap_o))   # (right, left)
        smooth = [[min(caps[j % m][k] for j in range(i - 3, i + 4)) for k in (0, 1)] for i in range(m)]
        tight, steep = [], []
        edges = Edges(layout, ring)
        for i, s in enumerate(self.sv[:m]):
            z_sh = ring.z(s) + GROUND_Z
            zdiff = max(0.0, z_sh - self.zf)
            for k in (0, 1):
                cap = smooth[i][k]
                if cap < self.off + 0.3:
                    tight.append(s)                  # no room for the fence: it is left out there (`fence_ok`), the shoulder gets narrow
                edge = edges.w[i][k]
                cap = max(cap, edge + 0.3)
                sh = max(min(self.off + SHOULDER_EXTRA, cap - 0.2), edge + 0.1)
                foot = max(min(sh + max(E_MIN, E_SLOPE * zdiff), cap), sh + 0.15)
                self.shoulder[i][k], self.foot[i][k] = sh, foot
                if zdiff / (foot - sh) > 0.8:
                    steep.append(s)
        self.shoulder[m], self.foot[m] = list(self.shoulder[0]), list(self.foot[0])
        if tight:
            self.warnings.append(f"UWAGA: przy punktach kontrolnych {ctrl_list(ring, tight)} jest za mało miejsca na płot i pobocze (ciasny zakręt albo dwa odcinki blisko siebie): "
                                 "płot jest tam pominięty, a skarpa jest wąska")
        if steep:
            self.warnings.append(f"UWAGA: przy punktach kontrolnych {ctrl_list(ring, steep)} skarpa jest bardziej stroma niż 40 stopni: obniż tam drogę albo daj jej więcej miejsca")

    def station(self, s: float) -> int:
        i = bisect.bisect_right(self.sv, s % self.ring.length) - 1
        return max(0, min(i, len(self.sv) - 2))

    def terrain_z(self, x: float, y: float) -> float:
        """Height of the visible ground at a point (flat tracks: the field)."""
        if not self.on:
            return GROUND_Z
        d, c, s = min(((math.hypot(x - px, y - py), (px, py), sk) for px, py, sk in self.near), key=lambda t: t[0])
        _, _, tx, ty = self.ring.at(s)
        side = 1 if tx * (y - c[1]) - ty * (x - c[0]) > 0 else 0
        i = self.station(s)
        z_sh = self.ring.z(s) + GROUND_Z
        sh, ft = self.shoulder[i][side], self.foot[i][side]
        if d <= sh:
            return z_sh
        if d >= ft:
            return self.zf
        return self.zf + (z_sh - self.zf) * (ft - d) / (ft - sh)


# --- scene ---------------------------------------------------------------------------------------------------------------


def build_scene(layout: Layout, ring: Ring, donor_path: Path, report=None) -> G.GeomFso:
    g = G.GeomFso.load(donor_path)
    road_i, ground_i = g.find(ROAD_NODE), g.find(GROUND_NODE)
    road_tpl, road_mat, road_node = g.meshes[g.mesh_of(road_i)], g.mats[g.mesh_of(road_i)], bytes(g.nodes[road_i])
    ground_tpl, ground_mat, ground_node = g.meshes[g.mesh_of(ground_i)], g.mats[g.mesh_of(ground_i)], bytes(g.nodes[ground_i])
    grass_i = g.find(GRASS_NODE)
    grass_tpl, grass_mat, grass_node = g.meshes[g.mesh_of(grass_i)], g.mats[g.mesh_of(grass_i)], bytes(g.nodes[grass_i])
    lm = lightmap_uv_fn(layout, ring)
    fence_tpl = _template(g, FENCE_NODES) if layout.walls else None
    curb_tpl = _template(g, (CURB_NODE,)) if layout.curbs else None
    prefabs = make_prefabs(g, LIT_UV)
    g.remove([nm for i, nm in enumerate(g.names()) if G.node_type(g.nodes[i]) == 6 and nm not in PROTECTED])

    w2 = layout.width / 2
    sv = road_svals(ring.length)
    edges = Edges(layout, ring)
    hills = ring.hills or Hills(layout, ring)
    kinds = section_kinds(sv, ring.length)
    smp = [ring.at(s) for s in sv]
    pos, nrm, uv1, uv2, tris, sub = [], [], [], [], [], []
    for i in range(len(sv) - 1):
        x0, y0, tx0, ty0 = smp[i]
        x1, y1, tx1, ty1 = smp[i + 1]
        base = len(pos)
        za, dza = ring._height(sv[i])
        zb, dzb = ring._height(sv[i + 1])
        if in_zone(ring.level_zones, sv[i], ring.length):
            za += LEVEL_LIFT
        if in_zone(ring.level_zones, sv[i + 1], ring.length):
            zb += LEVEL_LIFT
        (wr0, wl0), (wr1, wl1) = edges.w[i], edges.w[i + 1]
        pos += [(x0 + ty0 * wr0, y0 - tx0 * wr0, za), (x1 + ty1 * wr1, y1 - tx1 * wr1, zb),
                (x1 - ty1 * wl1, y1 + tx1 * wl1, zb), (x0 - ty0 * wl0, y0 + tx0 * wl0, za)]       # R0, R1, L1, L0
        na, nb = _surface_normal(tx0, ty0, dza), _surface_normal(tx1, ty1, dzb)
        nrm += [na, nb, nb, na]
        v0, v1 = STRIPE_V if kinds[i] == 1 else (0.0, 1.0) if kinds[i] == TAPE_SUB else (sv[i] / V_TILE, sv[i + 1] / V_TILE)
        uv1 += [(1.0, v0), (1.0, v1), (0.0, v1), (0.0, v0)]
        deck = in_zone(ring.bridge_zones, sv[i], ring.length) and in_zone(ring.bridge_zones, sv[i + 1], ring.length)
        uv2 += [LIT_UV] * 4 if deck else [lm(p[0], p[1]) for p in pos[base:base + 4]]      # (the shadow of a deck falls on the road below, not on the deck)
        tris += [(base, base + 1, base + 2), (base, base + 2, base + 3)]
        sub += [kinds[i]] * 2
        if deck:
            # A deck of full width: the road, grass strips (ground mesh) up to `hills.shoulder` (the fence, or 1 m without one), and
            # the thickness of the slab at that width (both sides and the underside). Without a fence the edge carries a parapet.
            rx, ry = ty0, -tx0
            sr0, sl0 = max(hills.shoulder[i][0], wr0), max(hills.shoulder[i][1], wl0)
            sr1, sl1 = max(hills.shoulder[i + 1][0], wr1), max(hills.shoulder[i + 1][1], wl1)
            r0, r1 = (x0 + ty0 * sr0, y0 - tx0 * sr0, za), (x1 + ty1 * sr1, y1 - tx1 * sr1, zb)
            l1, l0 = (x1 - ty1 * sl1, y1 + tx1 * sl1, zb), (x0 - ty0 * sl0, y0 + tx0 * sl0, za)

            def up(p: Vec3, h: float) -> Vec3:
                return p[0], p[1], p[2] + h

            def out(p: Vec3, d: float) -> Vec3:
                return p[0] + rx * d, p[1] + ry * d, p[2]

            faces = [((up(r0, -DECK_T), up(r1, -DECK_T), r1, r0), (rx, ry, 0.0)), ((up(l1, -DECK_T), up(l0, -DECK_T), l0, l1), (-rx, -ry, 0.0)),
                     ((up(r0, -DECK_T), up(l0, -DECK_T), up(l1, -DECK_T), up(r1, -DECK_T)), (0.0, 0.0, -1.0))]
            if not layout.walls:
                ri0, ri1, li0, li1 = out(r0, -PARAPET_T), out(r1, -PARAPET_T), out(l0, PARAPET_T), out(l1, PARAPET_T)
                faces += [((r0, r1, up(r1, PARAPET_H), up(r0, PARAPET_H)), (rx, ry, 0.0)),                       # right parapet: outer face, inner face, top
                          ((ri1, ri0, up(ri0, PARAPET_H), up(ri1, PARAPET_H)), (-rx, -ry, 0.0)),
                          ((up(ri0, PARAPET_H), up(r0, PARAPET_H), up(r1, PARAPET_H), up(ri1, PARAPET_H)), (0.0, 0.0, 1.0)),
                          ((l1, l0, up(l0, PARAPET_H), up(l1, PARAPET_H)), (-rx, -ry, 0.0)),                     # left parapet
                          ((li0, li1, up(li1, PARAPET_H), up(li0, PARAPET_H)), (rx, ry, 0.0)),
                          ((up(l0, PARAPET_H), up(li0, PARAPET_H), up(li1, PARAPET_H), up(l1, PARAPET_H)), (0.0, 0.0, 1.0))]
            # An abutment at both ends of the deck: a wall across the whole corridor from the field up to the deck, its corners on the
            # embankment slopes (so it closes the space under the deck exactly), drawn from both sides.
            prev_in = in_zone(ring.bridge_zones, sv[i - 1] if i > 0 else sv[-2], ring.length)
            next_in = in_zone(ring.bridge_zones, sv[i + 2] if i + 2 < len(sv) else sv[1], ring.length)

            def abutment(idx: int, z: float) -> list:
                x, y, tx, ty = smp[idx]
                sr, sl = max(hills.shoulder[idx][0], edges.w[idx][0]), max(hills.shoulder[idx][1], edges.w[idx][1])
                fr, fl = max(hills.foot[idx][0], sr), max(hills.foot[idx][1], sl)
                q = ((x - ty * fl, y + tx * fl, hills.zf), (x + ty * fr, y - tx * fr, hills.zf), (x + ty * sr, y - tx * sr, z), (x - ty * sl, y + tx * sl, z))
                return [(q, (-tx, -ty, 0.0)), (q[::-1], (tx, ty, 0.0))]

            if hills.on and not prev_in:
                faces += abutment(i, za)
            if hills.on and not next_in:
                faces += abutment(i + 1, zb)
            for quad, normal in faces:
                b = len(pos)
                pos.extend(quad)
                nrm.extend([normal] * 4)
                uv1.extend([(0.45, 0.45), (0.55, 0.45), (0.55, 0.55), (0.45, 0.55)])      # (the inside of the asphalt texture: its edges carry the white lines)
                uv2.extend([LIT_UV] * 4)
                tris += [(b, b + 1, b + 2), (b, b + 2, b + 3)]
                sub += [0, 0]
    if layout.grid_marks:
        # a bracket (sub-material 2, `WE_startpos_A`) at the front end of every grid slot, 1 cm above the road
        for idx in range(GRID_SLOTS):
            s = STRIPE_T / 2 - (2.2 + idx * 1.088)
            lat = 0.7 if idx % 2 == 0 else -0.7
            cx, cy = ring.offset(s + GRID_MARK_AHEAD, lat)
            _, _, tx, ty = ring.at(s)
            nx, ny = -ty, tx
            z = ring.z(s) + GRID_MARK_LIFT
            normal = _surface_normal(tx, ty, ring.dz(s))
            u0, u1, v0, v1 = GRID_MARK_UV
            if GRID_MARK_FLIP:
                v0, v1 = v1, v0
            base = len(pos)
            # front left, rear left, rear right, front right (counter clockwise seen from above)
            for a, b, u, v in ((1, 1, u0, v1), (-1, 1, u0, v0), (-1, -1, u1, v0), (1, -1, u1, v1)):
                pos.append((cx + tx * a * GRID_MARK_L / 2 + nx * b * GRID_MARK_W / 2, cy + ty * a * GRID_MARK_L / 2 + ny * b * GRID_MARK_W / 2, z))
                nrm.append(normal)
                uv1.append((u, v))
                uv2.append(lm(*pos[-1][:2]))
            tris += [(base, base + 1, base + 2), (base, base + 2, base + 3)]
            sub += [GRID_MARK_SUB] * 2
    # The donor's road mesh lists its triangles sorted by sub-material (315 asphalt, 2 start stripe, 20 tape). With the stripe and
    # the tape between asphalt triangles the game drew them with the asphalt texture (owner's test), so sort the same way.
    order = sorted(range(len(tris)), key=lambda t: sub[t])
    tris, sub = [tris[t] for t in order], [sub[t] for t in order]
    road = G.build_mesh(road_tpl, pos, nrm, uv1, uv2, tris, sub)

    xs = [p[0] for p in ring.dense]
    ys = [p[1] for p in ring.dense]
    gx0, gx1, gy0, gy1 = min(xs) - GROUND_MARGIN, max(xs) + GROUND_MARGIN, min(ys) - GROUND_MARGIN, max(ys) + GROUND_MARGIN
    # grass: a field of small cells 1.5 cm under the road (a few huge triangles made the lighting drift with the camera)
    def guv(x: float, y: float) -> Vec2:
        k, c1, c2 = GRASS_UV
        return k * (x + y) + c1, k * (y - x) + c2

    gz = hills.zf if hills.on else GROUND_Z
    zs = [ring.z(s) for s in sv]
    nx, ny = math.ceil((gx1 - gx0) / FIELD_CELL), math.ceil((gy1 - gy0) / FIELD_CELL)
    gpos: list[Vec3] = [(gx0 + (gx1 - gx0) * i / nx, gy0 + (gy1 - gy0) * j / ny, gz) for j in range(ny + 1) for i in range(nx + 1)]
    gnrm: list[Vec3] = [(0.0, 0.0, 1.0)] * len(gpos)
    gtris: list[tuple[int, int, int]] = []
    for j in range(ny):
        for i in range(nx):
            a = j * (nx + 1) + i
            gtris += [(a, a + 1, a + nx + 2), (a, a + nx + 2, a + nx + 1)]
    flags = curb_flags(smp) if layout.curbs else [""] * (len(sv) - 1)
    deck_vtx: set[int] = set()                  # grass vertices on a deck: no lightmap shadow (the deck's own shadow falls on the road below)

    def edge_pt(idx: int, side: int, d: float, z: float) -> Vec3:
        """Point `d` metres outside the road edge at station idx and height z; side +1 left, -1 right."""
        x, y, tx, ty = smp[idx]
        lat = side * (edges.w[idx][1 if side > 0 else 0] + d)
        return x - ty * lat, y + tx * lat, z

    cpos: list[Vec3] = []
    cuv: list[Vec2] = []
    ctris: list[tuple[int, int, int]] = []
    for i in range(len(sv) - 1):
        for side in (-1, 1):
            if flags[i] != ("L" if side > 0 else "R"):
                continue
            edge = [edge_pt(i, side, 0.0, zs[i]), edge_pt(i + 1, side, 0.0, zs[i + 1])]
            far = [edge_pt(i, side, CURB_W, zs[i]), edge_pt(i + 1, side, CURB_W, zs[i + 1])]
            cq = [far[0], far[1], edge[1], edge[0]] if side < 0 else [edge[0], edge[1], far[1], far[0]]
            b = len(cpos)
            cpos += cq
            v0, v1 = sv[i] / CURB_TILE, sv[i + 1] / CURB_TILE
            cuv += [(0.0, v0), (0.0, v1), (1.0, v1), (1.0, v0)] if side < 0 else [(1.0, v0), (1.0, v1), (0.0, v1), (0.0, v0)]
            ctris += [(b, b + 1, b + 2), (b, b + 2, b + 3)]
    if hills.on:
        # shoulder (flat across, at road height - 1.5 cm) and embankment (down to the field) on both sides, from the same
        # stations as the road, so every edge is shared
        for i in range(len(sv) - 1):
            bridged = hills.bridge[i] and hills.bridge[i + 1]      # on a deck only the flat strip beside the road (no embankment under it)
            for side in (-1, 1):
                k = 1 if side > 0 else 0

                def rows(idx: int) -> list[Vec3]:
                    x, y, tx, ty = smp[idx]
                    z_sh = zs[idx] + GROUND_Z
                    out = []
                    for lat, z in ((edges.w[idx][k], z_sh), (hills.shoulder[idx][k], z_sh), (hills.foot[idx][k], hills.zf)):
                        lat_s = side * lat
                        out.append((x - ty * lat_s, y + tx * lat_s, z))
                    return out

                a, b = rows(i), rows(i + 1)
                for j in ((0,) if bridged else (0, 1)):
                    inner, outer = [a[j], b[j]], [a[j + 1], b[j + 1]]
                    quad = [outer[0], outer[1], inner[1], inner[0]] if side < 0 else [inner[0], inner[1], outer[1], outer[0]]
                    base = len(gpos)
                    if bridged:
                        deck_vtx.update(range(base, base + 4))
                    gpos += quad
                    gnrm += [_quad_normal(quad)] * 4
                    gtris += [(base, base + 1, base + 2), (base, base + 2, base + 3)]
    guvs = [guv(p[0], p[1]) for p in gpos]
    ground = G.build_mesh(grass_tpl, gpos, gnrm, guvs, [LIT_UV if k in deck_vtx else lm(p[0], p[1]) for k, p in enumerate(gpos)], gtris)

    g.add("m_ground", ground, grass_mat, grass_node)
    mountains = mountain_mesh(layout, ring, gz, grass_tpl)
    if mountains is not None:
        g.add("m_mountains", mountains, grass_mat, grass_node)
    g.add("m_road", road, road_mat, road_node)
    if curb_tpl is not None and cpos:
        curb = G.build_mesh(curb_tpl[1], cpos, [(0.0, 0.0, 1.0)] * len(cpos), cuv, [lm(p[0], p[1]) for p in cpos], ctris)
        g.add("m_curb", curb, curb_tpl[2], curb_tpl[0])
    # The fence is see-through (alpha) and written to the depth buffer as a whole quad, so everything behind it must be drawn
    # before it, as in the donor where the fences are the last nodes: decorations first, the fence last.
    plan = decor_plan(layout, ring)
    if report is not None:
        report.collect(report.objects, plan)
    add_decor(g, plan, prefabs)
    if fence_tpl is not None:
        fpos: list[Vec3] = []
        fnrm: list[Vec3] = []
        fuv: list[Vec2] = []
        ftris: list[tuple[int, int, int]] = []
        for quad, (sa, sb) in fence_quads(layout, ring, GROUND_Z):
            dx, dy = quad[1][0] - quad[0][0], quad[1][1] - quad[0][1]
            ln = math.hypot(dx, dy) or 1.0
            b = len(fpos)
            fpos += list(quad)
            # lighting normal: mostly up, tilted towards the road side (left of a -> b), so the fence is not dark when it turns from the sun
            fnrm += [(-dy / ln * 0.447, dx / ln * 0.447, 0.894)] * 4
            full = FENCE_Z1 - GROUND_Z
            ua, ub = 1.0 - min(1.0, (quad[0][2] - quad[3][2]) / full), 1.0 - min(1.0, (quad[1][2] - quad[2][2]) / full)
            fuv += [(ua, sa / FENCE_TILE), (ub, sb / FENCE_TILE), (1.0, sb / FENCE_TILE), (1.0, sa / FENCE_TILE)]
            ftris += [(b, b + 1, b + 2), (b, b + 2, b + 3)]
            if FENCE_DOUBLE_SIDED:
                # the same quad again with the opposite winding, so that the wire mesh also shows from outside (the game culls
                # back faces); the lighting normal turns to the outside
                b2 = len(fpos)
                fpos += list(quad)
                fnrm += [(dy / ln * 0.447, -dx / ln * 0.447, 0.894)] * 4
                fuv += [(ua, sa / FENCE_TILE), (ub, sb / FENCE_TILE), (1.0, sb / FENCE_TILE), (1.0, sa / FENCE_TILE)]
                ftris += [(b2, b2 + 2, b2 + 1), (b2, b2 + 3, b2 + 2)]
        fence = G.build_mesh(fence_tpl[1], fpos, fnrm, fuv, None, ftris)
        if FENCE_NO_ZWRITE:
            # The fence is see-through but wrote the depth of its whole quad, so the fence on the other side of the track was
            # hidden behind the near one (owner's test). The game skips the depth write for meshes with flag bit 0.
            fence = G.with_flags(fence, set_bits=G.MESH_NO_ZWRITE)
        g.add("m_fence", fence, fence_tpl[2], fence_tpl[0])
    return g


# --- decorations ---------------------------------------------------------------------------------------------------------
#
# The meshes of the donor scene are in world coordinates (the node records carry no transform), so an object is copied by
# rewriting its vertices (`G.transform_mesh`). A "prefab" is the meshes of one object: an ad board (one quad), a lamp post, or a
# tree (the trunk plus the crossed crown planes around it).


@dataclass
class Prefab:
    parts: list[tuple[bytes, bytes, bytes]]     # node record, mesh, material record
    src: Vec3                                   # anchor in the donor scene: x, y of the object, z of its lowest point
    yaw0: float                                 # direction the front of the object faces in the donor scene
    billboard: bool = False                     # a part has the billboard bits (0x02 / 0x04) in its header flags: the game turns
                                                # it to the camera itself, so a copy must not be rotated (it then faces the wrong way)


@dataclass
class Placement:
    kind: str       # "ad", "tree" or "lamp"
    x: float
    y: float
    face: float     # direction (radians) the front looks to; trees: a random turn
    scale: float
    variant: int
    z: float = 0.0  # height of the ground where it stands (trees) or the reference its own height is added to (ads, lamps)


# The engine crashed while loading a scene with 2118 nodes (a track with a tree every metre: 1804 tree parts); the donor tracks have up to 512 nodes
# and a custom track with 544 works. The decorations of one track are therefore kept within this many nodes (every object is one or more nodes).
DECOR_NODE_BUDGET = 560
TREE_PARTS = (14, 15, 15, 16, 14, 15, 15, 15)       # nodes of the donor's eight trees (high detail; low detail has fewer), indexed by `variant % 8`
PART_COUNT = {"ad": 1, "lamp": 1, "cone": 1, "light": 2}


def decor_nodes(pl: "Placement") -> int:
    return TREE_PARTS[pl.variant % len(TREE_PARTS)] if pl.kind == "tree" else PART_COUNT.get(pl.kind, 1)


def fit_decor_budget(plan: list["Placement"], ring: "Ring") -> list["Placement"]:
    """Keeps the decorations within DECOR_NODE_BUDGET nodes. Cones and start lights (gates, collision) always stay; lamps may take 15 % of the
    rest, ad boards 35 % of what is then left, trees the remainder. A kind that does not fit is thinned evenly along the track.
    The numbers (kind: found, kept, nodes found, nodes kept) are left in `ring._decor_cut` for `analyze`."""
    keep = {i for i, p in enumerate(plan) if p.kind in ("cone", "light")}
    budget = DECOR_NODE_BUDGET - sum(decor_nodes(plan[i]) for i in keep)
    info: dict[str, tuple[int, int, int, int]] = {}
    for kind, share in (("lamp", 0.15), ("ad", 0.35), ("tree", 1.0)):
        idx = [i for i, p in enumerate(plan) if p.kind == kind]
        total = sum(decor_nodes(plan[i]) for i in idx)
        cap = max(0.0, budget * share)
        chosen = idx
        if total > cap:
            ratio = cap / total
            chosen = [i for k, i in enumerate(idx) if int((k + 1) * ratio) > int(k * ratio)]
            while chosen and sum(decor_nodes(plan[i]) for i in chosen) > cap:
                chosen.pop()
        used = sum(decor_nodes(plan[i]) for i in chosen)
        info[kind] = (len(idx), len(chosen), total, used)
        keep.update(chosen)
        budget -= used
    ring._decor_cut = info                      # type: ignore[attr-defined]
    return [p for i, p in enumerate(plan) if i in keep]


def _prefab_of(g: G.GeomFso, indices: list[int], anchor_index: int | None = None) -> Prefab:
    parts, pts, nrm = [], [], []
    for i in indices:
        m = g.meshes[g.mesh_of(i)]
        parts.append((bytes(g.nodes[i]), m, g.mats[g.mesh_of(i)]))
        d = G.decode_mesh(m)
        pts += d["pos"]
        nrm += d["nrm"]
    anchor = pts if anchor_index is None else G.decode_mesh(g.meshes[g.mesh_of(anchor_index)])["pos"]
    cx = (min(p[0] for p in anchor) + max(p[0] for p in anchor)) / 2
    cy = (min(p[1] for p in anchor) + max(p[1] for p in anchor)) / 2
    ax, ay = sum(n[0] for n in nrm), sum(n[1] for n in nrm)
    yaw0 = math.atan2(ay, ax) if math.hypot(ax, ay) > 0.1 * max(1, len(nrm)) else 0.0
    billboard = any(G.decode_mesh(p[1])["flags"] & 0x06 for p in parts)
    return Prefab(parts, (cx, cy, min(p[2] for p in anchor)), yaw0, billboard)


def make_prefabs(g: G.GeomFso, uv2: Vec2 | None = None) -> dict[str, list[Prefab]]:
    """Ad boards, lamp posts and trees of the donor scene (before it is stripped). `uv2`: the shadow map spot for objects that
    carry one (the cones): the donor's spots are baked for its own places and some are dark, e.g. a cone in a tree shadow."""
    mesh_nodes = [i for i in g.with_mesh()]
    names = {i: G.node_name(g.nodes[i]) for i in mesh_nodes}
    out: dict[str, list[Prefab]] = {"ad": [], "tree": [], "lamp": [], "cone": [], "light": []}
    for i in mesh_nodes:
        if names[i].startswith("m_reclame"):
            out["ad"].append(_prefab_of(g, [i]))
        elif names[i].startswith("m_lantarenpaal"):
            out["lamp"].append(_prefab_of(g, [i]))
        elif names[i].startswith("m_pilon"):
            xs = [p[0] for p in G.decode_mesh(g.meshes[g.mesh_of(i)])["pos"]]
            if max(xs) - min(xs) >= 0.7:                       # the donor has cones of two sizes, 0.54 and 0.75 m wide: the bigger ones
                cone = _prefab_of(g, [i])
                if uv2 is not None:
                    cone.parts = [(node, G.set_uv2(mesh, uv2), mat) for node, mesh, mat in cone.parts]
                out["cone"].append(cone)
    # start light: the lamp post (`m_stoplicht*`, sub-materials `rood`, `oranje`, `groen` that the game switches by name) with its foot
    feet = [i for i in mesh_nodes if names[i].startswith("m_stoponder")]
    for i in mesh_nodes:
        if names[i].startswith("m_stoplicht"):
            c = _prefab_of(g, [i]).src
            foot = min(feet, key=lambda f: math.dist(c[:2], _prefab_of(g, [f]).src[:2]), default=None)
            if foot is not None and math.dist(c[:2], _prefab_of(g, [foot]).src[:2]) < 2.0:
                out["light"].append(_prefab_of(g, [i, foot]))
    trunks = [i for i in mesh_nodes if names[i].startswith("m_stam")]
    crowns: dict[int, list[int]] = {t: [] for t in trunks}
    for i in mesh_nodes:
        if not names[i].startswith("m_Plane"):
            continue
        pts = G.decode_mesh(g.meshes[g.mesh_of(i)])["pos"]
        cx, cy = sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts)
        best = min(trunks, key=lambda t: math.dist((cx, cy), _prefab_of(g, [t]).src[:2]), default=None)
        if best is not None and math.dist((cx, cy), _prefab_of(g, [best]).src[:2]) < 8.0:
            crowns[best].append(i)
    for t in trunks:
        out["tree"].append(_prefab_of(g, [t] + crowns[t], anchor_index=t))
    return out


def decor_plan(layout: Layout, ring: Ring, *, sides=None) -> list[Placement]:
    """Where the decorations stand. Deterministic for a track name (the same plan for every detail level)."""
    import random

    rng = random.Random(zlib.crc32(layout.name.encode("utf-8")))
    cfg = {**DECOR_DEFAULT, **layout.decor}
    hills_on = bool(ring.hills and ring.hills.on)
    layouts = sides or {1:layout,-1:layout}
    offsets = {side:layout.width / 2 + item.fence_gap for side,item in layouts.items()}
    length = ring.length
    near = [ring.pos(float(k)) for k in range(int(length))]

    def clear(x: float, y: float, dist: float) -> bool:
        return all(math.hypot(x - px, y - py) >= dist for px, py in near)

    plan: list[Placement] = []
    if cfg.get("ads") and layout.walls:
        corridor = getattr(ring,'corridor',None)
        n = max(1, int(length / cfg["ads"]))
        k = 0
        for side in (1, -1):
            off = offsets[side]
            for i in range(n):
                s = (i + (0.5 if side > 0 else 0.0)) * length / n
                if corridor:
                    off = corridor.offset(s,side)
                x, y, tx, ty = ring.at(s)
                lat = side * (off - 0.03)                                    # on the fence, a little towards the road
                face = math.atan2(-tx, ty) if side > 0 else math.atan2(tx, -ty)  # looks at the road
                under = deck_underside(layout, ring, x - ty * lat, y + tx * lat) if ring.bridge_zones else None
                allowed = corridor.enabled(s,side) if corridor else fence_ok(layouts[side], ring, s, side)
                if allowed and not (under is not None and under > ring.z(s) + 0.4):
                    plan.append(Placement("ad", x - ty * lat, y + tx * lat, face, 1.0, k, (ring.z(s) + GROUND_Z) if hills_on else 0.0))
                k += 1
    if cfg.get("trees"):
        n = max(1, int(length / cfg["trees"]))
        for i in range(n):
            for side in (1, -1):
                if rng.random() < 0.3:
                    continue
                s = (i + rng.random()) * length / n
                off = offsets[side]
                px, py = ring.offset(s, side * (off + rng.uniform(3.5, 11.0)))
                if not clear(px, py, off + 3.0):
                    continue
                if any(math.hypot(px - q.x, py - q.y) < 5.0 for q in plan if q.kind == "tree"):
                    continue
                plan.append(Placement("tree", px, py, rng.uniform(0.0, 2 * math.pi), rng.uniform(0.8, 1.3), rng.randrange(1000),
                                      ring.hills.terrain_z(px, py) if hills_on else GROUND_Z))
    if cfg.get("lamps"):
        n = max(1, int(length / cfg["lamps"]))
        for i in range(n):
            side = 1 if i % 2 == 0 else -1
            off = offsets[side]
            s = (i + 0.5) * length / n
            px, py = ring.offset(s, side * (off + 0.8))
            if clear(px, py, off + 0.5):
                cx, cy = ring.pos(s)
                plan.append(Placement("lamp", px, py, math.atan2(cy - py, cx - px), 1.0, i, ring.hills.terrain_z(px, py) if hills_on else 0.0))
    # no random numbers below, so the plan above does not change when these are switched on or off
    if cfg.get("cones"):                                    # a cone on both ends of gates 2 .. GATES, beside the road edge
        for k in range(1, GATES):
            s = gate_s(length, k)
            for side in (1, -1):
                px, py = ring.offset(s, side * (layout.width / 2 + CONE_OFFSET))
                plan.append(Placement("cone", px, py, 0.0, 1.0, 2 * k + (side > 0), ring.z(s) + GROUND_Z))
    if cfg.get("lights"):                                   # start lights on both sides of the start line and of the last gate
        for n, (k, side) in enumerate(((0, 1), (0, -1), (GATES - 1, 1), (GATES - 1, -1))):
            s = gate_s(length, k)
            px, py = ring.offset(s, side * (layout.width / 2 + LIGHT_OFFSET))
            plan.append(Placement("light", px, py, 0.0, 1.0, n, ring.z(s) + GROUND_Z))
    return fit_decor_budget(plan, ring)


def add_decor(g: G.GeomFso, plan: list[Placement], prefabs: dict[str, list[Prefab]]) -> int:
    count = 0
    for n, pl in enumerate(plan):
        options = prefabs.get(pl.kind) or []
        if not options:
            continue
        pf = options[pl.variant % len(options)]
        yaw = 0.0 if pf.billboard or pl.kind in ("cone", "light") else pl.face - pf.yaw0     # cones and lamp posts are round
        z = pl.z if pl.kind in ("tree", "cone", "light") else pl.z + pf.src[2]               # these stand on the ground at pl.z
        for k, (node, mesh, mat) in enumerate(pf.parts):
            g.add(f"d_{pl.kind[0]}{n:04d}_{k:02d}", G.transform_mesh(mesh, pf.src, (pl.x, pl.y, z), yaw, pl.scale), mat, node)
            count += 1
    return count


def _template(g: G.GeomFso, names: tuple[str, ...]) -> tuple[bytes, bytes, bytes]:
    """(node record, mesh, material record) of the first of `names` that the scene has."""
    for nm in names:
        if nm in g.names():
            i = g.find(nm)
            return bytes(g.nodes[i]), g.meshes[g.mesh_of(i)], g.mats[g.mesh_of(i)]
    raise ValueError(f"none of {names} in the donor scene")


def curb_flags(smp: list[tuple[float, float, float, float]]) -> list[str]:
    """Per road section: 'L' or 'R' when the section is part of a corner tighter than CURB_RADIUS (curb on the inside), else ''."""
    flags = []
    for i in range(len(smp) - 1):
        x0, y0, tx0, ty0 = smp[i]
        x1, y1, tx1, ty1 = smp[i + 1]
        seg = math.hypot(x1 - x0, y1 - y0)
        cross = max(-1.0, min(1.0, tx0 * ty1 - ty0 * tx1))
        ang = abs(math.asin(cross))
        r = seg / ang if ang > 1e-6 else 1e9
        flags.append(("L" if cross > 0 else "R") if r < CURB_RADIUS and seg > 0.6 else "")
    for i in range(1, len(flags) - 1):               # close one section gaps
        if not flags[i] and flags[i - 1] == flags[i + 1]:
            flags[i] = flags[i - 1]
    return flags


def fence_quads(layout: Layout, ring: Ring, z0: float, *, sides=None, height=FENCE_Z1) -> list[tuple[tuple[Vec3, Vec3, Vec3, Vec3], tuple[float, float]]]:
    """Fence sections on both sides: corners (a top, b top, b bottom, a bottom) in an order that makes the face look at the
    road (counter clockwise seen from the road), and the arc lengths of a and b."""
    m = max(8, math.ceil(ring.length / FENCE_STEP))
    sv = [ring.length * k / m for k in range(m + 1)]
    quads = []
    for side in (1, -1):
        flank = sides[side] if sides else layout
        off = layout.width / 2 + flank.fence_gap
        corridor = getattr(ring,'corridor',None)
        if corridor:
            spans = corridor.edges[side]
        else:
            pts = [ring.offset(s, side * off) for s in sv]
            spans = zip(sv,sv[1:],pts,pts[1:])
        for sp,sq,p,q in spans:
            if side > 0:                                  # the left fence must face right: walk against the direction of travel
                p, q, sp, sq = q, p, sq, sp
            zp, zq = ring.z(sp), ring.z(sq)               # the fence stands on the shoulder, which is level with the road
            if not corridor and not (fence_ok(flank, ring, sp, side) and fence_ok(flank, ring, sq, side)):
                continue                                  # inside of a tight corner or on another part of the road: no fence here
            tp, tq = zp + height, zq + height
            for pt, zb in ((p, zp), (q, zq)):             # under a bridge deck the top of the fence stops just below the deck
                under = deck_underside(layout, ring, pt[0], pt[1]) if ring.bridge_zones else None
                if under is not None and under > zb + 0.4:
                    if pt is p:
                        tp = min(tp, under - 0.03)
                    else:
                        tq = min(tq, under - 0.03)
            quads.append((((p[0], p[1], tp), (q[0], q[1], tq), (q[0], q[1], zq + z0), (p[0], p[1], zp + z0)), (sp, sq)))
    return quads


# --- collision -----------------------------------------------------------------------------------------------------------


def cone_polys(x: float, y: float, z: float) -> list[tuple[Vec3, Vec3, Vec3]]:
    """Triangles of the collision body of a cone (outward normals): base plate, body, cap."""
    rings = [[(x + r * math.cos(2 * math.pi * i / 8 + math.pi / 8), y + r * math.sin(2 * math.pi * i / 8 + math.pi / 8), z + h)
              for i in range(8)] for r, h in CONE_RINGS]
    out: list[tuple[Vec3, Vec3, Vec3]] = []
    for a, b in zip(rings, rings[1:]):
        for i in range(8):
            j = (i + 1) % 8
            out += [(a[i], a[j], b[j]), (a[i], b[j], b[i])]
    apex = (x, y, z + CONE_RINGS[-1][1])
    out += [(rings[-1][i], rings[-1][(i + 1) % 8], apex) for i in range(8)]
    return out


def box_polys(x: float, y: float, z0: float, z1: float, hx: float, hy: float) -> list[tuple[Vec3, Vec3, Vec3]]:
    """Triangles of an upright box (outward normals): four sides and the top."""
    c = [(x - hx, y - hy), (x + hx, y - hy), (x + hx, y + hy), (x - hx, y + hy)]
    out: list[tuple[Vec3, Vec3, Vec3]] = []
    for i in range(4):
        j = (i + 1) % 4
        a0, a1 = (c[i][0], c[i][1], z0), (c[j][0], c[j][1], z0)
        b0, b1 = (c[i][0], c[i][1], z1), (c[j][0], c[j][1], z1)
        out += [(a0, a1, b1), (a0, b1, b0)]
    top = [(p[0], p[1], z1) for p in c]
    out += [(top[0], top[1], top[2]), (top[0], top[2], top[3])]
    return out


def build_terrain(layout: Layout, ring: Ring) -> F.Fst:
    w2 = layout.width / 2
    sv = road_svals(ring.length)
    n = len(sv) - 1
    hills = ring.hills if ring.hills is not None else Hills(layout, ring)
    zs = [ring.z(s) for s in sv[:n]]
    verts: list[Vec3] = []
    edges = Edges(layout, ring)
    for i in range(n):
        x, y, tx, ty = ring.at(sv[i])
        wr, wl = edges.w[i]
        verts += [(x + ty * wr, y - tx * wr, zs[i]), (x - ty * wl, y + tx * wl, zs[i])]      # road edge: right, left
    tris = []
    for i in range(n):
        j = (i + 1) % n
        tris.append(F.make_tri(verts, (2 * i, 2 * j, 2 * j + 1), ROAD_INDEX))
        tris.append(F.make_tri(verts, (2 * i, 2 * j + 1, 2 * i + 1), ROAD_INDEX))
    xs = [p[0] for p in ring.dense]
    ys = [p[1] for p in ring.dense]
    gx0, gx1, gy0, gy1 = min(xs) - GROUND_MARGIN, max(xs) + GROUND_MARGIN, min(ys) - GROUND_MARGIN, max(ys) + GROUND_MARGIN
    if layout.walls:                                      # the collision copy of every fence quad, same corners and facing
        for quad, _ in fence_quads(layout, ring, FENCE_COLLISION_Z0):
            b = len(verts)
            verts += list(quad)
            tris.append(F.make_tri(verts, (b, b + 1, b + 2), FENCE_INDEX))
            tris.append(F.make_tri(verts, (b, b + 2, b + 3), FENCE_INDEX))
    for pl in decor_plan(layout, ring):                   # solid cones and start light posts, like the donor's
        if pl.kind == "cone":
            solids = [(cone_polys(pl.x, pl.y, pl.z), CONE_INDEX)]
        elif pl.kind == "light":
            solids = [(box_polys(pl.x, pl.y, pl.z + POST_FOOT[2], pl.z + POST_FOOT[3], POST_FOOT[0], POST_FOOT[1]), POST_FOOT_INDEX),
                      (box_polys(pl.x, pl.y, pl.z + POST_BOX[2], pl.z + POST_BOX[3], POST_BOX[0], POST_BOX[1]), POST_BOX_INDEX)]
        else:
            continue
        for polys, aux in solids:
            for a, b, c in polys:
                base = len(verts)
                verts += [a, b, c]
                tris.append(F.make_tri(verts, (base, base + 1, base + 2), aux))
    # grass: the whole plane except the road, flush with the road edge. The road and the grass never overlap, so the game
    # always finds exactly one surface under a wheel (with the grass 1.5 cm below the road it sometimes took the grass).
    zfc = hills.zf - GROUND_Z if hills.on else 0.0           # field height for the collision: level with the lowest road
    ring_idx: dict[tuple[int, int, int], int] = {}
    if hills.on:
        # shoulder (level with the road) and embankment (down to the field) on both sides, all with the grass index. Every
        # triangle is counter clockwise seen from above, so its normal points up.
        for i in range(n):
            x, y, tx, ty = ring.at(sv[i])
            for k in (0, 1):
                side = 1 if k else -1
                for r, (lat, z) in enumerate(((hills.shoulder[i][k], zs[i]), (hills.foot[i][k], zfc))):
                    ring_idx[(i, k, r)] = len(verts)
                    verts.append((x - ty * side * lat, y + tx * side * lat, z))
        for i in range(n):
            j = (i + 1) % n
            bridged = hills.bridge[i] and hills.bridge[j]
            for k in (0, 1):
                rows = [(2 * i + k, 2 * j + k), (ring_idx[(i, k, 0)], ring_idx[(j, k, 0)]), (ring_idx[(i, k, 1)], ring_idx[(j, k, 1)])]
                if bridged:
                    rows = rows[:2]                                  # on a deck only the flat strip beside the road (nothing steep that would block the road below)
                for (ia, ja), (ib, jb) in zip(rows, rows[1:]):          # inner row a, outer row b
                    if k == 0:                                           # right side: the outer row is on the right
                        tris.append(F.make_tri(verts, (ib, jb, ja), GRASS_INDEX))
                        tris.append(F.make_tri(verts, (ib, ja, ia), GRASS_INDEX))
                    else:
                        tris.append(F.make_tri(verts, (ia, ja, jb), GRASS_INDEX))
                        tris.append(F.make_tri(verts, (ia, jb, ib), GRASS_INDEX))

    if hills.on and not layout.walls:                        # the parapet along both edges of a deck (with a fence the fence stops the cars): a wall facing the road
        for i in range(n):
            j = (i + 1) % n
            if hills.bridge[i] and hills.bridge[j]:
                for k in (0, 1):
                    p0, p1 = verts[ring_idx[(i, k, 0)]], verts[ring_idx[(j, k, 0)]]
                    t0, t1 = (p0[0], p0[1], p0[2] + PARAPET_H), (p1[0], p1[1], p1[2] + PARAPET_H)
                    q = (p0, p1, t1, t0) if k == 1 else (p1, p0, t0, t1)
                    base = len(verts)
                    verts += list(q)
                    tris.append(F.make_tri(verts, (base, base + 1, base + 2), FENCE_INDEX))
                    tris.append(F.make_tri(verts, (base, base + 2, base + 3), FENCE_INDEX))

    def outline(i: int, k: int) -> Vec2:
        v = verts[ring_idx[(i, k, 1)]] if hills.on else verts[2 * i + k]
        return v[0], v[1]

    carve = []                                               # every road section with its shoulders is cut out of the field
    for i in range(n):
        j = (i + 1) % n
        if hills.bridge[i] and hills.bridge[j]:
            continue                                         # a deck does not touch the ground: the field stays under it
        carve.append((outline(i, 0), outline(j, 0), outline(j, 1), outline(i, 1)))
    cm = COLLISION_MARGIN_WALLED if layout.walls else GROUND_MARGIN          # long thin triangles make the file big, so only a margin
    field = carve_field(carve, (min(xs) - cm, min(ys) - cm, max(xs) + cm, max(ys) + cm))
    for a, b, c in field:
        base = len(verts)
        verts += [(a[0], a[1], zfc), (b[0], b[1], zfc), (c[0], c[1], zfc)]
        tris.append(F.make_tri(verts, (base, base + 1, base + 2), GRASS_INDEX))
    return F.new_fst(verts, tris)


def _edge_cross_x(a: tuple, b: tuple) -> "float | None":
    """x of the crossing of the edges a and b (xa, ya, xb, yb, ...) when they cross inside both, not at an end."""
    rx, ry = a[2] - a[0], a[3] - a[1]
    sx, sy = b[2] - b[0], b[3] - b[1]
    den = rx * sy - ry * sx
    if abs(den) < 1e-12:
        return None
    t = ((b[0] - a[0]) * sy - (b[1] - a[1]) * sx) / den
    u = ((b[0] - a[0]) * ry - (b[1] - a[1]) * rx) / den
    if 1e-7 < t < 1 - 1e-7 and 1e-7 < u < 1 - 1e-7:
        return a[0] + rx * t
    return None


def carve_field(quads: list[tuple[Vec2, Vec2, Vec2, Vec2]], rect: tuple[float, float, float, float]) -> list[tuple[Vec2, Vec2, Vec2]]:
    """Triangles that cover `rect` except the union of the quads (the road sections with their shoulders; roads may cross or overlap).
    Vertical slabs between the x of all corners and of all crossings of two edges: inside a slab no edge starts, ends or crosses
    another, so the quads cover intervals between two edges, the intervals merge, and the free parts are trapezoids."""
    x0, y0, x1, y1 = rect
    edges: list[tuple[float, float, float, float, int]] = []
    for qi, q in enumerate(quads):
        for k in range(4):
            p, r = q[k], q[(k + 1) % 4]
            if abs(p[0] - r[0]) < 1e-9:
                continue
            if p[0] > r[0]:
                p, r = r, p
            edges.append((p[0], p[1], r[0], r[1], qi))
    edges.sort()
    xs = {x0, x1}
    for e in edges:
        xs.add(e[0])
        xs.add(e[2])
    for i, a in enumerate(edges):
        for j in range(i + 1, len(edges)):
            b = edges[j]
            if b[0] >= a[2]:
                break
            if a[4] != b[4]:
                x = _edge_cross_x(a, b)
                if x is not None:
                    xs.add(x)
    cuts: list[float] = []
    for v in sorted(v for v in xs if x0 <= v <= x1):
        if not cuts or v - cuts[-1] > 1e-7:
            cuts.append(v)

    def y_at(e: tuple, x: float) -> float:
        return e[1] + (e[3] - e[1]) * (x - e[0]) / (e[2] - e[0])

    out: list[tuple[Vec2, Vec2, Vec2]] = []
    active: list[tuple] = []
    j = 0
    for a, b in zip(cuts, cuts[1:]):
        while j < len(edges) and edges[j][0] <= a + 1e-9:
            active.append(edges[j])
            j += 1
        active = [e for e in active if e[2] > a + 1e-9]
        mid = (a + b) / 2
        by_quad: dict[int, list[tuple]] = {}
        for e in active:
            if e[2] >= b - 1e-9:
                by_quad.setdefault(e[4], []).append(e)
        spans = []
        for es in by_quad.values():
            es.sort(key=lambda e: y_at(e, mid))
            for k in range(0, len(es) - 1, 2):
                spans.append((y_at(es[k], mid), es[k], es[k + 1]))
        spans.sort(key=lambda t: t[0])
        groups: list[list] = []                       # merged spans: [lower edge, lower y, upper edge, upper y]
        for lo_y, lo_e, hi_e in spans:
            hi_y = y_at(hi_e, mid)
            if groups and lo_y <= groups[-1][3] + 1e-9:
                if hi_y > groups[-1][3]:
                    groups[-1][2], groups[-1][3] = hi_e, hi_y
            else:
                groups.append([lo_e, lo_y, hi_e, hi_y])
        prev = (y0, y0)
        bounds = []
        for lo_e, _lo, hi_e, _hi in groups:
            bounds.append((prev, (y_at(lo_e, a), y_at(lo_e, b))))
            prev = (y_at(hi_e, a), y_at(hi_e, b))
        bounds.append((prev, (y1, y1)))
        for (la, lb), (ua, ub) in bounds:
            la, lb, ua, ub = max(la, y0), max(lb, y0), min(ua, y1), min(ub, y1)
            if ua - la < 1e-9 and ub - lb < 1e-9 or ua < la - 1e-9 or ub < lb - 1e-9:
                continue
            bl, br, tr, tl = (a, la), (b, lb), (b, ub), (a, ua)
            out.append((bl, br, tr))
            out.append((bl, tr, tl))
    return out


# --- meta: gates, grid, AI -----------------------------------------------------------------------------------------------


def seg6(a: Vec3, b: Vec3) -> list[Vec3]:
    d = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    return [a, a, (a[0] + d[0] / 3, a[1] + d[1] / 3, a[2] + d[2] / 3), b, (a[0] + 2 * d[0] / 3, a[1] + 2 * d[1] / 3, a[2] + 2 * d[2] / 3), b]


def bezier_triples(anchors: list[Vec3]) -> list[Vec3]:
    """Closed cubic Bezier as [anchor, handle in, handle out] triples; the last anchor repeats the first (as in the originals)."""
    n = len(anchors)
    out: list[Vec3] = []
    for k in range(n + 1):
        a, prev, nxt = anchors[k % n], anchors[(k - 1) % n], anchors[(k + 1) % n]
        tx, ty, tz = nxt[0] - prev[0], nxt[1] - prev[1], nxt[2] - prev[2]
        ln = math.sqrt(tx * tx + ty * ty + tz * tz) or 1.0
        tx, ty, tz = tx / ln, ty / ln, tz / ln
        dp, dn = math.dist(prev, a) / 3, math.dist(a, nxt) / 3
        out += [a, (a[0] - tx * dp, a[1] - ty * dp, a[2] - tz * dp), (a[0] + tx * dn, a[1] + ty * dn, a[2] + tz * dn)]
    return out


def ai_count(ring: Ring) -> int:
    return max(8, round(ring.length / AI_STEP))


def ai_anchors(ring: Ring, lateral: "float | list[float]") -> list[Vec3]:
    """AI anchors every AI_STEP metres, `lateral` metres left of the centre line (one value, or one per anchor), at road height."""
    n = ai_count(ring)
    out = []
    for k in range(n):
        s = k * ring.length / n
        x, y = ring.offset(s, lateral[k] if isinstance(lateral, list) else lateral)
        out.append((x, y, ring.z(s)))
    return out


def ai_widths(ring):
    corridor = getattr(ring, "corridor", None)
    if corridor is None:
        return AI_HALF, AI_HALF - AI_LINE_MARGIN
    half = min(AI_HALF, .96 * corridor.half)
    return half, max(0., half - AI_LINE_MARGIN)


def build_meta(layout: Layout, ring: Ring, donor_path: Path) -> M.MetaFso:
    meta = M.MetaFso.load(donor_path)
    w2 = layout.width / 2
    s0 = STRIPE_T / 2          # gate 1 lies in the middle of the start stripe

    # the donor has 24 grid slots, the mod's own tracks 32
    grids = meta.find("grid")
    if len(grids) < GRID_SLOTS:
        tpl = grids[-1]
        for k in range(len(grids) + 1, GRID_SLOTS + 1):
            meta.clone(tpl, f"m_meta_gridpos{k:02d}")
    for idx, i in enumerate(meta.find("grid")):
        s = s0 - (2.2 + idx * 1.088)
        x, y, tx, ty = ring.at(s)
        mx, my = ring.offset(s, 0.7 if idx % 2 == 0 else -0.7)
        meta.set_points(i, seg6((mx - tx * 0.41, my - ty * 0.41, ring.z(s - 0.41)), (mx + tx * 0.41, my + ty * 0.41, ring.z(s + 0.41))))

    regular = [(M.classify(nm)[1], i) for i, nm in enumerate(meta.names()) if M.classify(nm)[0] == "gate" and not M.classify(nm)[2]]
    bonus = [i for i, nm in enumerate(meta.names()) if M.classify(nm)[0] == "gate" and M.classify(nm)[2]]
    if len(regular) != GATES:
        # more gates: copies of the last one; fewer: the highest numbered ones go. The bonus gate is called after the last one.
        regular.sort()
        if len(regular) > GATES:
            meta.remove([i for num, i in regular if num > GATES])
        else:
            tpl_name = meta.names()[regular[-1][1]]
            prefix = re.sub(r"\d+$", "", tpl_name)
            for num in range(len(regular) + 1, GATES + 1):
                meta.clone(regular[-1][1], f"{prefix}{num:02d}")
        regular = [(M.classify(nm)[1], i) for i, nm in enumerate(meta.names()) if M.classify(nm)[0] == "gate" and not M.classify(nm)[2]]
        bonus = [i for i, nm in enumerate(meta.names()) if M.classify(nm)[0] == "gate" and M.classify(nm)[2]]
        if len(regular) != GATES:
            raise ValueError(f"{len(regular)} regular gates after the change, {GATES} expected")
        for i in bonus:
            nm = meta.names()[i]
            meta.set_name(i, re.sub(r"\d+[pP]$", f"{GATES + 1:02d}P", nm))
    for num, i in sorted(regular):
        s = gate_s(ring.length, num - 1)
        a, b = ring.offset(s, w2), ring.offset(s, -w2)
        meta.set_points(i, seg6((a[0], a[1], ring.z(s)), (b[0], b[1], ring.z(s))))
    for i in bonus:
        a, b = ring.offset(s0, w2 + 1.5), ring.offset(s0, w2 + 3.5)
        meta.set_points(i, seg6((a[0], a[1], ring.z(s0)), (b[0], b[1], ring.z(s0))))

    # pit, podium and prize slots keep their shape and move to the side of the start straight
    side = w2 + (layout.fence_gap / 2 if layout.walls else 4.0)       # between the road edge and the fence
    for i, nm in enumerate(meta.names()):
        m = re.search(r"(pitpos|podiumpos|prizepos)(\d+)$", nm.lower())
        if not m:
            continue
        k = int(m.group(2)) - 1
        s = {"pitpos": s0 - 6.0 - 3.0 * k, "podiumpos": s0 + 12.0 + 3.0 * k, "prizepos": s0 + 45.0 + 3.0 * k}[m.group(1)]
        tx_, ty_ = ring.offset(s, side)
        old = meta.verts(i)
        cx = sum(p[0] for p in old) / len(old)
        cy = sum(p[1] for p in old) / len(old)
        zs_ = ring.z(s)
        meta.set_verts(i, [(p[0] - cx + tx_, p[1] - cy + ty_, p[2] + zs_) for p in old])

    half, lim = ai_widths(ring)
    for i in meta.find("ai_left"):
        meta.set_points(i, bezier_triples(ai_anchors(ring, half)))
    for i in meta.find("ai_right"):
        meta.set_points(i, bezier_triples(ai_anchors(ring, -half)))
    race = racing_offsets(ring, lim, ai_count(ring)) if layout.racing_line > 0 and lim>0 else []
    for k, i in enumerate(meta.find("ai_line")):
        if race:
            blend, shift = AI_LINE_BLEND[k % len(AI_LINE_BLEND)], AI_LINE_SHIFT[k % len(AI_LINE_SHIFT)]
            lines = [max(-lim, min(lim, layout.racing_line * blend * r + shift)) for r in race]
            meta.set_points(i, bezier_triples(ai_anchors(ring, lines)))
        else:
            shift = AI_LINE_OFFSETS[k % len(AI_LINE_OFFSETS)]
            meta.set_points(i, bezier_triples(ai_anchors(ring, max(-lim,min(lim,shift)))))
    return meta


# --- preview -------------------------------------------------------------------------------------------------------------


class Canvas:
    def __init__(self, w: int, h: int, bg: tuple[int, int, int]):
        self.w, self.h = w, h
        self.px = bytearray(bytes(bg) * (w * h))

    def put(self, x: int, y: int, c: tuple[int, int, int]) -> None:
        if 0 <= x < self.w and 0 <= y < self.h:
            self.px[(y * self.w + x) * 3:(y * self.w + x) * 3 + 3] = bytes(c)

    def line(self, a: Vec2, b: Vec2, c: tuple[int, int, int], thick: int = 0) -> None:
        n = int(max(abs(b[0] - a[0]), abs(b[1] - a[1]))) + 1
        for k in range(n + 1):
            x, y = a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n
            for dx in range(-thick, thick + 1):
                for dy in range(-thick, thick + 1):
                    self.put(int(x) + dx, int(y) + dy, c)

    def tri(self, a: Vec2, b: Vec2, c: Vec2, col: tuple[int, int, int]) -> None:
        x0, x1 = int(min(a[0], b[0], c[0])), int(max(a[0], b[0], c[0])) + 1
        y0, y1 = int(min(a[1], b[1], c[1])), int(max(a[1], b[1], c[1])) + 1
        den = (b[1] - c[1]) * (a[0] - c[0]) + (c[0] - b[0]) * (a[1] - c[1])
        if abs(den) < 1e-9:
            return
        for y in range(max(y0, 0), min(y1, self.h)):
            for x in range(max(x0, 0), min(x1, self.w)):
                u = ((b[1] - c[1]) * (x - c[0]) + (c[0] - b[0]) * (y - c[1])) / den
                v = ((c[1] - a[1]) * (x - c[0]) + (a[0] - c[0]) * (y - c[1])) / den
                if u >= -0.02 and v >= -0.02 and u + v <= 1.02:
                    self.put(x, y, col)

    def png(self) -> bytes:
        raw = b"".join(b"\x00" + bytes(self.px[y * self.w * 3:(y + 1) * self.w * 3]) for y in range(self.h))

        def chunk(tag: bytes, body: bytes) -> bytes:
            return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)

        return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", self.w, self.h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def preview(layout: Layout, ring: Ring, meta: M.MetaFso, size: int = 1100) -> bytes:
    xs = [p[0] for p in ring.dense]
    ys = [p[1] for p in ring.dense]
    pad = 8.0
    x0, x1, y0, y1 = min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad
    scale = size / max(x1 - x0, y1 - y0)
    w, h = int((x1 - x0) * scale), int((y1 - y0) * scale)

    def px(p: Vec2) -> Vec2:
        return (p[0] - x0) * scale, (y1 - p[1]) * scale

    cv = Canvas(w, h, (150, 190, 140))
    w2 = layout.width / 2
    sv = road_svals(ring.length)
    kinds = section_kinds(sv, ring.length)
    for i in range(len(sv) - 1):
        a, b = ring.at(sv[i]), ring.at(sv[i + 1])
        r0, l0 = (a[0] + a[3] * w2, a[1] - a[2] * w2), (a[0] - a[3] * w2, a[1] + a[2] * w2)
        r1, l1 = (b[0] + b[3] * w2, b[1] - b[2] * w2), (b[0] - b[3] * w2, b[1] + b[2] * w2)
        shade = int(25 * max(0.0, min(3.0, ring.z(sv[i]))))          # higher road = lighter (up to 3 m)
        col = (20, 20, 20) if i == 0 else (235, 235, 235) if kinds[i] == TAPE_SUB else (95 + shade, 95 + shade, 100 + shade)
        cv.tri(px(r0), px(r1), px(l1), col)
        cv.tri(px(r0), px(l1), px(l0), col)
    if ring.hills is not None and ring.hills.on:                      # the foot of the embankments
        for k in (0, 1):
            foot = []
            for i in range(len(sv) - 1):
                x, y, tx, ty = ring.at(sv[i])
                lat = (1 if k else -1) * ring.hills.foot[i][k]
                foot.append(px((x - ty * lat, y + tx * lat)))
            for i in range(len(foot)):
                cv.line(foot[i], foot[(i + 1) % len(foot)], (90, 150, 80))
    if layout.walls:
        m = max(8, math.ceil(ring.length / 1.5))
        for side in (1, -1):
            fp = [px(ring.offset(ring.length * k / m, side * (w2 + layout.fence_gap))) for k in range(m + 1)]
            for k in range(m):
                cv.line(fp[k], fp[k + 1], (110, 70, 30), 1)
    for pl in decor_plan(layout, ring):
        colour, thick = {"ad": ((230, 120, 20), 0), "tree": ((20, 90, 30), 4), "lamp": ((250, 230, 60), 2),
                         "cone": ((255, 100, 0), 1), "light": ((255, 0, 0), 3)}[pl.kind]
        cv.line(px((pl.x, pl.y)), px((pl.x, pl.y)), colour, thick)
    for i, nm in enumerate(meta.names()):
        kind = M.classify(nm)[0]
        pts = meta.verts(i)
        if kind in ("ai_left", "ai_right", "ai_line"):
            anchors = [pts[k] for k in range(0, len(pts), 3)]
            col = {"ai_left": (200, 40, 40), "ai_right": (40, 60, 220), "ai_line": (240, 240, 240)}[kind]
            for k in range(len(anchors) - 1):
                cv.line(px(anchors[k][:2]), px(anchors[k + 1][:2]), col)
        elif kind == "gate":
            cv.line(px(pts[0][:2]), px(pts[3][:2]), (250, 220, 0), 1)
        elif kind == "grid":
            cv.line(px(pts[0][:2]), px(pts[3][:2]), (255, 140, 0), 2)
        elif re.search(r"(pitpos|podiumpos|prizepos)", nm.lower()):
            c = (sum(p[0] for p in pts) / len(pts), sum(p[1] for p in pts) / len(pts))
            cv.line(px(c), px(c), (160, 0, 200), 3)
    return cv.png()


# --- generate, verify, install -------------------------------------------------------------------------------------------


def tri_contains(p: tuple[Vec3, Vec3, Vec3], x: float, y: float) -> bool:
    d1 = (x - p[1][0]) * (p[0][1] - p[1][1]) - (p[0][0] - p[1][0]) * (y - p[1][1])
    d2 = (x - p[2][0]) * (p[1][1] - p[2][1]) - (p[1][0] - p[2][0]) * (y - p[2][1])
    d3 = (x - p[0][0]) * (p[2][1] - p[0][1]) - (p[2][0] - p[0][0]) * (y - p[0][1])
    return not ((d1 < 0 or d2 < 0 or d3 < 0) and (d1 > 0 or d2 > 0 or d3 > 0))


def tri_z(p: tuple[Vec3, Vec3, Vec3], x: float, y: float) -> float:
    """Height of the plane of a triangle above the point (x, y)."""
    (x0, y0, z0), (x1, y1, z1), (x2, y2, z2) = p
    den = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
    if abs(den) < 1e-12:
        return z0
    a = ((y1 - y2) * (x - x2) + (x2 - x1) * (y - y2)) / den
    b = ((y2 - y0) * (x - x2) + (x0 - x2) * (y - y2)) / den
    return a * z0 + b * z1 + (1 - a - b) * z2


def generate(game_root: Path, layout: Layout, out_dir: Path, *, report=None) -> list[str]:
    if report is None:
        with D.Generation(game_root, layout.name, out_dir) as run:
            return generate(game_root, layout, out_dir, report=run)
    stats = report.data
    log = stats["messages"]
    stats.update(track=layout.name, donor=layout.donor, points=len(layout.ctrl),
                 heights_input=list(layout.heights), width_m=layout.width)
    report.step("Dopasowanie elewacji")
    set_gates(layout.gates)
    ring = Ring(layout.ctrl, heights=layout.heights)
    if layout.heights:
        grade = layout.max_grade
        for _ in range(10):          # the smooth curve between the points can be steeper than the points suggest
            fitted = fit_heights(layout.heights, ring.knot_s, ring.length, grade)
            if Ring(layout.ctrl, heights=fitted).max_grade() <= layout.max_grade * 1.02:
                break
            grade *= 0.92
        changed = [i for i, (a, b) in enumerate(zip(layout.heights, fitted)) if abs(a - b) > 0.005]
        if changed:
            stats["adjusted_points"] = changed
            log.append(f"Wysokości dopasowane do największego nachylenia {layout.max_grade * 100:.0f} %: zmienione punkty {changed} "
                       f"(największa zmiana {max(abs(layout.heights[i] - fitted[i]) for i in changed):.2f} m)")
            layout.heights = [round(h, 3) for h in fitted]
            ring = Ring(layout.ctrl, heights=layout.heights)
    report.step("Przecięcia i mosty")
    ring = build_ring(layout)                      # the heights, and the shape of the crossings (bridges, roads on one level)
    report.collect(report.geometry, layout, ring, BRIDGE_CLEAR)
    report.step("Ukształtowanie terenu")
    ring.hills = Hills(layout, ring)
    stats["issues"].extend(("uwaga", msg, []) for msg in ring.hills.warnings)
    log.append(f"Pętla {ring.length:.1f} m, {len(layout.ctrl)} punktów kontrolnych (numerowane od 0 = linia startu).")
    report.step("Kontrola układu")
    found = analyze(layout, ring, on_error=report.record_error)
    stats["issues"].extend(found)
    stats["decor_budget"] = getattr(ring, "_decor_cut", None)
    for level, text, _pts in found:
        log.append(f"{level.upper()}: {text}")
    if any(level == "błąd" for level, _t, _p in found):
        raise RuntimeError("Układ toru ma błędy (opisane wyżej). Popraw je w edytorze i wygeneruj ponownie.")
    if ring.hilly:
        zlo = min(ring.z(k * 0.5) for k in range(int(ring.length * 2)))
        zhi = max(ring.z(k * 0.5) for k in range(int(ring.length * 2)))
        stats["elevation_m"] = dict(min=round(zlo, 3), max=round(zhi, 3))
        log.append(f"Wzniesienia: wysokość drogi {zlo:.2f} do {zhi:.2f} m, najstromiej {ring.max_grade() * 100:.1f} %, poziom pola {ring.hills.zf:.3f} m")
        log += ring.hills.warnings
    base = Path(game_root) / "!Backup_oem" / "Data" / "Tracks"
    out_dir.mkdir(parents=True, exist_ok=True)
    donor = layout.donor
    for lod in LODS:
        report.step(f"Scena FSO {lod}")
        g = build_scene(layout, ring, base / f"{donor}_{lod}.fso", report=report)
        problems = G.check(g)
        data = g.serialize()
        report.collect(report.scene, lod, g, G, len(data))
        again = G.GeomFso.parse(data)
        if problems or again.serialize() != data:
            raise RuntimeError(f"{donor}_{lod}.fso inconsistent: {problems}")
        (out_dir / f"{donor}_{lod}.fso").write_bytes(data)
        log.append(f"{donor}_{lod}.fso: {len(data)} B, {len(g.meshes)} meshes (donor scenery removed)")
    report.step("Geometria kolizji FST")
    fst = build_terrain(layout, ring)
    stats["collisions"] = dict(vertices=len(fst.verts), triangles=len(fst.tris))
    fdata = fst.serialize()
    back = F.Fst.parse(fdata)
    if back.serialize() != fdata or F.verify_tree(back) != 0:
        raise RuntimeError("terrain tree inconsistent")
    report.step("Kontrola jezdni")
    # every road sample must be covered by a road triangle
    miss: list[float] = []
    high: list[float] = []
    for k in range(int(ring.length / 2)):
        s = k * 2.0
        x, y = ring.pos(s)
        found = [tri_z(back.tri_points(back.tris[t]), x, y) for t in F.query(back, x, y)
                 if back.tris[t].aux == ROAD_INDEX and tri_contains(back.tri_points(back.tris[t]), x, y)]
        if not found:
            miss.append(s)
        elif min(abs(z - ring.z(s)) for z in found) > HEIGHT_TOLERANCE:      # (at a crossing the surface of the other road is found too)
            high.append(s)
    stats["collisions"].update(missing_m=miss, height_mismatch_m=high, tolerance_m=HEIGHT_TOLERANCE)
    if miss:
        raise RuntimeError(f"Kolizja jezdni ma dziury przy punktach kontrolnych {ctrl_list(ring, miss)} ({len(miss)} miejsc): zwykle za ciasny zakręt albo "
                           "dwa odcinki toru za blisko siebie. Poluzuj zakręt albo odsuń odcinki od siebie.")
    if high:
        raise RuntimeError(f"Kolizja jezdni odbiega od widocznej jezdni o ponad {HEIGHT_TOLERANCE * 100:.0f} cm przy punktach kontrolnych {ctrl_list(ring, high)}: "
                           "wysokość zmienia się tam zbyt gwałtownie. Zmniejsz różnicę wysokości sąsiednich punktów.")
    # the grass must stop at the road edge and cover everything beside it (never under the road), and on the shoulder it must
    # be level with the road
    report.step("Kontrola poboczy")
    wrong: list[float] = []
    off_level: list[float] = []
    edges = Edges(layout, ring)
    for k in range(int(ring.length / 3)):
        s = k * 3.0
        wr, wl = edges.at(s)
        r_here = _radius3(ring, s)
        deck = any(in_zone(ring.bridge_zones, s + d, ring.length) for d in (-3.0, 0.0, 3.0))
        for lat, want in ((0.0, False), (wl + 0.4, True), (-(wr + 0.4), True)):
            if r_here < 6.0 and abs(lat) > 0.9 * r_here:
                continue                                       # the point lies beyond the centre of the corner: not a clean test
            if deck:
                continue                                       # under a bridge deck the field is intentionally there, beside it no shoulder
            x, y = ring.offset(s, lat)
            if want and any(back.tris[t].aux == ROAD_INDEX and tri_contains(back.tri_points(back.tris[t]), x, y) for t in F.query(back, x, y)):
                continue                                       # the point lies on another road (a crossing)
            grass = [tri_z(back.tri_points(back.tris[t]), x, y) for t in F.query(back, x, y)
                     if back.tris[t].aux == GRASS_INDEX and tri_contains(back.tri_points(back.tris[t]), x, y)]
            grass = [z for z in grass if z - ring.z(s) < 0.9]       # (the grass strip of a deck above this point does not count)
            if bool(grass) != want:
                wrong.append(s)
            if grass and ring.hills.on and lat != 0.0 and ring.hills.shoulder[ring.hills.station(s)][1 if lat > 0 else 0] > abs(lat) + 0.05 \
                    and abs(grass[0] - ring.z(s)) > HEIGHT_TOLERANCE:
                off_level.append(s)                            # (where the shoulder is narrower than the test point the slope starts there)
    stats["collisions"].update(grass_mismatch_m=wrong, shoulder_mismatch_m=off_level)
    if wrong:
        raise RuntimeError(f"Trawa wchodzi pod jezdnię albo przy jezdni jej brakuje, przy punktach kontrolnych {ctrl_list(ring, wrong)} ({len(wrong)} miejsc). "
                           "Przyczyna to zwykle zbyt ciasny zakręt albo dwa odcinki toru zbyt blisko siebie. Poluzuj zakręt albo odsuń odcinki.")
    if off_level:
        log.append(f"UWAGA: pobocze nie jest idealnie na poziomie jezdni przy punktach kontrolnych {ctrl_list(ring, off_level)} ({len(off_level)} miejsc): "
                   "zmniejsz tam różnice wysokości albo daj drodze więcej miejsca (auto może tam lekko podskoczyć przy zjeździe z jezdni).")
    for lod in LODS:
        (out_dir / f"{donor}_{lod}.fst").write_bytes(fdata)
    nroad = sum(1 for t in fst.tris if t.aux == ROAD_INDEX)
    nfence = sum(1 for t in fst.tris if t.aux == FENCE_INDEX)
    nprops = sum(1 for t in fst.tris if t.aux in (CONE_INDEX, POST_FOOT_INDEX, POST_BOX_INDEX))
    log.append(f"{donor}_*.fst: {len(fdata)} B, {len(fst.tris)} triangles ({nroad} road, {nfence} fence, {nprops} cones and light posts, "
               f"{len(fst.tris) - nroad - nfence - nprops} grass)")
    stats["collisions"].update(road=nroad, fences=nfence, props=nprops, other=len(fst.tris)-nroad-nfence-nprops)
    if off_level:
        stats["issues"].append(("uwaga", f"Nierówne pobocze w {len(off_level)} próbkach.", []))
    report.step("Bramki, pola startowe i AI")
    meta = build_meta(layout, ring, base / f"{donor}_meta.fso")
    mdata = meta.serialize()
    if M.MetaFso.parse(mdata).serialize() != mdata:
        raise RuntimeError("meta inconsistent")
    (out_dir / f"{donor}_meta.fso").write_bytes(mdata)
    log.append(f"{donor}_meta.fso: {len(mdata)} B, {len(meta.nodes)} nodes, gates {GATES} + bonus, grid {len(meta.find('grid'))}, AI lines {len(meta.find('ai_line'))}")
    stats["meta"] = dict(gates=GATES, grid=len(meta.find("grid")), ai=len(meta.find("ai_line")))
    report.step("Minimapy")
    log += write_minimap(game_root, layout, ring, base.parent, out_dir)
    report.step("Cienie i oświetlenie")
    log += write_shadowmaps(layout, ring, base.parent, out_dir)
    report.step("Statystyki map FSP")
    report.collect(report.textures, out_dir, files_of(donor))
    if (Path(game_root) / "Data" / "Tracks" / f"{donor}_meta_rev.fso").exists():
        report.step("Wariant REVERSE")
        import bsr_reverse
        bsr_reverse.reverse_track_meta(out_dir / f"{donor}_meta.fso", out_dir / f"{donor}_meta_rev.fso", update_bin=False)
        log.append(f"{donor}_meta_rev.fso: made from the new meta (direction reversed by bsr_reverse)")
    report.step("Podgląd i zapis projektu")
    (out_dir / "preview.png").write_bytes(preview(layout, ring, meta))
    (out_dir / "layout.json").write_text(layout.to_json(), encoding="utf-8")
    return log


def write_minimap(game_root: Path, layout: Layout, ring: Ring, data: Path, out_dir: Path) -> list[str]:
    """The minimap pictures (as many sizes and formats as the donor has) and the patched `<donor>.bin`."""
    import bsr_minimap as MM

    donor = layout.donor
    w2 = layout.width / 2
    centre = [ring.pos(float(k)) for k in range(int(ring.length))]
    specs = MM.plan(centre, pad=w2)
    s0 = STRIPE_T / 2
    start = (ring.offset(s0, w2), ring.offset(s0, -w2))
    gates = [ring.pos(gate_s(ring.length, k)) for k in range(GATES)]
    log = []
    pictures = {tag: MM.render(spec, centre, layout.width, start) for tag, spec in specs.items()}
    for lod in ("Maps_high", "Maps_low"):
        for tag, spec in specs.items():
            src = data / lod / donor / f"minimap_{donor}_{tag}.fsp"
            if not src.exists():
                continue
            w, h, fmt, flags, _ = struct.unpack_from("<5I", src.read_bytes()[:20])
            if (w, h) != (spec.w, spec.h):
                log.append(f"WARNING: {lod}\\{src.name} is {w}x{h}, expected {spec.w}x{spec.h}: left alone")
                continue
            target = out_dir / lod / donor / src.name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(MM.encode_fsp(w, h, fmt, flags, pictures[tag]))
    (out_dir / f"{donor}.bin").write_bytes(MM.patch_bin((data / "Tracks" / f"{donor}.bin").read_bytes(), specs, gates, GATES - DONOR_GATES))
    log.append("minimap: " + ", ".join(f"{t} scale {s.scale:.2f} px/m offset ({s.off_x:.1f}, {s.off_y:.1f})" for t, s in specs.items()) + f"; {donor}.bin patched")
    return log


# --- the car shadow maps (`Shadowmap<weather>.fsp`) --------------------------------------------------------------------------
# The game darkens a car by the value of this picture under it (white = shadow): `Race::ShadowAt` (0x4576B0) looks up
# pixel (floor(x * sx + ox + C), floor(y * sy + oy + C)); (ox, oy) and (sx, sy) are the floats at 0x20 .. 0x2C of `<track>.bin`
# (a second set at 0x30 .. 0x3C), the picture is 8 bit (format 1). The donor's picture shows trees with shadows pointing to
# the upper right (the light vector at 0x0C of the .bin is (1, -1, -2)). The axes are positive (x right, y down in the picture): the
# donor's lightmap UV2 (u = 0.01332 x + 0.453, v = 0.01332 y + 0.633) has the offsets 233 / 325 px of the second parameter set
# at 6.827 px/m, so both pictures share one frame. SHADOW_FLIP and `Layout.shadow_test` (a half-plane test pattern) stay for checks.

SHADOW_SUN = (0.5, -0.5)        # shift of a shadow on the ground per metre of height
SUNSET_STRETCH = 2.0            # the low sun: twice as long shadows
SHADOW_FLIP = (False, False)    # True: the lookup uses -x (resp. -y) of the plan coordinates
SHADOW_TREE_H = 7.8             # height and crown radius of the donor's trees (m), lamp post height (measured on the donor scene)
SHADOW_TREE_R = 2.9
SHADOW_LAMP_H = 3.4
SHADOW_FENCE_H = 0.9
SHADOW_CONE_H = 0.79        # a gate cone and a start light post (foot + lamp box)
SHADOW_LIGHT_H = 1.6


def shadow_frame(ring: "Ring", layout: Layout) -> tuple[int, float, float, float]:
    """(picture size, pixels per metre, ox, oy): a square picture around the lap, the fence and the trees."""
    pts = [ring.pos(float(k)) for k in range(int(ring.length))]
    margin = layout.width / 2 + layout.fence_gap + 16.0
    x0, x1 = min(p[0] for p in pts) - margin, max(p[0] for p in pts) + margin
    y0, y1 = min(p[1] for p in pts) - margin, max(p[1] for p in pts) + margin
    ext = max(x1 - x0, y1 - y0)
    size = 512 if ext <= 128.0 else 1024
    scale = size / ext
    fx = -1.0 if SHADOW_FLIP[0] else 1.0
    fy = -1.0 if SHADOW_FLIP[1] else 1.0
    return size, scale, size / 2 - scale * fx * (x0 + x1) / 2, size / 2 - scale * fy * (y0 + y1) / 2


def _stamp(img: bytearray, size: int, a: Vec2, b: Vec2, r: float, soft: float = 1.2) -> None:
    """The soft edged segment a - b (pixels) of half width r, as a shadow (the maximum with what is there)."""
    (u0, v0), (u1, v1) = a, b
    dx, dy = u1 - u0, v1 - v0
    ll = dx * dx + dy * dy
    for v in range(max(0, int(min(v0, v1) - r - 2)), min(size, int(max(v0, v1) + r + 3))):
        for u in range(max(0, int(min(u0, u1) - r - 2)), min(size, int(max(u0, u1) + r + 3))):
            t = 0.0 if ll == 0.0 else max(0.0, min(1.0, ((u - u0) * dx + (v - v0) * dy) / ll))
            c = (r - math.hypot(u - (u0 + t * dx), v - (v0 + t * dy))) / soft + 0.5
            if c > 0.0:
                val = 255 if c >= 1.0 else int(255 * c)
                if val > img[v * size + u]:
                    img[v * size + u] = val


def _stamp_strip(img: bytearray, size: int, pts: list[Vec2], r: float, soft: float = 1.2) -> None:
    """A shadow band of half width r (pixels) along the polyline pts, with soft edges and flat ends (no round caps)."""
    last = len(pts) - 2
    for j, ((u0, v0), (u1, v1)) in enumerate(zip(pts, pts[1:])):
        dx, dy = u1 - u0, v1 - v0
        ln = math.hypot(dx, dy)
        if ln == 0.0:
            continue
        tx, ty = dx / ln, dy / ln
        for v in range(max(0, int(min(v0, v1) - r - 2)), min(size, int(max(v0, v1) + r + 3))):
            for u in range(max(0, int(min(u0, u1) - r - 2)), min(size, int(max(u0, u1) + r + 3))):
                a = (u - u0) * tx + (v - v0) * ty
                if a < (-soft if j == 0 else -1.0) or a >= (ln + soft if j == last else ln + 1.0):
                    continue                                  # (the joints overlap by a pixel: a bend would leave thin gaps otherwise)
                c = (r - abs(-(u - u0) * ty + (v - v0) * tx)) / soft + 0.5
                if j == 0:
                    c = min(c, a / soft + 0.5)
                if j == last:
                    c = min(c, (ln - a) / soft + 0.5)
                if c > 0.0:
                    val = 255 if c >= 1.0 else int(255 * c)
                    if val > img[v * size + u]:
                        img[v * size + u] = val


def shadow_map(layout: Layout, ring: "Ring", plan: list[Placement], frame: tuple[int, float, float, float], stretch: float,
               test: str) -> bytes:
    size, scale, ox, oy = frame
    if test:
        if test == "x":
            return (bytes(255 if u > ox else 0 for u in range(size))) * size
        return b"".join((b"\xff" if v > oy else b"\x00") * size for v in range(size))
    fx = -1.0 if SHADOW_FLIP[0] else 1.0
    fy = -1.0 if SHADOW_FLIP[1] else 1.0

    def px(x: float, y: float) -> Vec2:
        return ox + scale * fx * x, oy + scale * fy * y

    def tip(x: float, y: float, h: float) -> Vec2:
        return x + SHADOW_SUN[0] * h * stretch, y + SHADOW_SUN[1] * h * stretch

    img = bytearray(size * size)
    for pl in plan:
        if pl.kind == "tree":
            h, r = SHADOW_TREE_H * pl.scale, SHADOW_TREE_R * pl.scale
            crown = px(*tip(pl.x, pl.y, 0.75 * h))
            _stamp(img, size, px(pl.x, pl.y), crown, max(0.8, 0.15 * scale))        # the trunk
            _stamp(img, size, crown, crown, 0.85 * r * scale)                       # the crown
        elif pl.kind == "lamp":
            _stamp(img, size, px(pl.x, pl.y), px(*tip(pl.x, pl.y, SHADOW_LAMP_H)), max(0.8, 0.1 * scale))
        elif pl.kind == "cone":
            _stamp(img, size, px(pl.x, pl.y), px(*tip(pl.x, pl.y, SHADOW_CONE_H)), max(1.2, 0.2 * scale))
        elif pl.kind == "light":
            _stamp(img, size, px(pl.x, pl.y), px(*tip(pl.x, pl.y, SHADOW_LIGHT_H)), max(1.4, 0.25 * scale))
    if layout.walls:
        off = layout.width / 2 + layout.fence_gap
        shift = (SHADOW_SUN[0] * SHADOW_FENCE_H * stretch / 2, SHADOW_SUN[1] * SHADOW_FENCE_H * stretch / 2)
        half = max(1.0, (0.2 + math.hypot(*shift)) * scale)
        n = max(8, int(ring.length / 1.5))
        for side in (1, -1):
            prev = None
            for i in range(n + 1):
                s = i * ring.length / n
                if not fence_ok(layout, ring, s, side):
                    prev = None                                  # no fence here, so no shadow of it
                    continue
                x, y = ring.offset(s, side * off)
                cur = px(x + shift[0], y + shift[1])
                if prev is not None:
                    _stamp(img, size, prev, cur, half)
                prev = cur
    for lo, hi in ring.bridge_zones:                             # the shadow of a bridge deck on the ground below it
        lo, hi = lo + 1.0, hi - 1.0                                # (a little shorter: the ramps beyond the deck are in the sun)
        m = max(2, int(hi - lo))
        sx, sy = SHADOW_SUN[0] * (BRIDGE_CLEAR + DECK_T) * stretch, SHADOW_SUN[1] * (BRIDGE_CLEAR + DECK_T) * stretch
        pts = [ring.pos(lo + (hi - lo) * k / m) for k in range(m + 1)]
        _stamp_strip(img, size, [px(a[0] + sx, a[1] + sy) for a in pts], deck_half(layout) * scale)
    return bytes(img)


def write_shadowmaps(layout: Layout, ring: "Ring", data: Path, out_dir: Path, *, plan=None, car_mask=None, light_mask=None) -> list[str]:
    """Shadowmapsun / sunset / rain (rain: no shadows) for both detail folders, and the lookup parameters in `<donor>.bin`."""
    import bsr_fsp
    from bsr_crypto import xor_transform

    donor = layout.donor
    frame = shadow_frame(ring, layout)
    size, scale, ox, oy = frame
    src = data / "Maps_high" / donor / "Shadowmapsun.fsp"
    flags = struct.unpack_from("<5I", src.read_bytes()[:20])[3] if src.exists() else 1
    test = layout.shadow_test and car_mask is None
    if car_mask is not None:
        if len(car_mask) != size * size:
            raise ValueError("Invalid World V2 shadow dimensions")
        # World V2 has the same baked surface lighting at noon and sunset.
        real = {1.0: car_mask, SUNSET_STRETCH: car_mask}
        description = "World V2 filtered terrain shadows"
    else:
        if plan is None:
            plan = decor_plan(layout, ring)
        real = {1.0: shadow_map(layout, ring, plan, frame, 1.0, ""), SUNSET_STRETCH: shadow_map(layout, ring, plan, frame, SUNSET_STRETCH, "")}
        description = f"{sum(1 for p in plan if p.kind == 'tree')} trees, {sum(1 for p in plan if p.kind == 'lamp')} lamps"
    maps = {"Shadowmapsun.fsp": shadow_map(layout, ring, plan, frame, 1.0, "x") if test else real[1.0],
            "Shadowmapsunset.fsp": shadow_map(layout, ring, plan, frame, SUNSET_STRETCH, "y") if test else real[SUNSET_STRETCH],
            "Shadowmaprain.fsp": bytes(size * size)}
    for lod in ("Maps_high", "Maps_low"):
        for name, pixels in maps.items():
            target = out_dir / lod / donor / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(bsr_fsp.encode_shadow(size,size,pixels,flags))
    path = out_dir / f"{donor}.bin"
    raw = bytearray(xor_transform(path.read_bytes()))
    struct.pack_into("<8f", raw, 0x20, ox, oy, scale, scale, ox, oy, scale, scale)
    path.write_bytes(xor_transform(bytes(raw)))
    log = [f"car shadow maps: {size}x{size}, {scale:.2f} px/m, offset ({ox:.1f}, {oy:.1f}), "
           + ("TEST PATTERN (sun: x > 0, sunset: y > 0)" if test else description)]
    if light_mask is not None:
        if len(light_mask) != size * size:
            raise ValueError("Invalid World V2 lightmap dimensions")
        real = {1.0: light_mask, SUNSET_STRETCH: light_mask}
    return log + write_lightmaps(layout, ring, real, data, out_dir)


def lightmap_uv_fn(layout: Layout, ring: "Ring"):
    """World (x, y) -> UV2 in the lightmap frame (the frame of the car shadow maps), kept inside the picture."""
    size, scale, ox, oy = shadow_frame(ring, layout)
    fx = -1.0 if SHADOW_FLIP[0] else 1.0
    fy = -1.0 if SHADOW_FLIP[1] else 1.0

    def lm(x: float, y: float) -> Vec2:
        u = (ox + scale * fx * x + 0.5) / size
        v = (oy + scale * fy * y + 0.5) / size
        return min(0.998, max(0.002, u)), min(0.998, max(0.002, v))

    return lm


def write_lightmaps(layout: Layout, ring: "Ring", masks: dict, data: Path, out_dir: Path) -> list[str]:
    """`FX_realschaduw_<weather>.fsp` of both detail folders: the flat colour of the donor's lightmap at LIGHTMAP_UV, darkened by the
    shadow mask (`masks[stretch]`) with the strength of the weather. Format and flags are the donor's."""
    import bsr_minimap as MM

    donor = layout.donor
    size = shadow_frame(ring, layout)[0]
    count = 0
    for lod in ("Maps_high", "Maps_low"):
        for key, name in LIGHTMAP_FILES.items():
            src = data / lod / donor / name
            base = LIGHTMAP_BASE.get((lod, key))
            if base is None or not src.exists():
                continue
            with open(src, "rb") as f:
                _w, _h, fmt, flags, _n = struct.unpack("<5I", f.read(20))
            stretch, dark = LIGHTMAP_SHADOW[key]
            table = [bytes(round(c * (1.0 - dark * m / 255.0)) for c in base) + b"\xff" for m in range(256)]
            rgba = b"".join(table[m] for m in masks[stretch])
            target = out_dir / lod / donor / name
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(MM.encode_fsp(size, size, fmt, flags, rgba))
            count += 1
    return [f"lightmaps: {count} files {size}x{size} (flat donor colour darkened by the shadows, 5 weathers x 2 detail folders)"]


def files_of(donor: str) -> list[str]:
    """Names relative to the output / backup folder. A name without a slash lives in Data\\Tracks, the others under Data."""
    flat = [f"{donor}_{lod}.{ext}" for lod in LODS for ext in ("fso", "fst")] + [f"{donor}_meta.fso", f"{donor}_meta_rev.fso", f"{donor}.bin"]
    maps = [f"{lod}/{donor}/minimap_{donor}_{tag}.fsp" for lod in ("Maps_high", "Maps_low") for tag in ("S", "M", "L")]
    shadows = [f"{lod}/{donor}/Shadowmap{w}.fsp" for lod in ("Maps_high", "Maps_low") for w in ("sun", "sunset", "rain")]
    lights = [f"{lod}/{donor}/{name}" for lod in ("Maps_high", "Maps_low") for name in LIGHTMAP_FILES.values()]
    return flat + maps + shadows + lights


def game_path(game_root: Path, name: str) -> Path:
    data = Path(game_root) / "Data"
    return data / name if "/" in name else data / "Tracks" / name


def install(game_root: Path, out_dir: Path, backup_dir: Path, donor: str = "real80") -> list[str]:
    backup_dir.mkdir(parents=True, exist_ok=True)
    done = []
    for name in files_of(donor):
        target = game_path(game_root, name)
        if not (out_dir / name).exists() or not target.exists():
            continue
        saved = backup_dir / name
        if not saved.exists():
            saved.parent.mkdir(parents=True, exist_ok=True)
            oem = Path(game_root) / "!Backup_oem" / "Data" / (name if "/" in name else f"Tracks/{name}")
            shutil.copy2(oem if oem.exists() else target, saved)   # the first original is kept, later installs never overwrite it
        shutil.copy2(out_dir / name, target)
        done.append(name)
    return done


def install_custom(game_root: Path, out_dir: Path, name: str, bridges: bool, donor: str = "real80") -> list[str]:
    """Copies a generated track into `<game>\\CustomTracks\\<name>\\` under the same relative names as `files_of`. Nothing in `Data` changes:
    the mod's CUSTOM TRACK row (bamms.dll) maps the files of the track being raced to these. A track with bridges also gets the marker
    `bamms_ground3d.txt` there, which switches the engine to the height-aware ground query while that track is raced."""
    dest = Path(game_root) / "CustomTracks" / name
    dest.mkdir(parents=True, exist_ok=True)
    done = []
    for rel in files_of(donor):
        if (out_dir / rel).exists():
            (dest / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(out_dir / rel, dest / rel)
            done.append(rel)
    marker = dest / "bamms_ground3d.txt"
    if bridges:
        marker.write_text("Marker for bamms.dll: this custom track has crossings (bridges), so the height-aware ground query is used.\n", encoding="utf-8")
    elif marker.exists():
        marker.unlink()
    return done


def restore(game_root: Path, backup_dir: Path, donor: str = "real80") -> list[str]:
    done = []
    for name in files_of(donor):
        if (backup_dir / name).exists():
            shutil.copy2(backup_dir / name, game_path(game_root, name))
            done.append(name)
    return done


def main(argv: list[str]) -> int:
    if len(argv) >= 4 and argv[1] == "gen":
        with D.Generation(argv[2], Path(argv[4]).stem if len(argv) > 4 else DEMO.name, argv[3], "cli") as run:
            run.step("Wczytanie projektu")
            layout = Layout.from_json(Path(argv[4])) if len(argv) > 4 else DEMO
            lines = generate(Path(argv[2]), layout, Path(argv[3]), report=run)
        for line in lines:
            print(line)
        return 0
    if len(argv) >= 5 and argv[1] == "install":
        print("installed:", ", ".join(install(Path(argv[2]), Path(argv[3]), Path(argv[4]))))
        return 0
    if len(argv) >= 4 and argv[1] == "restore":
        print("restored:", ", ".join(restore(Path(argv[2]), Path(argv[3]))))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
