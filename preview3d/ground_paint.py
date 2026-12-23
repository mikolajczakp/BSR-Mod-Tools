"""Replay world-space brush samples on a bounded RGBA material mask."""
import math
import numpy as np

MATERIALS = ('sand','earth','gravel','concrete','erase')
BRUSHES = MATERIALS+('loam','scree')
MODES = BRUSHES+tuple('both_'+s for s in BRUSHES)+('water','drain')


class Paint:
    def __init__(self,source,rows,level=None):
        self.origin = source.low[:2].astype(float)
        span = np.maximum(1.,source.high[:2]-self.origin)
        self.step = max(.16,float(span.max())/2048)
        w,h = np.ceil(span/self.step).astype(int)
        self.mask = np.zeros((h,w,4),dtype='u1')
        self.verge = np.zeros_like(self.mask)
        self.water = np.zeros((h,w,1),dtype='u1')
        if level is not None and (type(level) not in (int,float) or not -10000<=level<=10000):
            raise ValueError('Nieprawidłowy poziom wody')
        self.level = self.saved_level = level
        self.mapping = (*self.origin,1/(w*self.step),1/(h*self.step))
        self.version = 0
        self.region = None
        if not isinstance(rows,list):
            raise ValueError('Nieprawidłowa warstwa materiałów')
        self.samples = []
        for row in rows:
            if not isinstance(row,list) or len(row)!=5:
                raise ValueError('Nieprawidłowy ślad pędzla')
            x,y,r,p,m = row
            if (not all(type(v) in (float,int) and math.isfinite(v) for v in row[:4])
                    or not (.5<=r<=80 and 0<p<=1) or m not in MODES):
                raise ValueError('Nieprawidłowy materiał lub rozmiar pędzla')
            self.samples.append(tuple(row))
        self.saved = tuple(self.samples)
        self.restore(self.saved)

    def restore(self,samples):
        if self.version and tuple(self.samples)==samples:
            return
        # A redo normally adds only the last stroke. Reuse the current mask.
        start = len(self.samples)
        if not self.version or tuple(self.samples)!=samples[:start]:
            self.mask.fill(0)
            self.verge.fill(0)
            self.water.fill(0)
            self.region = (0,0,self.mask.shape[1],self.mask.shape[0])
            start = 0
        self.samples = list(samples)
        for row in samples[start:]:
            self.apply(*row)
        self.version += 1

    def dab(self,xy,mode,radius,power):
        row = (float(xy[0]),float(xy[1]),radius,power,mode)
        if self.apply(*row):
            self.samples.append(row)
            self.version += 1
            return True
        return False

    def apply(self,x,y,radius,power,mode):
        u,v = ((x,y)-self.origin)/self.step
        r = radius/self.step
        h,w = self.mask.shape[:2]
        x0,x1 = max(0,math.floor(u-r)),min(w,math.ceil(u+r))
        y0,y1 = max(0,math.floor(v-r)),min(h,math.ceil(v+r))
        if x1<=x0 or y1<=y0:
            return False
        wet = mode in ('water','drain')
        layers = (self.water,) if wet else (self.mask,self.verge) if mode.startswith('both_') else (self.mask,)
        mode = mode.removeprefix('both_')
        a = (np.arange(x0,x1,dtype='f4')+.5-u)/r
        b = (np.arange(y0,y1,dtype='f4')+.5-v)/r
        falloff = np.clip((1-a[None,:]**2-b[:,None]**2)*1.6,0,1).astype('f4')
        weight = (falloff*falloff*(3-2*falloff)*power)[:,:,None]
        target = np.zeros(1 if wet else 4,dtype='f4')
        if wet:
            target[0] = 255 if mode=='water' else 0
        elif mode=='loam':
            target[:] = (84,171,0,0)
        elif mode=='scree':
            target[:] = (0,69,186,0)
        elif mode!='erase':
            target[MATERIALS.index(mode)] = 255
        changed = False
        for layer in layers:
            patch = layer[y0:y1,x0:x1]
            result = np.rint(patch+(target-patch)*weight).astype('u1')
            if not np.array_equal(result,patch):
                changed = True
                patch[:] = result
        if not changed:
            return False
        if self.region:
            a,b,c,d = self.region
            x0,y0,x1,y1 = min(x0,a),min(y0,b),max(x1,c),max(y1,d)
        self.region = x0,y0,x1,y1
        return True
