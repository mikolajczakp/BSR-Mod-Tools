"""Constrained triangulation of terrain outside the road footprint (metres)."""
import math
from collections import defaultdict, deque
from itertools import pairwise


def orient(a,b,c):
    return (b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])


def key(a,b):
    return (a,b) if a<b else (b,a)


def circle(v,t):
    a,b,c = (v[i] for i in t)
    u,w = b[0]-a[0], b[1]-a[1]
    x,y = c[0]-a[0], c[1]-a[1]
    d = 2*(u*y-w*x)
    if abs(d)<1e-12:
        raise ValueError("collinear_ground")
    p,q = u*u+w*w, x*x+y*y
    dx,dy = (p*y-q*w)/d, (q*u-p*x)/d
    return a[0]+dx,a[1]+dy,dx*dx+dy*dy


def delaunay(v, ids, cx, cy, span):
    # Bowyer-Watson. Retire circumcircles entirely left of the sweep.
    n = len(v)
    pts = v+[(cx-64*span,cy-32*span),(cx+64*span,cy-32*span),(cx,cy+64*span)]
    seed = (n,n+1,n+2)
    active = {seed:circle(pts,seed)}
    done = []
    for i in sorted(ids,key=lambda i:(pts[i][0],pts[i][1],i)):
        x,y = pts[i][:2]
        rim = {}
        for t,(a,b,r2) in list(active.items()):
            dx = x-a
            if dx>0 and dx*dx>r2+1e-9:
                done.append(t)
                del active[t]
            elif dx*dx+(y-b)**2 <= r2+1e-10:
                del active[t]
                for j,k in pairwise((*t,t[0])):
                    if (k,j) in rim:
                        del rim[k,j]
                    else:
                        rim[j,k] = True
        if not rim:
            raise ValueError("ground_insertion")
        for a,b in rim:
            t = a,b,i
            active[t] = circle(pts,t)
    return [t for t in done+list(active) if max(t)<n]


def constrained(v, triangles, boundary):
    # Recover missing boundary edges by flipping intersecting diagonals.
    sides = defaultdict(set)
    def change(t,add):
        for i,j in pairwise((*t,t[0])):
            k = key(i,j)
            if add:
                sides[k].add(t)
            else:
                sides[k].remove(t)
                if not sides[k]:
                    del sides[k]
    for t in triangles:
        change(t,True)
    fixed = set()
    for a,b in boundary:
        target = key(a,b)
        def crosses(c,d):
            return (orient(v[a],v[b],v[c])*orient(v[a],v[b],v[d]) < -1e-12 and
                    orient(v[c],v[d],v[a])*orient(v[c],v[d],v[b]) < -1e-12)
        if target not in sides:
            pending = deque(e for e in sides if crosses(*e))
            for _ in range(8*(len(pending)+1)**2):
                if not pending or target in sides:
                    break
                c,d = pending.popleft()
                if (c,d) in fixed or len(sides[c,d])!=2:
                    raise ValueError("boundary_overlap")
                t,u = sides[c,d]
                p,q = (next(i for i in tri if i not in (c,d)) for tri in (t,u))
                if orient(v[p],v[q],v[c])*orient(v[p],v[q],v[d]) >= -1e-12:
                    pending.append((c,d))
                    continue
                change(t,False)
                change(u,False)
                for k in (c,d):
                    change((p,q,k) if orient(v[p],v[q],v[k])>0 else (q,p,k),True)
                if crosses(p,q):
                    pending.append(key(p,q))
        if target not in sides:
            raise ValueError("missing_boundary")
        fixed.add(target)
    # Boundary is oriented with the road on its left. Flood the right side.
    todo = []
    for a,b in boundary:
        for t in sides[key(a,b)]:
            if (b,a) in pairwise((*t,t[0])):
                todo.append(t)
    seen = set()
    while todo:
        t = todo.pop()
        if t in seen:
            continue
        seen.add(t)
        for a,b in pairwise((*t,t[0])):
            e = key(a,b)
            if e not in fixed:
                todo.extend(sides[e]-seen)
    return sorted(seen)


def ground(w):
    from bsr_track_gen import GRASS_INDEX
    v = w.vertices
    boundary = []
    n = len(w.deck)
    for i,raised in enumerate(w.deck):
        if i in w.skipped:
            continue
        a,b = i*4,((i+1)%n)*4
        if not raised:
            boundary.extend([(a,b),(b+3,a+3)])
        if raised != w.deck[i-1]:
            for j in range(a,a+3):
                boundary.append((j,j+1) if raised else (j+1,j))
    for a,b,c,*_ in w.corners:
        boundary.extend([(a,b),(b,c)])
    edge_ids = sorted({i for e in boundary for i in e})
    if not edge_ids:
        raise ValueError("no_ground")
    xmin,ymin = [math.floor(min(p[k] for p in v)/6)*6-12 for k in (0,1)]
    xmax,ymax = [math.ceil(max(p[k] for p in v)/6)*6+12 for k in (0,1)]
    ids = list(edge_ids)
    frame = set()
    # Inverse distance height interpolation. Keep bridge heights off the field.
    for x in range(xmin,xmax+1,6):
        for y in range(ymin,ymax+1,6):
            near = sorted(((v[j][0]-x)**2+(v[j][1]-y)**2,j) for j in edge_ids)[:16]
            if near[0][0]<1:
                continue
            weight = sum(1/d for d,j in near)
            z = sum(v[j][2]/d for d,j in near)/weight
            if x in (xmin,xmax) or y in (ymin,ymax):
                frame.add(len(v))
            ids.append(len(v))
            v.append((float(x),float(y),z))
    base = delaunay(v,ids,(xmin+xmax)/2,(ymin+ymax)/2,max(xmax-xmin,ymax-ymin))
    fill = constrained(v,base,boundary)
    for t in fill:
        w.face(t,GRASS_INDEX)
        for a,b in pairwise((*t,t[0])):
            if a in frame and b in frame and (v[a][0]==v[b][0] or v[a][1]==v[b][1]):
                w.frame.add((a,b))
    # Discard unused grid points inside the road, retaining original strip IDs.
    used = sorted(set(range(4*n)) | {i for t in w.faces for i in t})
    remap = {i:j for j,i in enumerate(used)}
    w.vertices = [v[i] for i in used]
    w.faces = [tuple(remap[i] for i in t) for t in w.faces]
    w.frame = {(remap[a],remap[b]) for a,b in w.frame}
    if any(w.deck):
        clearance(w)


def clearance(w):
    """Minimum deck-top gap to lower road in projected overlaps.
    The minimum between linear triangles occurs at an overlap polygon vertex.
    """
    import bsr_track_gen as T
    v = w.vertices
    n = len(w.deck)
    def cells(t):
        x,y = [range(math.floor(min(v[i][j] for i in t)/5),
                     math.floor(max(v[i][j] for i in t)/5)+1) for j in (0,1)]
        return [(a,b) for a in x for b in y]
    grid = defaultdict(set)
    spans = w.strip_ids
    for k,t in enumerate(w.faces[:w.terrain_start]):
        if k//6>=len(spans) or not w.deck[spans[k//6]]:
            for cell in cells(t):
                grid[cell].add(k)
    seen = set()
    for k,t in enumerate(w.faces[:6*len(spans)]):
        idx = spans[k//6]
        if not w.deck[idx]:
            continue
        station = w.stations[idx]+w.axis.length/(2*n)
        zones = [i for i,zone in enumerate(w.axis.bridge_zones) if T.in_zone([zone],station,w.axis.length)]
        limit = max(w.axis.deck_limits[i] for i in zones)
        a = [v[i] for i in t]
        for j in set().union(*(grid[cell] for cell in cells(t))):
            if j//6<len(spans) and min((idx-spans[j//6])%n,(spans[j//6]-idx)%n)<=1:
                continue
            b = [v[i] for i in w.faces[j]]
            points = [p for p in a if T.tri_contains(b,*p[:2])]
            points.extend(p for p in b if T.tri_contains(a,*p[:2]))
            for p,q in pairwise(a+a[:1]):
                for r,s in pairwise(b+b[:1]):
                    hit = T._seg_hit(p,q,r,s)
                    if hit:
                        points.append(hit[2:4])
            for p in points:
                seen.update(zones)
                gap = T.tri_z(a,*p[:2])-T.tri_z(b,*p[:2])
                if w.min_gap is None or gap<w.min_gap:
                    w.min_gap = gap
                if gap < limit-0.002:
                    w.issue("deck_gap",idx)
    if len(seen)!=len(w.axis.bridge_zones):
        w.issue("unverified_bridge")
