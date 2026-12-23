"""Stations in metres for both the drawing board and the road shader."""
import math
import numpy as np
import bsr_track_gen as T


def checkpoints(layout,axis):
    # The drawing board must not modify the generator's shared gate state.
    count = layout.gates
    if not 4<=count<=16:
        return []
    shifts = T.compute_gate_shifts(layout,axis,count=count) or [0.]*count
    return [(T.STRIPE_T/2+i*axis.length/count+shifts[i])%axis.length for i in range(1,count)]


def boundaries(corridor):
    flags = [3 if s else 2 if t else int(g) for g,t,s in zip(corridor.gravel,corridor.grass,corridor.sand)]
    axis = corridor.axis
    n = len(flags)
    for c in getattr(axis,'crossings',()):
        if c.mode!='poziom':
            continue
        layout = corridor.layout
        pair = [layout.material(corridor.interval(s)) for s in (c.s1,c.s2)]
        same = ('asphalt','gravel','grass','sand').index(pair[0]) if pair[0]==pair[1] else 0
        extent = corridor.half+max(layout.max_verges())
        trim = min(n,math.ceil((extent/max(.001,math.tan(c.angle/2))+1.2)/corridor.step))
        for s in (c.s1,c.s2):
            mid = round(s/corridor.step)
            for i in range(mid-trim,mid+trim):
                flags[i%n] = same
    return [s for i,s in enumerate(corridor.stations) if flags[i]!=flags[i-1]]


def attributes(layout,axis,uv,road):
    # Use one reference station per triangle so interpolation stays continuous
    # across a stripe, including the wrap from the final section to the start.
    out = np.full((*uv.shape[:2],4),1e4,dtype='f4')
    s = uv[road,:,1].astype(float)*T.V_TILE
    out[road,:,3] = s
    mid = s.mean(axis=1)
    gates = checkpoints(layout,axis)
    changes = boundaries(axis.corridor) if hasattr(axis,'corridor') else []
    for channel,positions in enumerate((gates,changes,axis.knot_s[1:])):
        if not len(positions):
            continue
        pos = np.sort(positions)
        pos = np.r_[pos[-1]-axis.length,pos,pos[0]+axis.length]
        j = np.searchsorted(pos,mid).clip(1,len(pos)-1)
        nearest = np.where(mid-pos[j-1]<pos[j]-mid,pos[j-1],pos[j])
        out[road,:,channel] = s-nearest[:,None]
    return out,tuple(gates),tuple(changes)


def junction_uv(data,indices,road,junction):
    # fill_junction emits centre-to-row, then the two adjacent corner faces.
    # Match the actual perimeter vertices, including longitudinal UV wrap.
    edges = {}
    for i in np.flatnonzero(road):
        for v,attr in zip(indices[i],data[i]):
            edges[v] = attr
    patches = np.flatnonzero(junction).reshape(-1,4,3)
    for patch in patches:
        for j,(main,left,_) in enumerate(patch):
            right = patch[j-1,2]
            _,a,b = indices[main]
            va,vb = edges[a],edges[b]
            mid = (va[:2]+vb[:2])*.5
            toward = data[main,0,:2]-mid
            direction = np.array([vb[1]-va[1],va[0]-vb[0]])
            direction /= np.linalg.norm(direction)
            direction *= np.sign(direction@toward)
            # Strip ends in increasing station order when its next row is skipped.
            sign = va[8]
            for i in (main,left,right):
                side = [0,va[8],vb[8]] if i==main else [0,*([vb[8] if i==left else va[8]]*2)]
                face = data[i]
                face[:,8] = side
                face[:,9] = (1-face[:,8])*.5
                dist = (face[:,:2]-mid)@direction
                face[:,10] = va[10]+sign*dist/T.V_TILE
                # Negative W marks a patch. X/Y carry blend and approach material.
                face[:,11] = [float(v not in edges) for v in indices[i]]
                face[:,12] = va[3]
                face[:,14] = -1
