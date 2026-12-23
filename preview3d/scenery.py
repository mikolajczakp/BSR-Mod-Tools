"""Read-only REAL80 HIGH assets for the preview. No writes to the game."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from functools import lru_cache
import math
from pathlib import Path
from types import SimpleNamespace
import re
import struct

import numpy as np
import bsr_fso_geom as G
import bsr_fsp as FSP
import bsr_track_gen as T

DATA = Path(__file__).resolve().parents[2]/'!Backup_oem'/'Data'
LAYERS = {'curb':'Krawężniki','fence':'Ogrodzenia','ad':'Reklamy','tree':'Drzewa',
          'lamp':'Latarnie','cone':'Pachołki','light':'Sygnalizacja','custom':'Modele 5E'}
SOLID = {'post':(65,70,75),'rood':(231,48,42),'oranje':(253,166,35),'groen':(43,197,92),
         'Material #202':(61,62,69)}
ROAD = 'mat_asfalt'
GRASS = 'mgrasMETshadow'
STRIPE = 'mat_startstreep'


@lru_cache(maxsize=1)
def donor():
    g = G.GeomFso.load(DATA/'Tracks'/'real80_high.fso')
    return g.footer,T.make_prefabs(g)


@lru_cache(maxsize=64)
def texture(name):
    if name.startswith('barrier/'):
        style = name.split('/')[1]
        y,x = np.indices((512,192))
        post = (y%256)<16
        image = np.zeros((512,192,4),'u1')
        image[post] = (85,87,86,255)
        if style=='timber':
            grain = 11*np.sin(x*.91+np.sin(y*.031))+6*np.sin(x*.36+y*.11)
            image[post,:3] = (96,68,42)
            for start in (12,79,146):
                band = (x>=start)&(x<start+31)
                color = grain+np.where(x<start+3,33,np.where(x>start+26,-36,0))
                image[band,:3] = np.array([161,116,76])+color[band,None]
                image[band,3] = 255
        elif style=='ranch':
            # Whitewashed posts and crossed braces, with bevelled edges.
            image.fill(0)
            diag = np.minimum(abs(x-35-122*y/512),abs(x-157+122*y/512))
            image[diag<10] = (172,166,146,255)
            image[diag<7] = (234,227,209,255)
            rail = np.minimum(abs(x-29),abs(x-158))
            image[rail<15] = (171,164,143,255)
            image[rail<11] = (250,244,227,255)
            image[y<28] = (180,176,158,255)
            image[y<22] = (251,247,233,255)
        elif style=='mesh':
            image.fill(0)
            wire = ((x+y)%32<3)|((x-y)%32<3)
            image[wire] = (68,76,80,255)
            image[post|(x<14)|(x>144)] = (33,38,43,255)
            image[(x<7)|((x>150)&(x<183)&(((y+x)//32)%2==0))] = (250,188,30,255)
        elif style=='rail':
            band = (x>15)&(x<138)
            sheen = 40*np.sin((x-15)*math.pi/30)-17*np.cos(x*.21)
            image[band,:3] = np.array([164,173,180])+sheen[band,None]
            image[band,3] = 255
        else:
            red = ((y+x//3)//128)%2==0
            image[:] = (232,232,223,255)
            image[red] = (201,44,37,255)
            image[:,:10,:3] = (250,243,226)
            image[:,165:,:3] = (70,70,72)
        image[(((y%256-8)**2+(x-92)**2)<16)&(image[:,:,3]>0)] = (64,65,66,255)
        return 192,512,image.tobytes(),name
    if name in SOLID:
        return (1,1,bytes((*SOLID[name],255)),name)
    footer,_ = donor()
    # REAL80 stores the first diffuse TGA path after the padded material name.
    token = name.encode('latin1')+b'\0'
    for m in re.finditer(re.escape(token),footer):
        if m.start()%4:
            continue
        pos = (m.end()+3)&~3
        path = footer[pos:pos+400].split(b'\0',1)[0].decode('latin1').replace('\\','/')
        match = re.search(r'/maps_high/([\w-]+)/([^/]+)\.tga$',path,re.I)
        if not match:
            continue
        file = DATA/'Maps_high'/match[1]/(match[2]+'.fsp')
        w,h,_,raw = FSP.decode_fsp_to_rgba(file)
        # REAL80 maps are already in the row order expected by the donor UVs.
        return w,h,raw,file.name
    raise ValueError(f'Nieznany materiał REAL80 {name}')


@dataclass
class Pack:
    obstacles: tuple = ()
    images: dict = field(default_factory=dict)
    groups: dict = field(default_factory=dict)
    counts: Counter = field(default_factory=Counter)
    fixes: Counter = field(default_factory=Counter)
    missing: list = field(default_factory=list)

    def summary(self):
        return dict(objects=dict(self.counts), batches=len(self.groups),
                    triangles=sum(len(a)//3 for a in self.groups.values()),
                    maps=sorted({v[3] for v in self.images.values() if v[3].lower().endswith('.fsp')}),
                    missing=self.missing, corrections=dict(self.fixes))


def ground_sampler(tri):
    """Sample the actual V2 ground below a prop. Road/deck surfaces excluded."""
    grid = defaultdict(list)
    for t in tri.tolist():
        for i in range(math.floor(min(p[0] for p in t)/6),math.floor(max(p[0] for p in t)/6)+1):
            for j in range(math.floor(min(p[1] for p in t)/6),math.floor(max(p[1] for p in t)/6)+1):
                grid[i,j].append(t)

    def height(x,y):
        for face in grid.get((math.floor(x/6),math.floor(y/6)),()):
            if T.tri_contains(face,x,y):
                return T.tri_z(face,x,y)
        return None
    return height


def surface_uv(axis,world,indices,kinds):
    tri_uv = np.zeros((*indices.shape,2),dtype='f4')
    if world is None:
        sv = np.array(axis.hills.sv[:-1])
        road = kinds==0
        ids = indices[road]//2
        u = 1-indices[road]%2
    else:
        sv = np.array(world.stations)
        road = (kinds==0) & (np.arange(len(indices))<6*(len(sv)-len(world.skipped)))
        ids = indices[road]//4
        u = 2-indices[road]%4
    s = sv[ids]
    s[(ids==0) & (ids.max(axis=1,keepdims=True)==len(sv)-1)] = axis.length
    tri_uv[road] = np.stack((u,s/T.V_TILE),axis=-1)
    return tri_uv


def part_data(mesh, mat, pack):
    decoded = G.decode_mesh(mesh)
    pos = np.asarray(decoded['pos'])
    uv = np.asarray(decoded['uv1'])
    if struct.unpack_from('<I',mesh,G.COL_REL)[0] and len(uv):
        # REAL80 tree parts store packed vertex colours *before* UV1.
        uv = np.frombuffer(mesh,'<f4',count=2*len(pos),
                           offset=G.MESH_HEADER+28*len(pos)).reshape(-1,2)
        pack.fixes['colour_before_uv'] += 1
    if len(uv)!=len(pos) or not np.isfinite(uv).all() or abs(uv).max()>1e5:
        # Some trunks contain placeholder floats. Wrap around their local axis.
        dx,dy,_ = (pos-pos.mean(axis=0)).T
        uv = np.column_stack((np.arctan2(dy,dx)/(2*np.pi)+.5,pos[:,2]*1.3))
        pack.fixes['uv'] += 1
    data = np.zeros((len(pos),9),dtype='f4')
    data[:,:3],data[:,3:5] = pos,uv
    if decoded['flags'] & 6:
        # Preserve the pivot and in-plane roll of the donor's leaf cards.
        center = pos.mean(axis=0)
        edge = pos[np.argmax(uv[:,0])]-pos[np.argmin(uv[:,0])]
        direction = edge[:2]/max(np.linalg.norm(edge[:2]),1e-8)
        data[:,5:8] = center
        data[:,8] = (pos[:,:2]-center[:2]) @ direction
    ids = np.asarray(decoded['tris'])
    sub = np.asarray(decoded['sub'])
    for j,name in enumerate(G.mat_names(mat)):
        if (sub==j).any():
            yield name,data[ids[sub==j]].reshape(-1,9)


def fitted_ads(quads,ads,prefabs,groups,pack,height):
    """Split each board at fence vertices. Keep both faces clear of the rails."""
    runs = []
    ratio = (height-T.GROUND_Z)/(T.FENCE_Z1-T.GROUND_Z)
    mid = .70*ratio
    half = min(.32*ratio,.64)
    for pts,(a,b) in quads:
        p,q = np.array(pts[3]),np.array(pts[2])
        length = np.linalg.norm(q[:2]-p[:2])
        if length<1e-5 or min(pts[0][2]-p[2],pts[1][2]-q[2])<mid+half+.025:
            continue
        if a>b:
            p,q = q,p
        tangent = (q[:2]-p[:2])/length
        if (not runs or math.dist(runs[-1][-1][1],p)>.001
                or tangent@runs[-1][-1][2]<.85):
            runs.append([])
        runs[-1].append((p,q,tangent,length))
    if not runs:
        return
    strips = []
    for run in runs:
        p,q,t,L = map(np.array,zip(*run))
        normal = np.column_stack((-t[:,1],t[:,0]))
        joins = np.vstack((normal[0],normal[:-1]+normal[1:],normal[-1]))
        joins /= np.linalg.norm(joins,axis=1)[:,None]
        strips.append((np.vstack((p,q[-1])),np.r_[0.,np.cumsum(L)],joins,[]))
    P,Q,tangents,L = map(np.array,zip(*(edge for run in runs for edge in run)))
    index = [(i,j) for i,run in enumerate(runs) for j in range(len(run))]
    for pl in ads:
        along = np.clip(np.sum(((pl.x,pl.y)-P[:,:2])*tangents,axis=1),0,L)
        err = np.sum((P[:,:2]+along[:,None]*tangents-(pl.x,pl.y))**2,axis=1)+(P[:,2]-pl.z)**2
        k = err.argmin()
        if err[k]>.25:
            continue
        i,j = index[k]
        pts,dist,normals,used = strips[i]
        name = G.mat_names(prefabs[pl.variant%len(prefabs)].parts[0][2])[0]
        w,h = texture(name)[:2]
        size = 2*half*w/h
        if dist[-1]<size+.04:
            continue
        start = np.clip(dist[j]+along[k]-size/2,.02,dist[-1]-size-.02)
        end = start+size
        if any(start<b+.04 and end>a-.04 for a,b in used):
            continue
        used.append((start,end))
        cuts = np.r_[start,dist[(dist>start)&(dist<end)],end]
        for side in (-1,1):
            vertices = np.zeros((len(cuts),2,9),dtype='f4')
            for axis in range(3):
                values = pts[:,axis]
                if axis<2:
                    values = values+side*.017*normals[:,axis]
                vertices[:,:,axis] = np.interp(cuts,dist,values)[:,None]
            vertices[:,:,2] += (mid-half,mid+half)
            vertices[:,:,3] = ((cuts-start)/size)[:,None]
            vertices[:,:,4] = (0,1)
            ix = 2*np.arange(len(cuts)-1)[:,None]+[0,2,3,0,3,1]
            groups['ad',name].append(vertices.reshape(-1,9)[ix.ravel()])
        pack.counts['ad'] += 1


def assemble(layout,axis,world,tri,kinds,edges):
    pack = Pack()
    if world is not None:
        layout = replace(layout,decor=dict(layout.decor,trees=0,lamps=0))
    _,prefabs = donor()
    groups = defaultdict(list)
    old = T.GATES,T.GATE_SHIFT
    try:
        T.set_gates(layout.gates)
        T.GATE_SHIFT = T.compute_gate_shifts(layout,axis)
        if world is not None:
            # Only road decorations use this planner in V2.
            axis.hills = SimpleNamespace(on=True)
        if any(0<float(layout.decor.get(k,0))<.1 for k in ('ads','trees','lamps')):
            raise ValueError('Odstęp dekoracji mniejszy niż 10 cm')
        sides = layout.side_layouts() if world is not None and layout.walls and hasattr(layout,'side_layouts') else None
        plan = T.decor_plan(layout,axis,sides=sides)
    finally:
        T.GATES,T.GATE_SHIFT = old
        if world is not None:
            axis.hills = None
    pack.obstacles = tuple(p for p in plan if p.kind in ('cone','light'))
    for pl in plan:
        if world is not None and pl.kind=='ad':
            continue
        options = prefabs[pl.kind]
        pf = options[pl.variant%len(options)]
        z = pl.z
        if world is not None:
            z -= T.GROUND_Z
        if pl.kind=='ad' or (world is None and pl.kind=='lamp'):
            z += pf.src[2]
        yaw = 0. if pf.billboard or pl.kind in ('cone','light') else pl.face-pf.yaw0
        for _,raw,mat in pf.parts:
            mesh = G.transform_mesh(raw,pf.src,(pl.x,pl.y,z),yaw,pl.scale)
            for name,data in part_data(mesh,mat,pack):
                groups[pl.kind,name].append(data)
        pack.counts[pl.kind] += 1

    def quad(key,name,pts,uv):
        values = np.zeros((4,9),dtype='f4')
        values[:,:3],values[:,3:5] = pts,uv
        groups[key,name].append(values[[0,1,2,0,2,3]])
        pack.counts[key] += 1

    if layout.walls:
        style = getattr(layout,'fence_style','classic') if world is not None else 'classic'
        joins = {}
        height = getattr(layout,'fence_height',T.FENCE_Z1) if world is not None else T.FENCE_Z1
        quads = T.fence_quads(layout,axis,T.GROUND_Z,sides=sides,height=height)
        if world is not None:
            fitted_ads(quads,[p for p in plan if p.kind=='ad'],prefabs['ad'],groups,pack,height)
        for pts,(a,b) in quads:
            side = int(a<b)
            local = style
            if world is not None and getattr(layout,'fence_styles',()):
                local = layout.fence_styles[axis.corridor.interval((a+b)/2)][side] or style
                if layout.fence_posts:
                    for j in (0,1):
                        x,y,z = pts[3-j]
                        key = (side,x,y,z)
                        if joins.setdefault(key,local)!=local:
                            corners = [(x+dx,y+dy) for dx,dy in ((-.055,-.055),(.055,-.055),(.055,.055),(-.055,.055))]
                            top = [(*p,pts[j][2]) for p in corners]
                            uv0 = [(0,0),(1,0),(1,1),(0,1)]
                            for t in range(4):
                                quad('fence','post',[top[t-1],(*corners[t-1],z),(*corners[t],z),top[t]],uv0)
                            quad('fence','post',top,uv0)
            mat = 'hekwerkfull' if local=='classic' else 'barrier/'+local
            u,v = a/T.FENCE_TILE,b/T.FENCE_TILE
            left,right = [1-min(1,(pts[k][2]-pts[3-k][2])/(height-T.GROUND_Z)) for k in (0,1)]
            quad('fence',mat,pts,[(left,u),(right,v),(1,v),(1,u)])
    if layout.curbs:
        sv = axis.hills.sv if world is None else world.stations+[axis.length]
        # Reuse the V1 section samples computed with this project's gate shifts.
        for i,flag in enumerate(T.curb_flags([axis.at(s) for s in sv])):
            if not flag or (world is not None and i in world.skipped):
                continue
            side = 1 if flag=='L' else -1
            pts,uv = [],[]
            for j,r in ((i,0),(i+1,0),(i+1,1),(i,1)):
                w = edges.w[j][int(side>0)] if edges else layout.width/2
                s = sv[j]
                curb = T.CURB_W
                if hasattr(axis,'corridor'):
                    curb = min(curb,axis.corridor.offset(s,side)-w)
                pts.append((*axis.offset(s,side*(w+curb*r)),axis.z(s)+.009))
                uv.append((1-r,s/T.CURB_TILE))
            quad('curb','curb_m',pts,uv)
    pack.groups = {k:np.concatenate(v) for k,v in groups.items()}
    for name in sorted({ROAD,GRASS,STRIPE}|{key[1] for key in groups}):
        try:
            pack.images[name] = texture(name)
        except (ValueError,OSError) as exc:
            pack.missing.append(str(exc))
            pack.images[name] = (1,1,bytes((203,139,92,255)),name)
    return pack
