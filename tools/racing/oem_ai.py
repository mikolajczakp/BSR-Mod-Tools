"""6F.9. Sample native Bezier paths, projecting onto actual collision heights."""
import math
import struct
from collections import defaultdict
from bisect import bisect_left
from race_ai import MetaFso

KEYS=('real80','de_sluis','baanbreker','evmc','mach','velodrome','kzs','zwolle')

def curve(meta):
    v=meta.verts(meta.find('ai_line')[0])
    if len(v)%3 or len(v)<27 or math.dist(v[0],v[-3])>.01:
        raise ValueError('Open OEM line')
    points=[]
    for i in range(0,len(v)-3,3):
        a,b,c,d=v[i],v[i+2],v[i+4],v[i+3]
        for j in range(32):
            t=j/32
            u=1-t
            points.append(tuple(u**3*x+3*u*u*t*y+3*u*t*t*z+t**3*w for x,y,z,w in zip(a,b,c,d))[:2])
    points.append(points[0])
    length=[0.]
    for a,b in zip(points,points[1:]):
        length.append(length[-1]+math.dist(a,b))
    n=round(length[-1]/1.5)
    if not 8<=n<=8192:
        raise ValueError('Invalid OEM length')
    for j in range(n):
        s=length[-1]*j/n
        i=max(1,bisect_left(length,s))
        f=(s-length[i-1])/max(1e-10,length[i]-length[i-1])
        yield tuple(x+f*(y-x) for x,y in zip(points[i-1],points[i]))

def terrain(file):
    data=file.read_bytes()
    if data[:12]!=b'FST_Terrain\0':
        raise ValueError(file)
    n,m=struct.unpack_from('<II',data,12)
    cells=defaultdict(list)
    for i in range(m):
        ids=struct.unpack_from('<III',data,24+12*n+60*i)
        a,b,c=[struct.unpack_from('<fff',data,20+12*j) for j in ids]
        u,v=b[0]-a[0],b[1]-a[1]
        r,s=c[0]-a[0],c[1]-a[1]
        det=u*s-r*v
        if abs(det)<1e-8: continue
        def span(k):
            vals=[math.floor(p[k]/4) for p in (a,b,c)]
            return range(min(vals),max(vals)+1)
        for x in span(0):
            for y in span(1):
                cells[x,y].append((a,b,c,u,v,r,s,det))
    def heights(x,y):
        for a,b,c,u,v,r,s,det in cells[math.floor(x/4),math.floor(y/4)]:
            dx,dy=x-a[0],y-a[1]
            h,k=(dx*s-dy*r)/det,(dy*u-dx*v)/det
            if min(h,k,1-h-k)>=-1e-5:
                yield a[2]+h*(b[2]-a[2])+k*(c[2]-a[2])
    return heights

def route(meta,heights):
    prev=meta.verts(meta.find('grid')[0])[0][2]
    road=[]
    for x,y in curve(meta):
        prev=min(heights(x,y),key=lambda z:abs(z-prev))
        road.append((x,y,prev))
    return road

def profiles(folder,key):
    heights=terrain(folder/(key+'_high.fst'))
    paths=[route(MetaFso.load(folder/(key+s)),heights)
           for s in ('_meta.fso','_meta_rev.fso')]
    a,b=paths
    if len(a)!=len(b) or any(math.dist(p,q)>.1 for p,q in zip(a,b[:1]+b[:0:-1])):
        raise ValueError('OEM direction mismatch '+key)
    for road in paths:
        for p,q in zip(road,road[1:]+road[:1]):
            if not (1.<math.dist(p,q)<2. and abs(p[2]-q[2])<.45):
                raise ValueError('OEM road discontinuity '+key)
        # 6F planner derives limits from XYZ and current grip at run time.
        yield b'BRK1'+b''.join(struct.pack('<4f',*p,20.) for p in road)

def prepare(P):
    for key in KEYS:
        for rev,data in enumerate(profiles(P.DATA/'Tracks',key)):
            dst=P.JOBS/f'oem-{key}-{rev}.brake'
            if not dst.is_file() or dst.read_bytes()!=data:
                P.write(dst,data)
