"""Independent route drafts and project storage. All coordinates in metres."""
from dataclasses import dataclass, replace
import json
import math
from pathlib import Path
import re
import scene
import paddock
from placements import project_path
import road_profile

ROOT = scene.ROOT/'BSR_AI_WORKSPACE'/'WORLD_PROJECTS'/'Trasy'


def catalogue():
    for path in sorted(ROOT.glob('*/layout.json')):
        try:
            data = json.loads(path.read_bytes())
            r = float(data['editor_radius'])
            if .1<=r<=500 and 'ctrl' in data:
                yield path.parent.name,path,r
        except (ValueError,TypeError,OSError,KeyError):
            continue


def paths(source,name):
    objects = project_path(source,name)
    prefix = objects.name.removesuffix('.objects.json')
    return (objects,objects.with_name(prefix+'.environment.json'),objects.with_name(prefix+'.terrain.json'))


def available(name):
    name = re.sub(r'[^\w-]+','_',name)[:40] or 'Tor'
    i = 1
    while (ROOT/f'{name}_{i}').exists():
        i += 1
    return f'{name}_{i}'


def destination(name):
    if (not re.fullmatch(r'[\w-]{1,48}',name) or
            re.fullmatch(r'CON|PRN|AUX|NUL|COM\d|LPT\d',name,re.I)):
        raise ValueError('Nazwa powinna mieć 1–48 liter, cyfr, znaków _ lub -.')
    path = ROOT/name/'layout.json'
    if path.resolve().parent.parent!=ROOT.resolve():
        raise ValueError('Nieprawidłowy katalog projektu.')
    return path


class Project:
    def __init__(self,source,name,radius):
        self.source,self.name = source,name
        self.original = None
        self.path = None
        self.metadata = {}
        if source is None:
            layout = scene.v1.Layout('Tor',[])
            self.suggestion = available('Tor')
        elif isinstance(source,Path):
            self.original = source.read_bytes()
            self.metadata = json.loads(self.original)
            layout = scene.v1.Layout.from_json(source)
            if source.parent.parent==ROOT and source.name=='layout.json':
                self.path = source
            self.suggestion = source.parent.name if self.path else available(layout.name)
        else:
            layout = paddock.layout() if source is paddock.layout else source
            self.suggestion = available(layout.name)
        self.initial = Draft(road_profile.adapt(layout,self.metadata),radius,bool(layout.ctrl))

    def check(self,name):
        path = destination(name)
        if path==self.path:
            if path.read_bytes()!=self.original:
                raise ValueError('Projekt zmienił się poza edytorem. Zapisz pod nową nazwą.')
        elif path.parent.exists():
            raise ValueError('Ta nazwa jest już zajęta. Wybierz inną.')
        return path

    def save(self,name,draft):
        draft.axis()
        path = self.check(name)
        data = dict(self.metadata)
        data.update(json.loads(draft.layout.to_json()))
        data.update(name=name,editor_radius=draft.radius)
        data['editor_profile'] = dict(left=draft.layout.left,right=draft.layout.right,
                                      radii=draft.layout.radii,gaps=draft.layout.gaps,fences=draft.layout.fences,
                                      verges=draft.layout.verges,surface=draft.layout.surface,
                                      surfaces=draft.layout.surfaces,fence_style=draft.layout.fence_style,
                                      fence_height=draft.layout.fence_height,fence_styles=draft.layout.fence_styles,
                                      fence_posts=draft.layout.fence_posts)
        content = json.dumps(data,ensure_ascii=False,indent=1,allow_nan=False)
        if path==self.path:
            scene.diag.atomic(path.with_suffix('.json.bak'),self.original.decode('utf8'))
        else:
            copies = []
            if self.source is not None:
                for src,dst in zip(paths(self.source,self.name),paths(path,name)):
                    if src.is_file():
                        copies.append((dst,src.read_bytes()))
            path.parent.mkdir(parents=True,exist_ok=False)
            for dst,raw in copies:
                with dst.open('xb') as f:
                    f.write(raw)
        scene.diag.atomic(path,content)
        return path


@dataclass(frozen=True)
class Draft:
    layout: object
    radius: float
    closed: bool

    @property
    def points(self):
        return self.layout.ctrl

    def update(self,**changes):
        return replace(self,layout=replace(self.layout,**changes))

    def move(self,i,p):
        pts = self.points.copy()
        pts[i] = p
        return self.update(ctrl=pts)

    def elevate(self,i,height):
        heights = self.layout.heights.copy() or [0.]*len(self.points)
        heights[i] = round(float(height),3)
        return self.update(heights=heights)

    def smooth(self):
        # A periodic, distance-weighted pass keeps a constant slope intact.
        # Hermite derivatives are quadratic on each interval. Inspect the
        # interior extremum too, so very short spans cannot escape the limit.
        axis = self.axis()
        heights = []
        for i,s in enumerate(axis.knot_s):
            a,za = axis._knot(i-1)
            b,zb = axis._knot(i+1)
            linear = za+(zb-za)*(s-a)/(b-a)
            heights.append(.6*axis.knot_z[i]+.4*linear)
        candidate = self.update(heights=heights)
        axis = candidate.axis()
        stations = axis.knot_s+[axis.length]
        peak = 0.
        for a,b in zip(stations,stations[1:]):
            d0,dm,d1 = axis.dz(a),axis.dz((a+b)/2),axis.dz(b)
            A = 2*(d0+d1-2*dm)
            B = d1-d0-A
            peak = max(peak,abs(d0),abs(d1))
            if A and 0 < -B/(2*A) < 1:
                peak = max(peak,abs(d0-B*B/(4*A)))
        if peak>self.layout.max_grade>0:
            mean = sum(heights)/len(heights)
            heights = [mean+(z-mean)*self.layout.max_grade/peak for z in heights]
        return self.update(heights=[round(z,6) for z in heights])

    def set_radius(self,i,radius):
        radii = list(self.layout.radii)
        radii[i] = radius
        return self.update(radii=tuple(radii))

    def insert(self,i,p):
        if len(self.points)>=500:
            raise ValueError('Osiągnięto 500 punktów obsługiwanych przez podgląd.')
        pts = self.points.copy()
        heights = self.layout.heights.copy()
        if heights:
            j = i%len(pts)
            a,b = math.dist(pts[i-1],p),math.dist(p,pts[j])
            t = a/max(1e-8,a+b)
            heights.insert(i,round(heights[i-1]*(1-t)+heights[j]*t,6))
        rows = self.layout.fences
        verges = self.layout.verges
        verge = (None,)*4
        row = (None,None,True,True)
        if self.closed and rows:
            prev,nxt = rows[i-1],rows[i%len(rows)]
            a,b = math.dist(pts[i-1],p),math.dist(p,pts[i%len(pts)])
            t = a/max(1e-8,a+b)
            row = tuple(None if prev[k] is nxt[k] is None else
                        round((prev[k] or self.layout.gap(k))*(1-t)+(nxt[k] or self.layout.gap(k))*t,2)
                        for k in range(2))+prev[2:]
            va,vb = verges[i-1],verges[i%len(rows)]
            widths = (self.layout.left,self.layout.right)
            verge = tuple(None if va[k] is vb[k] is None else
                          round((va[k] or widths[k])*(1-t)+(vb[k] or widths[k])*t,3)
                          for k in range(2))+tuple(round(va[k]*(1-t)+vb[k]*t,3)
                          if va[k] and vb[k] else None for k in (2,3))
        pts.insert(i,p)
        radii = self.layout.radii
        materials = self.layout.surfaces
        styles = self.layout.fence_styles
        return self.update(ctrl=pts,heights=heights,crossings=self.remap(i,1),
                           fence_styles=styles[:i]+(styles[i-1] if self.closed else (None,None),)+styles[i:],
                           surfaces=materials[:i]+(materials[i-1] if self.closed else None,)+materials[i:],
                           verges=verges[:i]+(verge,)+verges[i:],
                           radii=radii[:i]+(None,)+radii[i:],fences=rows[:i]+(row,)+rows[i:])

    def remove(self,i):
        pts = self.points.copy()
        heights = self.layout.heights.copy()
        pts.pop(i)
        if heights:
            heights.pop(i)
        radii = self.layout.radii
        result = self.update(ctrl=pts,heights=heights,crossings=self.remap(i,-1),
                             fence_styles=self.layout.fence_styles[:i]+self.layout.fence_styles[i+1:],
                             surfaces=self.layout.surfaces[:i]+self.layout.surfaces[i+1:],
                             verges=self.layout.verges[:i]+self.layout.verges[i+1:],
                             radii=radii[:i]+radii[i+1:],fences=self.layout.fences[:i]+self.layout.fences[i+1:])
        return replace(result,closed=self.closed and len(pts)>=4)

    def remap(self,i,step):
        rows = [dict(x) for x in self.layout.crossings]
        for row in rows:
            for field in ('a','b'):
                if field in row:
                    old = int(row[field])
                    if old==i and step<0:
                        row[field] = min(i,len(self.points)-2)
                    elif old>=i:
                        row[field] = old+step
        return rows if len(self.points)+step>=4 else []

    def axis(self):
        if len(self.points)<4:
            raise ValueError('Dodaj co najmniej 4 punkty.')
        if not self.closed:
            raise ValueError('Kliknij pierwszy punkt, aby zamknąć pętlę.')
        if sum(math.dist(p,self.points[i-1]) for i,p in enumerate(self.points))>4000:
            raise ValueError('Długość szkicu przekracza zakres podglądu (4 km).')
        try:
            radii = self.layout.effective(self.radius)
            axis = scene.v2.Fillets(self.layout,radii)
        except ValueError as exc:
            match = re.search(r'after point (\d+) by ([\d.]+) m',str(exc))
            if match:
                i = int(match[1])
                raise ValueError(f'Łuki {i+1} i {(i+1)%len(self.points)+1} nachodzą na siebie o {float(match[2]):.2f} m. Rozsuń punkty lub zmniejsz promień.') from exc
            raise ValueError('Sąsiednie punkty pokrywają się.') from exc
        for i,p in enumerate(self.points):
            a,b = self.points[i-1],self.points[(i+1)%len(self.points)]
            cross = (p[0]-a[0])*(b[1]-p[1])-(p[1]-a[1])*(b[0]-p[0])
            if abs(cross)<1e-9:
                continue
            minimum = self.layout.width/2+.15
            if radii[i]<=minimum:
                raise ValueError(f'Punkt {i+1} · promień musi być większy niż {minimum:.2f} m. Zwiększ go lub zwęź jezdnię.')
        return axis
