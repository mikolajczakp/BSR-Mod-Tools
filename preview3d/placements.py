"""World-space object layer. Never write the source layout or generated track."""
from dataclasses import dataclass, asdict, replace
import json
import math
from functools import lru_cache
from pathlib import Path
import numpy as np
import paddock
import scene
import landscape
from cards import CARDS
from buildings import BUILDINGS, local

MODELS = {m.slug:m for m in paddock.models()}
LOCAL = {}
for key,m in MODELS.items():
    data = m.preview()
    data[:,:3] -= m.origin
    LOCAL[key] = data
MODELS.update(CARDS)
MODELS.update(BUILDINGS)
MODELS.update(landscape.STATIC)


def project_path(source,name):
    if isinstance(source,Path):
        if source.name.lower()=='layout.json' and source.parent.name.lower()=='out':
            return source.parent.parent/'layout.objects.json'
        return source.with_suffix('.objects.json')
    return scene.ROOT/'BSR_AI_WORKSPACE'/'WORLD_PROJECTS'/(name+'.objects.json')


def ray(camera,x,y,width,height):
    inv = np.linalg.inv(camera.matrix(width/height))
    p = np.array([[2*x/width-1,1-2*y/height,z,1] for z in (-1,1)]) @ inv.T
    a,b = p[:,:3]/p[:,3:]
    return a,b-a


def hits(tri,origin,direction):
    # Two-sided Möller–Trumbore. Keep all heights for stacked roads.
    a = tri[:,0]
    u,v = tri[:,1]-a,tri[:,2]-a
    h = np.cross(direction,v)
    dot = lambda x,y: np.einsum('ij,ij->i',x,y)
    det = dot(u,h)
    valid = abs(det)>1e-10
    inv = np.divide(1.,det,out=np.zeros_like(det),where=valid)
    s = origin-a
    q = np.cross(s,u)
    x,y = dot(s,h)*inv,(q @ direction)*inv
    t = dot(v,q)*inv
    return np.where(valid & (x>=-1e-7) & (y>=-1e-7) & (x+y<=1.0000001) & (t>=0),t,np.inf)


@dataclass(frozen=True)
class Item:
    model: str
    x: float
    y: float
    z: float
    angle: float = 0.
    scale: float = 1.
    facing: bool = False
    width: float | None = None
    depth: float | None = None
    height: float | None = None
    floors: int | None = None
    span: float | None = None
    rise: float | None = None
    sponsor: str | None = None

    def __post_init__(self):
        if self.model in landscape.ARCHES:
            for key,default,lo,hi in [('span',7.3,1.,120.),('rise',3.,.5,30.)]:
                value = getattr(self,key)
                if value is None:
                    object.__setattr__(self,key,default)
                elif type(value) not in (int,float) or not lo<=value<=hi:
                    raise ValueError('Nieprawidłowy wymiar bramy')
            if self.sponsor is not None and self.sponsor not in landscape.arches.ADS:
                raise ValueError('Nieznana reklama')
        elif any(v is not None for v in (self.span,self.rise,self.sponsor)):
            raise ValueError('Ustawienia bramy dotyczą tylko bram')
        building = BUILDINGS.get(self.model)
        if building:
            for name,default,lo,hi in zip(('width','depth','height','floors'),
                    (*building.bounds,building.floors),(5,4,2.4,1),(60,40,72,12)):
                value = getattr(self,name)
                if value is None:
                    object.__setattr__(self,name,default)
                elif type(value) not in (int,float) or not lo<=value<=hi:
                    raise ValueError('Nieprawidłowe wymiary budynku')
            if type(self.floors)!=int or self.height<round(2.4*self.floors,2):
                raise ValueError('Nieprawidłowa liczba kondygnacji')
        elif any(v is not None for v in (self.width,self.depth,self.height,self.floors)):
            raise ValueError('Wymiary dotyczą tylko budynków')
        if type(self.facing)!=bool or (self.facing and self.model not in CARDS):
            raise ValueError('Nieprawidłowy tryb orientacji')
        if self.model not in MODELS or not all(type(v) in (float,int) and math.isfinite(v)
                and abs(v)<1e7 for v in (self.x,self.y,self.z,self.angle,self.scale)):
            raise ValueError('Nieprawidłowy model lub współrzędne')
        if not .1<=self.scale<=10 or not -360<=self.angle<=360:
            raise ValueError('Nieprawidłowy obrót lub skala')

    def at(self,point):
        return replace(self,x=float(point[0]),y=float(point[1]),z=float(point[2]))

    def geometry(self):
        if self.model in landscape.STATIC:
            return landscape.geometry(self.model)
        if self.model in BUILDINGS:
            return local(self.model,self.width,self.depth,self.height,self.floors)
        return LOCAL[self.model]

    def mesh(self,camera=None):
        if self.model in landscape.STATIC:
            return landscape.mesh(self,camera)
        if self.model in CARDS:
            return CARDS[self.model].mesh(self,camera)
        data = self.geometry().copy()
        a = math.radians(self.angle)
        c,s = math.cos(a),math.sin(a)
        data[:,:3] = data[:,:3] @ (self.scale*np.array([[c,s,0],[-s,c,0],[0,0,1]])) + (self.x,self.y,self.z)
        return data


class Document:
    def __init__(self,path):
        self.path = path
        self.original = path.read_bytes() if path.exists() else None
        self.items = ()
        if self.original is not None:
            obj = json.loads(self.original)
            if obj.get('format') not in ('BSR.objects/1','BSR.objects/2','BSR.objects/3','BSR.objects/4') or not isinstance(obj.get('items'),list):
                raise ValueError('Nieznany format obiektów')
            self.items = tuple(Item(**row) for row in obj['items'])
            for key in {item.model for item in self.items} & CARDS.keys():
                CARDS[key].pixels()
            for key in {item.model for item in self.items} & BUILDINGS.keys():
                BUILDINGS[key].pixels()
            for key in {item.model for item in self.items} & landscape.track_props.ASSETS.keys():
                landscape.track_props.load(key)
        self.saved = self.items
        self.index = -1
        self.undo,self.redo = [],[]

    def edit(self,items,index):
        if items!=self.items:
            self.undo.append((self.items,self.index))
            self.redo.clear()
        self.items,self.index = items,index

    def history(self,forward):
        src,dest = (self.redo,self.undo) if forward else (self.undo,self.redo)
        if src:
            dest.append((self.items,self.index))
            self.items,self.index = src.pop()

    def save(self):
        current = self.path.read_bytes() if self.path.exists() else None
        if current!=self.original:
            raise ValueError('Plik zmienił się poza edytorem. Zapis zatrzymany.')
        rows = list(map(asdict,self.items))
        for row in rows:
            if row['model'] not in landscape.ARCHES:
                for field in ('span','rise','sponsor'):
                    del row[field]
            if row['model'] not in BUILDINGS:
                for field in ('width','depth','height','floors'):
                    del row[field]
            if row['model'] not in CARDS:
                del row['facing']
        version = 2 if any('facing' in row for row in rows) else 1
        if any('floors' in row for row in rows):
            version = 3
        if any('span' in row for row in rows):
            version = 4
        content = json.dumps(dict(format=f'BSR.objects/{version}',items=rows),indent=2)
        self.path.parent.mkdir(parents=True,exist_ok=True)
        if current is not None:
            scene.diag.atomic(self.path.with_suffix('.json.bak'),current.decode('utf-8'))
        scene.diag.atomic(self.path,content)
        self.original = self.path.read_bytes()
        self.saved = self.items


class Surface:
    def __init__(self,world):
        self.tri = world.data[:,:,:3].astype(float)
        self.low = self.tri.min(axis=1)
        self.high = self.tri.max(axis=1)
        self.height = lru_cache(maxsize=4096)(self._height)

    def pick(self,line):
        o,d = line
        t = hits(self.tri,o,d).min(initial=np.inf)
        return (o+d*t if np.isfinite(t) else None),t

    def ground(self,item,strict=False):
        z = self.height(item.x,item.y,item.z)
        if z is None:
            return None if strict else item
        return item if item.z==z else replace(item,z=z)

    def _height(self,x,y,reference):
        xy = (x,y)
        subset = ((self.low[:,0]<=x) & (self.high[:,0]>=x)
                  & (self.low[:,1]<=y) & (self.high[:,1]>=y))
        top = self.high[:,2].max()+1
        z = top-hits(self.tri[subset],np.array([*xy,top]),np.array([0.,0.,-1.]))
        if np.isfinite(z).any():
            return float(z[np.argmin(abs(z-reference))])
        return None


def select(items,line,limit,camera=None):
    found = -1
    for i,item in enumerate(items):
        mesh = item.mesh(camera)
        t = hits(mesh[:,:3].reshape(-1,3,3).astype(float),*line).min()
        if t<limit:
            if item.model in CARDS and not CARDS[item.model].opaque(mesh,line[0]+line[1]*t):
                continue
            limit,found = t,i
    return found
