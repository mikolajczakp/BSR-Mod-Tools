"""Shared metre samples for editor verges, fences and their 2D preview."""
from bisect import bisect_right
from collections import defaultdict
import math
import bsr_track_gen as T


class Corridor:
    def __init__(self,layout,axis,stations):
        self.layout,self.axis = layout,axis
        self.stations = stations
        self.step = axis.length/len(stations)
        self.half = h = layout.width/2
        self.warnings = set()
        self.conflicts = []
        self.openings = []
        self.rows = []
        self.gravel = []
        self.grass = []
        self.sand = []
        self.edges = {1:[], -1:[]}
        sizes = layout.max_verges()
        # A normal must stop before the centre of its arc. Extend the cap
        # through both neighbouring samples, then taper back on the straight.
        caps = []
        for seg,end in zip(axis.segments,axis.ends):
            if seg.curvature:
                k = int(seg.curvature<0)
                limit = 1/abs(seg.curvature)-h-.07
                if limit<sizes[k]:
                    caps.append((k,(end-axis.origin-seg.length/2)%axis.length,seg.length/2,limit))
        points = [axis.at(s) for s in stations]
        cell = 2*(h+max(sizes)+.1)
        grid = defaultdict(list)
        for i,(x,y,_,_) in enumerate(points):
            grid[math.floor(x/cell),math.floor(y/cell)].append(i)
        bridges = getattr(axis,'bridge_zones',[])
        self.deck = [T.in_zone(bridges,s,axis.length) for s in stations]
        for i,(s,(x,y,u,v)) in enumerate(zip(stations,points)):
            idx,t = self.blend(s)
            material = layout.material(self.interval(s+self.step/2))
            self.gravel.append(material=='gravel')
            self.grass.append(material=='grass')
            self.sand.append(material=='sand')
            va,vb = layout.verges[idx],layout.verges[(idx+1)%len(layout.verges)]
            requested = [(va[k] or v)*(1-t)+(vb[k] or v)*t for k,v in enumerate((layout.left,layout.right))]
            widths = requested.copy()
            for k,mid,span,limit in caps:
                d = abs(mid-s)
                d = max(0.,min(d,axis.length-d)-span-self.step)
                widths[k] = min(widths[k],max(.08,limit)+.48*d)
            # For facing straights, reserve half of the empty space for each
            # verge. The deck and the road below it occupy separate levels.
            cx,cy = math.floor(x/cell),math.floor(y/cell)
            for a in range(cx-1,cx+2):
                for b in range(cy-1,cy+2):
                    for j in grid.get((a,b),()):
                        delta = abs(i-j)*self.step
                        if min(delta,axis.length-delta)<2*h or self.deck[i]!=self.deck[j]:
                            continue
                        q,r,du,dv = points[j]
                        if getattr(axis,'crossings',[]) and abs(u*du+v*dv)<.94:
                            continue
                        dx,dy = q-x,r-y
                        lateral = dy*u-dx*v
                        if abs(lateral)<.001:
                            continue
                        room = (dx*dx+dy*dy)/(2*abs(lateral))-h-.07
                        k = int(lateral<0)
                        if room<0 and not getattr(axis,'level_zones',[]):
                            self.warnings.add('Sprawdź odstęp jezdni')
                        widths[k] = min(widths[k],max(.08,room))
            if widths!=requested:
                self.warnings.add('Zwężono pobocze')
            self.rows.append((-h-widths[1],-h,h,h+widths[0]))
        for cr in getattr(axis,'crossings',[]):
            if cr.mode!='most':
                trim = (h+max(sizes))/max(.001,math.tan(cr.angle/2))+1.2+self.step
                self.openings.extend((s-trim,s+trim) for s in (cr.s1,cr.s2))
        cuts = sorted(set(stations+axis.knot_s+[axis.length]))
        for side in self.edges if layout.walls else ():
            for a,b in zip(cuts,cuts[1:]):
                if b-a>1e-7 and self.enabled((a+b)/2,side):
                    self.edges[side].append((a,b,self.point(a,side),self.point(b,side)))
        self.check_edges()

    def check_edges(self):
        # Compare actual segments, including the seam. Bridge decks are
        # separate layers and intentional level junctions have open ends.
        grid = defaultdict(list)
        def cross(p,q,r):
            return (q[0]-p[0])*(r[1]-p[1])-(q[1]-p[1])*(r[0]-p[0])

        def add(kind,s,t,p,q):
            mid = (s+t)/2
            if T.in_zone(self.openings,mid,self.axis.length):
                return
            deck = T.in_zone(getattr(self.axis,'bridge_zones',[]),mid,self.axis.length)
            x,y = min(p[0],q[0]),min(p[1],q[1])
            u,v = max(p[0],q[0]),max(p[1],q[1])
            for i in range(math.floor(x/3),math.floor(u/3)+1):
                for j in range(math.floor(y/3),math.floor(v/3)+1):
                    bucket = grid[i,j,deck]
                    for other,a,b,r,z,x0,y0,u0,v0 in bucket:
                        if u<x0 or x>u0 or v<y0 or y>v0:
                            continue
                        if other==kind and (a==t or b==s or (a==0 and t==self.axis.length)):
                            continue
                        if cross(p,q,r)*cross(p,q,z)<=0 and cross(r,z,p)*cross(r,z,q)<=0:
                            self.warnings.add('Kolizja płotu' if max(abs(kind),abs(other))==2 else 'Kolizja jezdni')
                            self.conflicts.extend([(p,q),(r,z)])
                    bucket.append((kind,s,t,p,q,x,y,u,v))
        for side in self.edges:
            pts = [self.axis.offset(s,side*self.half) for s in self.stations]
            for i,s in enumerate(self.stations):
                j = (i+1)%len(pts)
                add(side,s,self.stations[j] or self.axis.length,pts[i],pts[j])
            for span in self.edges[side]:
                add(2*side,*span)

    def interval(self,s):
        return bisect_right(self.axis.knot_s,s%self.axis.length)-1

    def enabled(self,s,side):
        if not self.layout.walls or T.in_zone(self.openings,s,self.axis.length):
            return False
        return self.layout.fences[self.interval(s)][2+int(side<0)]

    def blend(self,s):
        s %= self.axis.length
        i = self.interval(s)
        a = self.axis.knot_s[i]
        b = self.axis.knot_s[i+1] if i+1<len(self.axis.knot_s) else self.axis.length
        t = (s-a)/max(1e-9,b-a)
        return i,t*t*(3-2*t)

    def offset(self,s,side):
        s %= self.axis.length
        k = int(side<0)
        i,t = self.blend(s)
        rows = self.layout.fences
        default = self.layout.gap(k)
        j = min(len(self.rows)-1,int(s/self.step))
        f = s/self.step-j
        col = 0 if k else 3
        width = abs(self.rows[j][col]*(1-f)+self.rows[(j+1)%len(self.rows)][col]*f)-self.half
        def distance(idx):
            inset = self.layout.verges[idx][k+2]
            return width-inset if inset is not None else (rows[idx][k] or default)
        gap = distance(i)*(1-t)+distance((i+1)%len(rows))*t
        maximum = width-.02
        if gap<.05-1e-6:
            self.warnings.add('Płot ograniczono do 5 cm od asfaltu')
        if gap>maximum+1e-6:
            self.warnings.add('Płot dosunięty do jezdni')
        return self.half+max(.05,min(gap,maximum))

    def point(self,s,side):
        return self.axis.offset(s,side*self.offset(s,side))
