"""Editable scenery using the same installed REAL80 materials as the preview."""
from dataclasses import dataclass
from functools import lru_cache
import math
import numpy as np
import scenery as S
import track_props
import arches
import nature


@dataclass(frozen=True)
class Prop:
    slug: str
    label: str
    bounds: tuple


PROPS = {p.slug:p for p in (
    Prop('oak3d','Drzewo 3D · Real80',(5.8,5.8,7.66)),
    Prop('poplar3d','Topola · wysoka',(3.6,3.6,11.5)),
    Prop('orchard3d','Drzewo owocowe · sad',(4.6,4.6,4.3)),
    Prop('spruce3d','Świerk',(4.6,4.6,8.6)),
    Prop('bush','Krzew niski',(2.4,2.,1.35)),
    Prop('lamp3d','Latarnia 3D',(.86,.86,3.37)))}

PROPS.update({k:Prop(k,*v) for k,v in nature.MODELS.items()})
ARCHES = {key:Prop(key,'Brama · '+style[0],(8.22,1.02,4.27)) for key,style in arches.STYLES.items()}
STATIC = {**PROPS,**track_props.ASSETS,**ARCHES}


@lru_cache(maxsize=None)
def parts(slug):
    if slug in nature.MODELS:
        return nature.parts(slug)
    if slug in ARCHES:
        return arches.parts(slug)
    if slug in track_props.ASSETS:
        return track_props.load(slug)[0]
    if slug in ('poplar3d','orchard3d','spruce3d'):
        return tree(slug)
    lamp = slug=='lamp3d'
    prefab = S.donor()[1]['lamp' if lamp else 'tree'][0]
    groups = {}
    for _,raw,mat in prefab.parts:
        for name,data in S.part_data(raw,mat,S.Pack()):
            leaves = name.startswith('kruin')
            if slug=='bush' and not leaves:
                continue
            data[:,:3] -= prefab.src
            if leaves:
                data[:,5:8] -= prefab.src
                if slug=='bush':
                    # Spread the crown around a low centre. Keep the leaf
                    # planes upright and buried slightly at their lower edge.
                    data[:,5:7] *= .46
                    data[:,7] = .41+(data[:,7]-2.5)*.11
                    data[:,8] *= .36
                    data[:,2] = data[:,7]+(data[:,4]-.5)*1.13
            else:
                data[data[:,2]<.001,2] -= .09
            groups.setdefault(name,[]).append(data)
    return [(key,np.concatenate(rows)) for key,rows in groups.items()]


def tree(slug):
    trunk = dict(parts('oak3d'))['stam'].copy()
    tall = slug=='poplar3d'
    spruce = slug=='spruce3d'
    trunk[:,2] *= 1.53 if tall else 1.19 if spruce else .52
    trunk[:,0:2] *= .86
    # Store separate camera-facing crown clusters, as on the original oak.
    rng = np.random.default_rng(413)
    crowns = []
    uv = np.array([(0,0),(1,0),(1,1),(0,0),(1,1),(0,1)],dtype='f4')
    def cluster(x,y,z,w,h):
        plane = np.zeros((6,9),dtype='f4')
        plane[:,3:5] = uv
        plane[:,5:8] = (x,y,z)
        plane[:,8] = (uv[:,0]-.5)*w
        plane[:,0] = x+plane[:,8]
        plane[:,1] = y
        plane[:,2] = z+(uv[:,1]-.5)*h
        crowns.append(plane)
    if spruce:
        for layer in range(7):
            radius = 2.25-.29*layer
            z = 1.52+layer*1.03
            for i in range(7):
                a = i*math.tau/7+layer*2.4
                cluster(radius*.61*math.cos(a),radius*.61*math.sin(a),
                        z+rng.uniform(-.15,.15),radius*1.18,1.3)
            cluster(0,0,z+.46,radius*1.41,1.85)
    else:
        for i in range(24 if tall else 15):
            t = i/(23 if tall else 14)
            a = i*2.4
            radius = (.21+.49*math.sin(math.pi*t)) if tall else 1.27*math.sqrt(1-t)
            z = 2.8+7.5*t if tall else 2.2+1.05*t
            cluster(radius*math.cos(a),radius*math.sin(a),z+rng.uniform(-.15,.15),
                    rng.uniform(1.7,2.25),2.9 if tall else 2.1)
    return [('stam',trunk),('needles' if spruce else 'kruin3',np.concatenate(crowns))]


@lru_cache(maxsize=1)
def needles():
    w,h,raw,_ = S.texture('kruin3')
    pixels = np.frombuffer(raw,'u1').reshape(h,w,4).copy()
    light = pixels[:,:,1].astype(float)
    # Keep a readable edge in the game's alpha-tested leaf material.
    pixels[:,:,:3] = np.clip(light[:,:,None]*np.array([.46,.74,.39])+[10,21,16],0,255)
    pixels[:,:,3] = np.where(pixels[:,:,3]>=88,255,0)
    return w,h,pixels.tobytes(),'needles'


@lru_cache(maxsize=None)
def geometry(slug):
    return np.concatenate([data for _,data in parts(slug)])


def mesh(item,camera=None):
    data = geometry(item.model).copy()
    if item.model in ARCHES:
        data[:,0] *= item.span/7.3
        data[:,2] *= item.rise/3.0
        ad = item.sponsor or arches.STYLES[item.model][1]
        w,h = arches.texture(ad)[:2]
        data[-12:,3] *= max(1,round((5.56*item.span/7.3)/(1.14*item.rise/3.)*h/w))
    a = math.radians(item.angle)
    c,s = math.cos(a),math.sin(a)
    rot = item.scale*np.array([[c,s,0],[-s,c,0],[0,0,1]])
    origin = (item.x,item.y,item.z)
    leaves = np.any(data[:,5:9]!=0,axis=1)
    data[:,:3] = data[:,:3]@rot+origin
    # Solid meshes must keep a zero billboard pivot, including after sculpting.
    if leaves.any():
        data[leaves,5:8] = data[leaves,5:8]@rot+origin
        data[leaves,8] *= item.scale
        pivot = data[leaves,5:8]
        right = camera.right if camera else np.array([c,s,0.])
        up = np.cross(right,camera.forward) if camera else np.array([0.,0.,1.])
        data[leaves,:3] = pivot+right*data[leaves,8,None]+up*(data[leaves,2,None]-pivot[:,2:3])
    return data


def scatter(world,items,slug,spacing,side):
    """Make ordinary editable items in a single undo step. Avoid roads and steep slopes."""
    import placements as P
    axis = world.axis
    ground = S.ground_sampler(world.data[world.data[:,0,3]==2,:,:3])
    corridor = getattr(axis,'corridor',None)
    half = world.cross_section[0]/2
    lane = np.array([axis.pos(s) for s in np.arange(0.,axis.length,.8)])
    count = max(1,int(axis.length/spacing))
    rng = np.random.default_rng(42+len(items))
    def size(m):
        bounds = (m.width,m.depth) if m.width else P.MODELS[m.model].bounds[:2]
        if m.model in ARCHES:
            return m.span*m.scale*.57
        return max(.45,max(bounds)*m.scale*.5)
    occupied = [(m.x,m.y,size(m)) for m in items]
    result = []
    for i in range(count):
        s = (i+.5)*axis.length/count
        sign = side or (1 if i%2==0 else -1)
        if corridor:
            j = min(len(corridor.rows)-1,int(s/corridor.step))
            if corridor.deck[j] or S.T.in_zone(corridor.openings,s,axis.length):
                continue
            edge = abs(corridor.rows[j][3 if sign>0 else 0])
        else:
            edge = half+world.cross_section[1 if sign>0 else 2]
        scale = 1. if slug=='lamp3d' else float(rng.uniform(.78,1.22))
        rad = max(.45,PROPS[slug].bounds[0]*scale*.5)
        offset = .85 if slug=='lamp3d' else rad+float(rng.uniform(.4,4.))
        x,y = axis.offset(s,sign*(edge+offset))
        if np.min(np.sum((lane-(x,y))**2,axis=1))<(half+rad+.3)**2:
            continue
        if any(math.hypot(x-u,y-v)<r+rad+.25 for u,v,r in occupied):
            continue
        z = ground(x,y)
        if z is None or any(h is None or abs(h-z)>.32 for h in
                (ground(x+dx,y+dy) for dx,dy in ((.5,0),(-.5,0),(0,.5),(0,-.5)))):
            continue
        result.append(P.Item(slug,float(x),float(y),float(z),float(rng.uniform(0,360)),scale))
        occupied.append((x,y,rad))
    return tuple(result)
