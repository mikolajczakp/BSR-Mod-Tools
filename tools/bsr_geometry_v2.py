"""Geometry V2. Closed metre-based axes, constant-width sections and shared ground.
Offline prototype. Never installs a track or updates V1 gate globals.
"""
from __future__ import annotations

import bisect
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import pairwise

import bsr_track_gen as V1
from bsr_ground_v2 import ground, orient


def unit(a, b):
    length = math.dist(a, b)
    if length < 1e-5:
        raise ValueError("Coincident control points")
    return (b[0]-a[0])/length, (b[1]-a[1])/length


def shift(p, u, d):
    return p[0]+u[0]*d, p[1]+u[1]*d


@dataclass(frozen=True)
class Segment:
    start: tuple
    heading: float
    length: float
    curvature: float = 0.

    def at(self, d):
        a, k = self.heading, self.curvature
        b = a+k*d
        x, y = self.start
        if k:
            x += (math.sin(b)-math.sin(a))/k
            y += (math.cos(a)-math.cos(b))/k
        else:
            x += d*math.cos(a)
            y += d*math.sin(a)
        return x, y, math.cos(b), math.sin(b)


class Fillets(V1.Ring):
    """Tangent line/arc chain. Reuse periodic Hermite elevations and bridge patches.
    Control points are tangent intersections. Heights are anchored at arc centres.
    """
    def __init__(self, layout, radii):
        points = layout.ctrl
        n = len(points)
        if isinstance(radii, (int, float)):
            radii = [radii]*n
        if len(radii) != n or any(not math.isfinite(r) or r <= 0 for r in radii):
            raise ValueError("One positive radius per control point required")
        turns = []
        for i, (p, r) in enumerate(zip(points, radii)):
            u, v = unit(points[i-1], p), unit(p, points[(i+1)%n])
            angle = math.atan2(u[0]*v[1]-u[1]*v[0], u[0]*v[0]+u[1]*v[1])
            trim = r*math.tan(abs(angle)/2)
            turns.append((shift(p, u, -trim), shift(p, v, trim), u, v, angle, trim))
        self.segments, self.ends, self.knot_s = [], [], []
        self.length = 0.
        for i, (a, b, u, v, angle, trim) in enumerate(turns):
            arc = radii[i]*abs(angle)
            self.knot_s.append(self.length + arc/2)
            line = math.dist(points[i], points[(i+1)%n])-trim-turns[(i+1)%n][-1]
            if line < -1e-7:
                raise ValueError(f"Tangent arcs overlap after point {i} by {-line:.3f} m")
            for p, t, length, k in [(a,u,arc,math.copysign(1/radii[i],angle)),(b,v,line,0)]:
                if length > 1e-8:
                    self.segments.append(Segment(p, math.atan2(t[1],t[0]), length, k))
                    self.length += length
                    self.ends.append(self.length)
        self.origin = self.knot_s[0]
        self.knot_s = [s-self.origin for s in self.knot_s]
        self.knot_z = list(layout.heights or [0.]*n)
        self.hilly = any(self.knot_z)
        self.patches = []

    def at(self, s):
        # Reduce before translating so s=0 and s=length are bit identical.
        d = (s % self.length+self.origin) % self.length
        i = bisect.bisect_right(self.ends, d)
        return self.segments[i].at(d-(self.ends[i-1] if i else 0.))

    def pos(self, s):
        return self.at(s)[:2]


@dataclass(frozen=True)
class Profile:
    left: float
    right: float
    step: float = 0.65

    def offsets(self, width):
        if not all(math.isfinite(v) and v > 0 for v in (width,self.left,self.right,self.step)):
            raise ValueError("Widths and spacing must be positive and finite")
        return -width/2-self.right, -width/2, width/2, width/2+self.left


@dataclass
class World:
    axis: V1.Ring
    stations: list
    deck: list
    vertices: list = field(default_factory=list)
    faces: list = field(default_factory=list)
    materials: list = field(default_factory=list)
    errors: dict = field(default_factory=dict)
    frame: set = field(default_factory=set)
    min_gap: float | None = None
    skipped: set = field(default_factory=set)
    strip_ids: list = field(default_factory=list)
    corners: list = field(default_factory=list)
    terrain_start: int = 0
    area_error: float | None = None
    max_slope: float = 0.
    steep_at: tuple | None = None
    warnings: list = field(default_factory=list)

    def issue(self, code, i=0):
        self.errors.setdefault(code, set()).add(i % len(self.stations))

    def face(self, t, material):
        self.faces.append(t)
        self.materials.append(material)

    def verify(self):
        edges = Counter()
        area = 0.
        for i, t in enumerate(self.faces):
            twice = orient(*(self.vertices[k] for k in t))
            if twice <= 1e-8:
                self.issue("fold", i//6 if i < 6*len(self.deck) else 0)
            elif i>=self.terrain_start:
                a,b,c = (self.vertices[k] for k in t)
                ux,uy,uz = (b[j]-a[j] for j in range(3))
                vx,vy,vz = (c[j]-a[j] for j in range(3))
                slope = math.degrees(math.atan2(math.hypot(uy*vz-uz*vy,uz*vx-ux*vz),twice))
                if slope > self.max_slope:
                    self.max_slope = slope
                    self.steep_at = tuple(round((a[j]+b[j]+c[j])/3,2) for j in (0,1))
            if i>=self.terrain_start or i//6>=len(self.strip_ids) or not self.deck[self.strip_ids[i//6]]:
                area += twice / 2
            edges.update(pairwise((*t,t[0])))
        x,y,_ = zip(*self.vertices)
        self.area_error = abs(area-(max(x)-min(x))*(max(y)-min(y)))
        if self.area_error>1e-5:
            self.issue("coverage")
        # At a portal, two strips and the terrain meet at the same seam.
        expected = Counter()
        for i, raised in enumerate(self.deck):
            j = (i+1)%len(self.deck)
            if raised:
                expected[4*i,4*j] += 1
                expected[4*j+3,4*i+3] += 1
            if raised != self.deck[i-1]:
                for k in range(3):
                    a = 4*i+k
                    expected[(a+1,a) if raised else (a,a+1)] += 1
        for a,b in self.frame:
            expected[a,b] += 1
        if edges - Counter({(b,a):v for (a,b),v in edges.items()}) != expected:
            self.issue("open_seam")
        if max(edges.values(),default=0)>2:
            self.issue("duplicate_face")


def _intersections(world):
    # Compare each boundary segment only to nearby candidates. Include collinear
    # contact and crossings of road edges inside wider grass strips.
    grid = defaultdict(list)
    n = len(world.stations)
    for i in range(n):
        for k in range(4):
            a,b = (world.vertices[4*j+k] for j in (i,(i+1)%n))
            cells = [(x,y) for x in range(math.floor(min(a[0],b[0])/4),math.floor(max(a[0],b[0])/4)+1)
                     for y in range(math.floor(min(a[1],b[1])/4),math.floor(max(a[1],b[1])/4)+1)]
            for j,h in {item for cell in cells for item in grid[cell]}:
                if k == h and (i-j)%n in (1,n-1):
                    continue
                c,d = (world.vertices[4*t+h] for t in (j,(j+1)%n))
                if any(max(a[t],b[t]) < min(c[t],d[t])-1e-8 or
                       max(c[t],d[t]) < min(a[t],b[t])-1e-8 for t in (0,1)):
                    continue
                if orient(a,b,c)*orient(a,b,d)>1e-12 or orient(c,d,a)*orient(c,d,b)>1e-12:
                    continue
                if world.deck[i] == world.deck[j]:
                    world.issue("edge_crossing", i)
                    world.issue("edge_crossing", j)
            for cell in cells:
                grid[cell].append((i,k))


def junction(w, width, offsets):
    """Replace overlapping strips at each isolated level crossing.
    Four outward-facing sections meet at road and verge mitres. Refuse folds.
    """
    axis = w.axis
    plans = []
    for c in axis.crossings:
        if c.mode=='poziom':
            arms = junction_arms(w,c,offsets)
            if not arms:
                return
            plans.append((c,arms))
    if w.errors.get("edge_crossing",set())-w.skipped:
        w.issue("junction_conflict")
        return
    w.errors.pop("edge_crossing",None)
    w.faces.clear()
    w.materials.clear()
    strip(w)
    for c,arms in plans:
        fill_junction(w,c,arms,width)
    if any(orient(*(w.vertices[j] for j in t))<=1e-8 for t in w.faces):
        w.issue("junction_fold")


def junction_arms(w,c,offsets):
    axis = w.axis
    if c.angle < math.radians(30):
        w.issue("acute_junction")
        return
    n = len(w.stations)
    ds = axis.length/n
    extent = max(map(abs,offsets))
    if hasattr(axis,'corridor'):
        extent = axis.corridor.half+max(axis.corridor.layout.max_verges())
    trim = math.ceil((extent/math.tan(c.angle/2)+1.2)/ds)
    arms = []
    for s in (c.s1,c.s2):
        _,_,tx,ty = axis.at(s)
        m = round(s/ds)
        for i in range(m-trim,m+trim):
            if i%n in w.skipped or w.deck[i%n]:
                w.issue("junction_conflict",i)
                return
            w.skipped.add(i%n)
        for sign in (-1,1):
            i = (m+sign*trim)%n
            row = list(range(4*i,4*i+4))[::sign]
            profile = axis.corridor.rows[i] if hasattr(axis,'corridor') else offsets
            arms.append((math.atan2(sign*ty,sign*tx),row,
                         profile[3] if sign>0 else -profile[0],
                         -profile[0] if sign>0 else profile[3]))
    return arms


def fill_junction(w,c,arms,width):
    axis = w.axis
    arms.sort()
    v = w.vertices
    z = axis.z(c.s1)
    centre = len(v)
    v.append((c.x,c.y,z))
    for (angle,row,left,_),(other,nxt,_,right) in pairwise(arms+arms[:1]):
        def corner(a,b):
            # Intersection of the current left and next right offset lines.
            delta = (other-angle)%(2*math.pi)
            d = (b+a*math.cos(delta))/math.sin(delta)
            x = c.x+d*math.cos(angle)-a*math.sin(angle)
            y = c.y+d*math.sin(angle)+a*math.cos(angle)
            v.append((x,y,z))
            return len(v)-1
        inside = corner(width/2,width/2)
        outside = corner(left,right)
        w.corners.append((row[3],outside,nxt[0],row[2],inside,nxt[1]))
        for t in [(centre,row[1],row[2]),(centre,row[2],inside),(centre,inside,nxt[1])]:
            w.face(t,V1.ROAD_INDEX)
        for t in [(row[2],row[3],outside),(row[2],outside,inside),
                  (inside,outside,nxt[0]),(inside,nxt[0],nxt[1])]:
            w.face(t,V1.GRASS_INDEX)


def strip(w):
    n = len(w.stations)
    w.strip_ids = []
    for i in range(n):
        if i in w.skipped:
            continue
        w.strip_ids.append(i)
        a,b = i*4, ((i+1)%n)*4
        for k in range(3):
            material = V1.ROAD_INDEX if k==1 else V1.GRASS_INDEX
            w.face((a+k,b+k,b+k+1),material)
            w.face((a+k,b+k+1,a+k+1),material)


def build(layout, profile, radii=None):
    """None preserves the original axis. A radius (or list) explicitly opts into fillets."""
    if len(layout.ctrl)<4 or len(layout.heights) not in (0,len(layout.ctrl)):
        raise ValueError("Invalid control point / height count")
    for p,q in zip(layout.ctrl,layout.ctrl[1:]+layout.ctrl[:1]):
        if not all(map(math.isfinite,p)) or math.dist(p,q)<1e-5:
            raise ValueError("Invalid or repeated point")
    if not all(map(math.isfinite,layout.heights)):
        raise ValueError("Nonfinite height")
    offsets = profile.offsets(layout.width)
    axis = (V1.Ring(layout.ctrl, heights=layout.heights) if radii is None else Fillets(layout,radii))
    V1.apply_crossings(layout,axis)
    n = max(12,math.ceil(axis.length/profile.step))
    stations = [i*axis.length/n for i in range(n)]
    deck = [V1.in_zone(axis.bridge_zones,s+axis.length/(2*n),axis.length) for s in stations]
    w = World(axis,stations,deck)
    adaptive = isinstance(axis,Fillets) and hasattr(layout,'corridor')
    if adaptive:
        axis.corridor = layout.corridor(axis,stations)
    if isinstance(axis,Fillets):
        for segment,end in zip(axis.segments,axis.ends):
            if (abs(segment.curvature)*(layout.width/2+.15)>=1 if adaptive else
                    max(d*segment.curvature for d in offsets)>=1):
                w.issue("radius_too_small",int(((end-axis.origin)%axis.length)*n/axis.length))
    for i,s in enumerate(stations):
        x,y,tx,ty = axis.at(s)
        z = axis.z(s)
        row = axis.corridor.rows[i] if adaptive else offsets
        w.vertices.extend((x-ty*d,y+tx*d,z) for d in row)
    strip(w)
    for i,t in enumerate(w.faces):
        if orient(*(w.vertices[j] for j in t)) <= 1e-8:
            w.issue("fold", i//6)
    _intersections(w)
    if axis.level_zones and "fold" not in w.errors:
        junction(w,layout.width,offsets)
    if w.errors:
        return w
    w.terrain_start = len(w.faces)
    try:
        ground(w)
    except ValueError as exc:
        w.issue(str(exc))
        return w
    w.verify()
    if w.max_slope>40:
        w.warnings.append("steep_ground")
    if axis.max_grade()>layout.max_grade+1e-6:
        w.warnings.append("grade_limit")
    return w
