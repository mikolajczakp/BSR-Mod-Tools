"""Source adapters for BSR Geometry. All meshes stay in memory, Z up, metres."""
from dataclasses import dataclass
import math
import json
from dataclasses import replace
from pathlib import Path
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'BSR_ModTools' / 'tools'))
import bsr_geometry_v2 as v2
import bsr_track_gen as v1
from bsr_geometry_compare import examples
import bsr_editor_diagnostics as diag
import scenery
import paddock
import road_profile
import road_marks


def catalogue():
    # Allow missing local projects. The synthetic examples remain available.
    for name in ('moj_tor', 'osemka', 'Bottom_Gear'):
        path = ROOT/'BSR_AI_WORKSPACE'/'CUSTOM_TRACKS'/name/'out'/'layout.json'
        if path.is_file():
            yield name, path, 8.
    # The comparison module also owns the reference inputs.
    yield from examples()


@dataclass
class Scene:
    data: np.ndarray
    axis: object
    length: float
    points: int
    warnings: list
    targets: list
    low: np.ndarray
    high: np.ndarray
    grade: float
    radius: float | None
    gap: float | None
    pack: scenery.Pack
    cross_section: tuple | None = None
    custom_count: int = 0
    gates: tuple = ()
    transitions: tuple = ()
    paint: object = None

    @property
    def center(self):
        return (self.low+self.high)/2

    @property
    def radius_world(self):
        return max(1., float(np.linalg.norm(self.high-self.low))/2)


def load(source, version, radius):
    showcase = source is paddock.layout
    layout = paddock.layout() if showcase else v1.Layout.from_json(source) if isinstance(source, Path) else source
    if not (4 <= len(layout.ctrl) <= 500 and 0 < layout.width <= 100):
        raise ValueError("Sprawdź szerokość i liczbę punktów projektu.")
    if not all(len(p)==2 and all(math.isfinite(x) for x in p) for p in layout.ctrl):
        raise ValueError("Nieprawidłowe punkty.")
    if sum(math.dist(p,q) for p,q in zip(layout.ctrl,layout.ctrl[1:]+layout.ctrl[:1]))>4000:
        raise ValueError("Projekt przekracza zakres prototypu (4 km).")
    warnings, targets = [], []
    gap = None
    world = None
    edges = None
    if version == 2:
        if isinstance(source,Path):
            layout = road_profile.adapt(layout,json.loads(source.read_bytes()))
        if isinstance(layout,road_profile.RoadLayout):
            profile = v2.Profile(layout.left,layout.right)
            radii = layout.effective(radius) if radius is not None else None
            # Use the wider side for the legacy bridge clearance envelope.
            if layout.walls:
                layout = replace(layout,fence_gap=max(layout.max_verges())-v1.SHOULDER_EXTRA)
        else:
            shoulder = v1.deck_half(layout)-layout.width/2
            profile,radii = v2.Profile(shoulder,shoulder),radius
        world = v2.build(layout,profile,radii)
        axis = world.axis
        gap = world.min_gap
        verts = np.array(world.vertices)
        indices = np.array(world.faces)
        kinds = np.where(np.array(world.materials)==v1.ROAD_INDEX, 0, 1)
        if world.terrain_start:
            kinds[world.terrain_start:] = 2
        bad = np.zeros(len(indices),bool)
        for key, stations in world.errors.items():
            first = min(stations)
            warnings.append((f'{key} · {len(stations)}',np.array(verts[4*first+1])))
            if not world.skipped:
                for i in stations:
                    bad[6*i:6*i+6] = True
        if world.errors:
            warnings.append(('Niepełna geometria V2',None))
    else:
        radius = None
        old = v1.GATES,v1.GATE_SHIFT
        try:
            v1.set_gates(layout.gates)
            axis = v1.build_ring(layout)
            axis.hills = h = v1.Hills(layout,axis)
            edges = v1.Edges(layout,axis)
            fst = v1.build_terrain(layout,axis)
        finally:
            v1.GATES,v1.GATE_SHIFT = old
        # Road and ground only. V1 emits road first, then alternating shoulder
        # and embankment pairs. The field follows those rows.
        verts = np.array(fst.verts)
        tris = [t for t in fst.tris if t.aux in (v1.ROAD_INDEX,v1.GRASS_INDEX)]
        indices = np.array([t.idx for t in tris])
        kinds = np.where(np.array([t.aux for t in tris])==v1.ROAD_INDEX,0,2)
        bad = np.zeros(len(indices),bool)
        if h.on:
            cursor = 2*(len(h.sv)-1)
            narrow = []
            for i,s in enumerate(h.sv[:-1]):
                for k in (0,1):
                    kinds[cursor:cursor+2] = 1
                    width = h.shoulder[i][k]-edges.w[i][k]
                    if not h.bridge[i] and width < v1.deck_half(layout)-layout.width/2-.05:
                        narrow.append((width,s))
                        bad[cursor:cursor+2] = True
                    cursor += 2 if h.bridge[i] and h.bridge[i+1] else 4
            if narrow:
                width,s = min(narrow)
                warnings.append((f'Pobocze {width:.2f} m · {s:.0f} m',np.array((*axis.pos(s),axis.z(s)))))
    tri = verts[indices]
    if not np.isfinite(tri).all():
        raise ValueError('Nieskończone współrzędne siatki')
    normals = np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
    slope = np.degrees(np.arctan2(np.linalg.norm(normals[:,:2],axis=1),abs(normals[:,2])))
    steep = (kinds==2) & (slope>40)
    if steep.any():
        i = np.argmax(steep*slope)
        warnings.append((f'Skarpa {slope[i]:.1f}°',tri[i].mean(axis=0)))
        bad |= steep
    grade = axis.max_grade()
    if grade > layout.max_grade+1e-6:
        grades = np.array([abs(axis.dz(s)) for s in np.arange(0,axis.length,.5)])
        s = .5*grades.argmax()
        warnings.append((f'Nachylenie {grade:.1%}',np.array((*axis.pos(s),axis.z(s)))))
        mid = tri.mean(axis=1)
        bad |= (kinds==0) & (np.linalg.norm(mid[:,:2]-axis.pos(s),axis=1)<4)
    for i,c in enumerate(axis.crossings,1):
        s = c.s1 if c.upper==0 else c.s2
        targets.append((('Most' if c.mode=='most' else 'Skrzyżowanie')+f' {i}',
                        np.array([c.x,c.y,axis.z(s)])))
    # Vertex attributes: position, category, issue, barycentrics, road side.
    data = np.zeros((len(tri),3,9),dtype='f4')
    data[:,:,:3] = tri
    data[:,:,3] = kinds[:,None]
    data[:,:,4] = bad[:,None]
    data[:,:,5:8] = np.eye(3)
    if version==1:
        data[kinds==0,:,8] = np.where(indices[kinds==0]%2,1,-1)
        road = kinds==0
    else:
        road = (kinds==0) & (np.arange(len(tri))<6*(len(world.stations)-len(world.skipped)))
        data[road,:,8] = np.where(indices[road]%4==2,1,-1)
    uv = scenery.surface_uv(axis,world,indices,kinds)
    junction = (kinds==0) & (data[:,0,8]==0)
    marks,gates,transitions = road_marks.attributes(layout,axis,uv,road)
    data = np.concatenate((data,uv,marks),axis=2)
    for material,code in (('gravel',.25),('grass',.375),('sand',.125)):
        if world is None or not hasattr(axis,'corridor') or not any(getattr(axis.corridor,material)):
            continue
        is_gravel = np.zeros(len(data),dtype=bool)
        flags = np.asarray(getattr(axis.corridor,material))[world.strip_ids]
        is_gravel[:6*len(flags)] = np.repeat(flags,6)
        if world.skipped and junction.any():
            # The common patch stays paved if either approach uses asphalt.
            for cr in axis.crossings:
                if cr.mode=='poziom' and all(layout.material(axis.corridor.interval(s))==material for s in (cr.s1,cr.s2)):
                    centres = [v for v in axis.crossings if v.mode=='poziom']
                    xy = tri[junction,:,:2].mean(axis=1)
                    nearest = np.argmin([np.sum((xy-(v.x,v.y))**2,axis=1) for v in centres],axis=0)
                    is_gravel[np.flatnonzero(junction)[nearest==centres.index(cr)]] = True
        data[is_gravel & (kinds==0),:,3] = code
    if junction.any() and not world.errors:
        road_marks.junction_uv(data,indices,road,junction)
    pack = scenery.Pack()
    if world is None or not world.errors:
        try:
            pack = scenery.assemble(layout,axis,world,tri,kinds,edges)
        except Exception as exc:
            import traceback
            diag.event(ROOT,'preview3d_assets_error',traceback=traceback.format_exc())
            pack.missing.append(str(exc))
        if pack.missing:
            warnings.append(('Brak części zasobów · patrz log',None))
        if showcase:
            paddock.populate(pack)
    result = Scene(data,axis,axis.length,len(np.unique(indices)),warnings,targets,
                   tri.min(axis=(0,1)),tri.max(axis=(0,1)),grade,radius,gap,pack,
                   gates=gates,transitions=transitions)
    if world is not None:
        result.cross_section = (layout.width,profile.left,profile.right)
        if isinstance(layout,road_profile.RoadLayout):
            result.custom_count = sum(r is not None for r in layout.radii)
    return result
