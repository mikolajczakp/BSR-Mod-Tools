import math,re,hashlib
import bsr_reverse as rev
from bsr_fso_meta import MetaFso
from bsr_fst import Fst,query
from bsr_track_gen import tri_contains,tri_z

def dist(p,a,b):
    dx,dy=b[0]-a[0],b[1]-a[1]
    t=max(0,min(1,((p[0]-a[0])*dx+(p[1]-a[1])*dy)/max(1e-10,dx*dx+dy*dy)))
    return math.hypot(p[0]-a[0]-t*dx,p[1]-a[1]-t*dy)

def probe(fst,p):
    x,y,z=p
    ground=[]
    barrier=100.
    # Query adjacent cells as well as the centre when testing vertical edges.
    ids=set()
    for dx in (-.25,0,.25):
        for dy in (-.25,0,.25):
            ids.update(query(fst,x+dx,y+dy))
    for j in ids:
        t=fst.tris[j]
        pts=fst.tri_points(t)
        if abs(t.normal[2])<.45 and max(q[2] for q in pts)-min(q[2] for q in pts)>.05:
            if max(q[2] for q in pts)>z+.03 and min(q[2] for q in pts)<z+.25:
                barrier=min(barrier,*(dist(p,q,pts[i-1]) for i,q in enumerate(pts)))
        elif tri_contains(pts,x,y):
            h=tri_z(pts,x,y)
            ground.append((abs(h-z),t.aux,h))
    return min(ground,default=(999,-1,0)),barrier,any(abs(h-z)>.6 for _,_,h in ground)

def gates(meta):
    pts={int(n[-2:]):meta.verts(i) for i,n in enumerate(meta.names()) if re.search('checkpoint[0-9]+$',n.lower())}
    return [tuple((a+b)*.5 for a,b in zip(v[0],v[3])) for _,v in sorted(pts.items())]
def check(a,b):
    x,y=gates(a),gates(b)
    assert len(x)==len(y)
    return max(math.dist(p,q) for p,q in zip(x,y[:1]+y[1:][::-1]))
def generate(src,target):
    manifest={}
    for key in rev.TRACKS:
        norm=key+'_meta.fso'
        inv=key+'_meta_rev.fso'
        print(key,'gate error before',round(check(MetaFso.load(src/norm),MetaFso.load(src/inv)),3))
        fst=Fst.load(src/(key+'_high.fst'))
        for file in (norm,inv):
            m=MetaFso.load(src/file)
            ns={n.lower():i for i,n in enumerate(m.names())}
            for i in m.find('grid'):
                vs=m.verts(i)
                if key.lower() in ('real80','mach','baanbreker'):
                    a,b=vs[0],vs[3]
                    n=math.dist(a[:2],b[:2])
                    u,v=(b[0]-a[0])/n,(b[1]-a[1])/n
                    for shift in [0]+[sign*j*.05 for j in range(1,21) for sign in (-1,1)]:
                        test=[(x-v*shift,y+u*shift,z) for x,y,z in vs]
                        x,y,z=[(p+q)*.5 for p,q in zip(test[0],test[3])]
                        if all(probe(fst,(x+u*t,y+v*t,z))[0][1]==3 for t in (0,-.4,.4)):
                            m.set_verts(i,test)
                            vs=test
                            break
                def adjust(p):
                    (dz,mat,h),_,_=probe(fst,p)
                    if dz>2:raise ValueError((key,p,dz))
                    return p[:2]+(h,)
                a,b=adjust(vs[0]),adjust(vs[3])
                if max(abs(a[2]-vs[0][2]),abs(b[2]-vs[3][2]))>.03:
                    m.set_verts(i,[tuple(u+(v-u)*t for u,v in zip(a,b)) for t in (0,0,1/3,1,2/3,1)])
            for n,i in ns.items():
                if re.search(r'pitpos[0-9]+$',n):
                    m.set_verts(i,m.verts(ns[n.replace('pitpos','gridpos')]))
            buf=m.serialize()
            (target/file).write_bytes(buf)
            manifest[file]=hashlib.sha256(buf).hexdigest()
        if check(MetaFso.load(target/norm),MetaFso.load(target/inv))>=.01: raise ValueError(key)
    return manifest
