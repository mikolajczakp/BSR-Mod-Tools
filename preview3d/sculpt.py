"""Editable terrain over the generated V2 mesh. Never mutate the scene cache."""
from dataclasses import replace
from collections import Counter
import json
import math
import numpy as np
import scene
import placements as P
from ground_paint import Paint,MODES


def refine(tri):
    vertices,ids = np.unique(tri.reshape(-1,3),axis=0,return_inverse=True)
    ids = ids.reshape(-1,3)
    edges = Counter(tuple(sorted((a,b))) for face in ids.tolist()
                    for a,b in zip(face,face[1:]+face[:1]))
    lock = {i for edge,count in edges.items() if count!=2 for i in edge}
    pts = vertices.tolist()
    mid = {}
    for (a,b),count in edges.items():
        if count==2 and math.dist(pts[a][:2],pts[b][:2])>=3:
            mid[a,b] = mid[b,a] = len(pts)
            pts.append([(x+y)/2 for x,y in zip(pts[a],pts[b])])
    faces = []
    for a,b,c in ids.tolist():
        ab,bc,ca = mid.get((a,b)),mid.get((b,c)),mid.get((c,a))
        if None not in (ab,bc,ca):
            faces.extend([(a,ab,ca),(ab,b,bc),(ca,bc,c),(ab,bc,ca)])
        elif ab or bc or ca:
            while not ab or (ca and not bc):
                a,b,c,ab,bc,ca = b,c,a,bc,ca,ab
            faces.append((a,ab,c))
            faces.extend([(ab,b,bc),(ab,bc,c)] if bc else [(ab,b,c)])
        else:
            faces.append((a,b,c))
    return np.array(pts),np.array(faces),lock


class Terrain:
    def __init__(self,source,path):
        self.path,self.source = path,source
        self.original = path.read_bytes() if path.exists() else None
        self.saved = {}
        rows,level = [],None
        if self.original is not None:
            data = json.loads(self.original)
            if data.get('format') not in ('BSR.terrain/1','BSR.terrain/2','BSR.terrain/3') or not isinstance(data.get('offsets'),list):
                raise ValueError('Nieznany format terenu')
            if data['format']!='BSR.terrain/1':
                rows = data.get('paint')
                level = data.get('water_level')
            for x,y,z in data['offsets']:
                if not all(type(v) in (float,int) and math.isfinite(v) for v in (x,y,z)) or abs(z)>100:
                    raise ValueError('Nieprawidłowe przesunięcie terenu')
                self.saved[x,y] = z
        self.paint = Paint(source,rows,level)
        mask = source.data[:,0,3]==2
        verts,self.faces,lock = refine(source.data[mask,:,:3])
        self.xy,self.base = verts[:,:2],verts[:,2]
        self.keys = [tuple(q) for q in self.xy.round(5).tolist()]
        self.free = np.ones(len(verts),bool)
        self.free[list(lock)] = False
        axis = source.axis
        for lo,hi in getattr(axis,'bridge_zones',()):
            half = source.cross_section[0]/2+max(source.cross_section[1:])+1
            if hasattr(axis,'corridor'):
                half = axis.corridor.half+max(axis.corridor.layout.max_verges())+1
            for s in np.arange(lo,hi+1,1):
                self.free[np.sum((self.xy-axis.pos(s))**2,axis=1)<half**2] = False
        self.unused = dict(self.saved)
        self.delta = np.zeros(len(verts))
        for i in np.flatnonzero(self.free):
            self.delta[i] = self.unused.pop(self.keys[i],0.)
        self.baseline = self.delta.copy()
        layer = np.zeros((len(self.faces),3,source.data.shape[2]),dtype=source.data.dtype)
        layer[:,:,:3] = verts[self.faces]
        layer[:,:,3] = 2
        layer[:,:,5:8] = np.eye(3)
        data = np.concatenate((source.data[~mask],layer))
        self.layer = data[len(data)-len(layer):]
        self.world = replace(source,data=data,points=source.points+len(verts)-len(np.unique(source.data[mask,:,:3].reshape(-1,3),axis=0)),
                             pack=source.pack,paint=self.paint)
        self.undo,self.redo = [],[]
        self.before = None
        self.edges = np.unique(np.concatenate([self.faces[:,[i,j]] for i in range(3) for j in range(3) if i!=j]),axis=0).T
        self.render()
        self.finish()

    @property
    def dirty(self):
        return (not np.array_equal(self.baseline,self.delta) or tuple(self.paint.samples)!=self.paint.saved
                or self.paint.level!=self.paint.saved_level)

    def snapshot(self):
        return self.delta.copy(),tuple(self.paint.samples),self.paint.level

    def restore(self,state):
        self.delta,samples,self.paint.level = state
        self.paint.restore(samples)
        self.render()

    def pick(self,line,verges=False):
        o,d = line
        data = self.world.data
        hits = P.hits(data[:,:,:3],o,d)
        idx = hits.argmin()
        self.pinned = False
        if verges and np.isfinite(hits[idx]) and data[idx,0,3]==1:
            return o+hits[idx]*d
        if np.isfinite(hits[idx]) and data[idx,0,3]==2:
            face = self.faces[idx-(len(data)-len(self.faces))]
            self.pinned = not self.free[face].any()
            return o+hits[idx]*d

    def dab(self,xy,mode,radius,power,*,exponent=2.,target=0.):
        if self.before is None:
            self.before = self.snapshot()
        if mode in MODES:
            return self.paint.dab(xy,mode,radius,power)
        q = np.sum((self.xy-xy)**2,axis=1)/radius**2
        use = (q<1)&self.free
        if not use.any():
            return False
        weight = (1-q[use])**exponent*power
        if mode=='smooth':
            a,b = self.edges
            z = self.base+self.delta
            avg = np.bincount(a,z[b],minlength=len(z))/np.maximum(1,np.bincount(a,minlength=len(z)))
            shift = (avg-z)[use]*min(1.,power)*(1-q[use])**exponent
        elif mode=='level':
            shift = (target-self.base[use]-self.delta[use])*np.minimum(1,weight)
        elif mode=='reset':
            shift = -self.delta[use]*np.minimum(1,weight)
        else:
            shift = weight*(1 if mode=='up' else -1)
        self.delta[use] = np.clip(self.delta[use]+shift,-100,100)
        self.render()
        return True

    def render(self):
        self.layer[:,:,2] = (self.base+self.delta)[self.faces]

    def finish(self):
        if self.before is not None:
            if not np.array_equal(self.before[0],self.delta) or self.before[1:]!=(tuple(self.paint.samples),self.paint.level):
                self.undo.append(self.before)
                self.undo = self.undo[-60:]
                self.redo.clear()
            self.before = None
        tri = self.layer[:,:,:3]
        normal = np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0])
        slope = np.degrees(np.arctan2(np.linalg.norm(normal[:,:2],axis=1),abs(normal[:,2])))
        self.layer[:,:,4] = (slope>40)[:,None]
        self.peak = float(slope.max())
        w = self.world
        w.warnings = [item for item in self.source.warnings if not item[0].startswith('Skarpa ')]
        if self.peak>40:
            w.warnings.insert(0,(f'Skarpa {self.peak:.1f}°',tri[slope.argmax()].mean(axis=0)))
        w.low = w.data[:,:,:3].min(axis=(0,1))
        w.high = w.data[:,:,:3].max(axis=(0,1))

    def history(self,forward):
        src,dest = (self.redo,self.undo) if forward else (self.undo,self.redo)
        if src:
            dest.append(self.snapshot())
            self.restore(src.pop())
            self.finish()

    def save(self):
        if (self.path.read_bytes() if self.path.exists() else None)!=self.original:
            raise ValueError('Plik terenu zmienił się poza edytorem.')
        values = dict(self.unused)
        values.update((self.keys[i],float(self.delta[i])) for i in np.flatnonzero(self.delta))
        rows = [[x,y,z] for (x,y),z in sorted(values.items())]
        self.path.parent.mkdir(parents=True,exist_ok=True)
        if self.original is not None:
            scene.diag.atomic(self.path.with_suffix('.json.bak'),self.original.decode('utf8'))
        payload = dict(format='BSR.terrain/1',offsets=rows)
        if self.paint.samples:
            payload.update(format='BSR.terrain/2',paint=self.paint.samples)
        if self.paint.level is not None or any(row[-1].startswith('both_') for row in self.paint.samples):
            payload.update(format='BSR.terrain/3',paint=self.paint.samples,water_level=self.paint.level)
        scene.diag.atomic(self.path,json.dumps(payload,allow_nan=False))
        self.paint.saved = tuple(self.paint.samples)
        self.paint.saved_level = self.paint.level
        self.original = self.path.read_bytes()
        self.baseline = self.delta.copy()
        self.saved = values
