"""5X.1. Applied once to fresh custom packages before hashing."""
import logging
import math
import struct
from bsr_fso_meta import MetaFso
from bsr_ai import RECORD_STRIDE, xor_transform


def smooth(m, node, left, right):
    points = m.verts(node)
    anchors = points[:-3:3]
    n = len(anchors)
    if len(points) != len(left) or len(left) != len(right) or points[0] != points[-3]:
        raise ValueError('AI spline layout')
    # Minimise discrete bending energy, moving only across the lane.
    # Limit changes on ramps, at crests and on bridge approaches.
    def bend(a, i, j):
        return a[i-1][j] - 2*a[i][j] + a[(i+1)%n][j]

    def energy(a):
        return sum(bend(a,i,j)**2 for i in range(n) for j in (0,1))

    out = list(anchors)
    grade = []
    for i,p in enumerate(anchors):
        grade.append(abs(p[2]-anchors[i-1][2])/max(.01,math.dist(p,anchors[i-1])))
    for _ in range(5):
        old = out.copy()
        for i,p in enumerate(anchors):
            a,b = left[3*i],right[3*i]
            u,v = a[0]-b[0],a[1]-b[1]
            width = math.hypot(u,v)
            u,v = u/width,v/width
            offset = (p[0]-b[0])*u+(p[1]-b[1])*v
            limit = .15/(1+12*max(grade[(i+j)%n] for j in range(-2,3)))
            grad = sum(d*(bend(old,i-1,j)-2*bend(old,i,j)+bend(old,(i+1)%n,j))
                       for j,d in enumerate((u,v)))
            step = (old[i][0]-p[0])*u+(old[i][1]-p[1])*v-.055*grad
            if .25 < offset < width-.25:
                step = max(-limit,.25-offset,min(step,limit,width-.25-offset))
                out[i] = p[0]+step*u,p[1]+step*v,p[2]
    before,after = energy(anchors),energy(out)
    if after < before:
        m.set_verts(node,[(x+out[i//3%n][0]-anchors[i//3%n][0],
                           y+out[i//3%n][1]-anchors[i//3%n][1],z)
                          for i,(x,y,z) in enumerate(points)])
    return max(grade), min(before,after)/max(before,1e-10)


def apex(m,left,right):
    """Shift the whole family of lanes together, preserving overtaking space."""
    nodes=m.find('ai_line')
    lines=[m.verts(node) for node in nodes]
    mid=[tuple((x+y)*.5 for x,y in zip(a,b)) for a,b in zip(left[:-3:3],right[:-3:3])]
    n=len(mid)
    if n<8 or not lines:
        return 0.
    raw=[]
    axes=[]
    limits=[]
    for i,p in enumerate(mid):
        a,b=left[3*i],right[3*i]
        width=math.hypot(a[0]-b[0],a[1]-b[1])
        if width<1.6:
            return 0.
        axis=((a[0]-b[0])/width,(a[1]-b[1])/width)
        axes.append(axis)
        def lateral(q):
            return sum((q[j]-p[j])*axis[j] for j in (0,1))
        offsets=[lateral(line[i*3]) for line in lines]
        clearance=max(0.,width/2-max(map(abs,offsets))-.48)
        prev,nxt=mid[i-1],mid[(i+1)%n]
        d=max(.01,math.dist(prev,p)*math.dist(p,nxt))
        curve=(lateral(prev)+lateral(nxt))/d
        grade=abs(prev[2]-nxt[2])/max(.01,math.dist(prev,nxt))
        limits.append(min(.32,clearance)/(1+15*grade))
        # Broad bends favour a modest inside line. Avoid cutting hairpins.
        raw.append(max(-1.,min(1.,curve/.085))*max(0.,min(1.,(.155-abs(curve))/.055)))
    for _ in range(3):
        raw=[(raw[i-1]+2*x+raw[(i+1)%n])*.25 for i,x in enumerate(raw)]
    shifts=[x*c for x,c in zip(raw,limits)]
    for node,line in zip(nodes,lines):
        out=[]
        for j,(x,y,z) in enumerate(line):
            k=(j//3)%n
            u,v=axes[k]
            out.append((x+u*shifts[k],y+v*shifts[k],z))
        m.set_verts(node,out)
    return max(map(abs,shifts))


def profile(data, traction, slope):
    buf = bytearray(xor_transform(data))
    if not buf or len(buf)%RECORD_STRIDE:
        raise ValueError('AI stride')
    loss = max(0,1-traction/100)
    ramp = min(.05,slope*.25)
    for start in range(0,len(buf),RECORD_STRIDE):
        for off in (0x50,0x78,0x7C,0xA8):
            x, = struct.unpack_from('<f',buf,start+off)
            if not math.isfinite(x):
                raise ValueError('AI float')
            y = min(12,x*(1.06+.34*loss+ramp)) if off==0x50 else x*(1-.18*loss-ramp*.5)
            struct.pack_into('<f',buf,start+off,y)
    return xor_transform(bytes(buf))


def tune(stage,k,grips):
    slope = 0
    for ext in ('_meta.fso','_meta_rev.fso'):
        path = stage/'Tracks'/(k+ext)
        m = MetaFso.load(path)
        bounds = [m.verts(m.find('ai_'+side)[0]) for side in ('left','right')]
        results = [smooth(m,i,*bounds) for i in m.find('ai_line')]
        logging.info('6C %s max lane shift %.3f m',path.name,apex(m,*bounds))
        slope = max(slope,max(g for g,_ in results))
        logging.info('5X1 %s slope %.3f bend ratio %s',path.name,slope,[round(r,4) for _,r in results])
        path.write_bytes(m.serialize())
    name = f'class_AI_{k}.bin'
    for path in [stage/name,*stage.glob('AI_Presets/*/'+name)]:
        path.write_bytes(profile(path.read_bytes(),grips[0],slope))


def braking(path,grips):
    """Speed envelope for tight turns. Follow track order even across bridges."""
    m=MetaFso.load(path)
    a,b=[m.verts(m.find('ai_'+s)[0])[:-3:3] for s in ('left','right')]
    p=[tuple((x+y)/2 for x,y in zip(l,r)) for l,r in zip(a,b)]
    n=len(p)
    mu=grips[0]/100
    envelope=[400.]*n
    for i,(x,y,z) in enumerate(p):
        u,v,_=p[i-1]
        r,s,_=p[(i+1)%n]
        curvature=2*abs((u-x)*(s-y)-(v-y)*(r-x))/max(.001,
            math.hypot(u-x,v-y)*math.hypot(r-x,s-y)*math.hypot(u-r,v-s))
        if curvature<.055:
            continue
        # 6A Practice laps 3/4: 10.14 m/s on medium bends, about 5 on hairpins.
        # Blend toward the original conservative envelope on the tightest turns.
        blend=max(0.,min(1.,(.135-curvature)/.035))
        target=max(2.6**2,(7.2+blend*2.6)*mu/curvature)
        distance=0.
        for j in range(n):
            h=(i-j)%n
            available=max(0,distance-2.2)
            drop=max(0,p[h][2]-z)
            envelope[h]=min(envelope[h],target+max(0,2*4.9*mu*available-19.62*drop))
            distance+=math.dist(p[h],p[h-1])
            if distance>32:
                break
    return b'BRK1'+b''.join(struct.pack('<ffff',*point,math.sqrt(limit)) for point,limit in zip(p,envelope))
