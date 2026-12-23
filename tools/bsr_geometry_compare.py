"""Run offline V1/V2 comparisons. Requires local layouts and the REAL80 template."""
import argparse
from datetime import datetime
import html
import json
import math
from pathlib import Path
import time
import traceback

import bsr_editor_diagnostics as D
import bsr_fso_geom as G
import bsr_fst as F
import bsr_geometry_v2 as V2
import bsr_track_gen as V1

ROOT = Path(__file__).resolve().parents[2]


def cases(root):
    # All lengths in metres. Only the V2 variant replaces spline bends with arcs.
    for name in ("moj_tor","osemka","Bottom_Gear"):
        path = root/"BSR_AI_WORKSPACE"/"CUSTOM_TRACKS"/name/"out"/"layout.json"
        yield name, V1.Layout.from_json(path), 8.
    yield from examples()


def examples():
    yield "Płaska pętla", V1.Layout("flat",[(0,0),(60,0),(60,36),(0,36)]), 12.
    yield "Nawrót 180°", V1.Layout("turn",[(0,0),(60,0),(60,16),(0,16)]), 8.
    yield "Sekwencja S", V1.Layout("s",[(0,0),(25,0),(45,20),(70,20),(70,60),(0,60)]), 9.
    pts = [(0,0),(90,0),(90,56),(60,56),(60,14),(30,14),(30,56),(0,56)]
    yield "Bliskie odcinki", V1.Layout("near",pts), 7.
    yield "Różne wysokości", V1.Layout("hills",pts, heights=[0,0,1.2,1.2,1.2,1.2,1.2,1.2]), 7.
    eight = [(-36,-36),(-18,-18),(18,18),(36,36),(60,0),(36,-36),(18,-18),(-18,18),(-36,36),(-60,0)]
    yield "Ósemka z mostem", V1.Layout("bridge",eight), 10.


def legacy(layout):
    # V1's section sampling depends on the gate configuration.
    old = V1.GATES, V1.GATE_SHIFT
    try:
        V1.set_gates(layout.gates)
        r = V1.build_ring(layout)
        e,h = V1.Edges(layout,r),V1.Hills(layout,r)
        rows = []
        widths = []
        for i,s in enumerate(e.sv[:-1]):
            right,left = e.w[i]
            if h.on:
                a,b = h.shoulder[i]
                if not h.bridge[i]:
                    widths += [a-right,b-left]
            else:
                # A continuous flat field has no physical shoulder boundary.
                a = b = V1.deck_half(layout)
            rows.append([r.offset(s,d) for d in (-a,-right,left,b)])
        return rows, dict(length=round(r.length,3), road_min=round(min(map(sum,e.w)),4),
                          shoulders=[round(f(widths),4) for f in (min,max)] if widths else None,
                          crossings=len(r.crossings))
    finally:
        V1.GATES,V1.GATE_SHIFT = old


def check_codecs(w, root):
    """Probe the real FSO container and FST in memory. No game files written."""
    if w.errors:
        raise ValueError("Invalid surface")
    g = G.GeomFso.load(root/"!Backup_oem"/"Data"/"Tracks"/"real80_high.fso")
    node,template,mat = V1._template(g,("m_track",))
    # Neutral UVs and normals for the geometry-only probe.
    # Omit sampling rows that were replaced by a level junction.
    used = sorted({i for face in w.faces for i in face})
    remap = {i:j for j,i in enumerate(used)}
    vertices = [w.vertices[i] for i in used]
    faces = [tuple(remap[i] for i in t) for t in w.faces]
    nv = len(vertices)
    blob = G.build_mesh(template,vertices,[(0.,0.,1.)]*nv,[(0.,0.)]*nv,None,faces)
    g.add("v2_probe",blob,mat,node)
    data = g.serialize()
    scene = G.GeomFso.parse(data)
    if G.check(scene) or scene.serialize()!=data:
        raise ValueError("FSO round trip failed")
    mesh = G.decode_mesh(scene.meshes[scene.mesh_of(scene.find("v2_probe"))])
    tris = [F.make_tri(mesh["pos"],t,m) for t,m in zip(faces,w.materials,strict=True)]
    raw = F.new_fst(mesh["pos"],tris).serialize()
    fst = F.Fst.parse(raw)
    if (fst.serialize()!=raw or mesh["pos"]!=fst.verts or mesh["tris"]!=faces or
            [t.idx for t in fst.tris]!=faces or [t.aux for t in fst.tris]!=w.materials):
        raise ValueError("FSO/FST disagreement")
    for j,t in enumerate(faces):
        pts = [fst.verts[i] for i in t]
        if V2.orient(*pts)<=1e-8:
            raise ValueError("Fold after float32 conversion")
        x,y = (sum(p[k] for p in pts)/3 for k in (0,1))
        if j not in F.query(fst,x,y):
            raise ValueError(f"FST missing triangle {j}")
    if F.verify_tree(fst,samples=1000):
        raise ValueError("FST random samples failed")
    return dict(vertices=nv,triangles=len(tris),ground=len(tris)-w.terrain_start,
                samples=len(tris)+1000, max_rounding_m=max(map(math.dist,vertices,fst.verts)))


def metrics(w):
    rows = [w.vertices[4*i:4*i+4] for i in range(len(w.stations))]
    verges = [math.dist(row[a],row[b]) for row in rows for a,b in [(0,1),(2,3)]]
    return dict(length=round(w.axis.length,3), shoulders=[round(f(verges),4) for f in (min,max)],
                road_min=round(min(math.dist(r[1],r[2]) for r in rows),4),
                grade_pct=round(100*w.axis.max_grade(),3), gap=w.min_gap,
                warnings=w.warnings, coverage_error_m2=w.area_error,
                ground_max_deg=round(w.max_slope,2) if w.terrain_start else None, steep_at=w.steep_at,
                errors={k:[round(w.stations[i],2) for i in sorted(ids)] for k,ids in w.errors.items()},
                crossings=len(w.axis.crossings))


def compare(root):
    records,plots = [],[]
    for name,l,radius in cases(root):
        start = time.perf_counter()
        rows,old = legacy(l)
        shoulder = V1.deck_half(l)-l.width/2
        profile = V2.Profile(shoulder,shoulder)
        exact = V2.build(l,profile)
        new = V2.build(l,profile,radius)
        if old['crossings']!=len(new.axis.crossings):
            new.issue("crossing_count_changed")
        rec = dict(name=name,old=old, original_axis=metrics(exact), fillets=metrics(new),
                   radius=radius,width=l.width,shoulder=shoulder,
                   grade_limit_pct=100*l.max_grade,
                   max_knot_shift=round(max(math.dist(p,new.axis.pos(s)) for p,s in zip(l.ctrl,new.axis.knot_s)),3))
        if not new.errors:
            rec['codecs'] = check_codecs(new,root)
        rec['ms'] = round((time.perf_counter()-start)*1000,1)
        records.append(rec)
        plots.append((rows,exact,new))
    return records,plots


def diagram(rows, exact, new, bounds):
    """Render the measured cross sections in a common coordinate system."""
    def path(seq):
        return "M"+"L".join(f"{p[0]:.3f},{-p[1]:.3f}" for p in seq)+"Z"

    def layer(data,w=None):
        items = []
        if w and not w.errors:
            v = w.vertices
            terrain = "".join(path(v[i] for i in t) for t in w.faces[w.terrain_start:])
            items.append(f'<path class="mesh" d="{terrain}"/>')
        for raised in (False,True):
            for band,color in [(0,"#48876f"),(2,"#48876f"),(1,"#e3eaf0")]:
                parts = []
                for i,a in enumerate(data):
                    if w and (i in w.skipped or w.deck[i]!=raised):
                        continue
                    if not w and raised:
                        continue
                    b = data[(i+1)%len(data)]
                    parts.append(path((a[band],b[band],b[band+1],a[band+1])))
                if w and not raised and w.corners and band!=2:
                    for j in range(w.terrain_start-28,w.terrain_start):
                        if (w.materials[j]==V1.ROAD_INDEX)==(band==1):
                            parts.append(path(w.vertices[i] for i in w.faces[j]))
                if parts:
                    shade = "#ffca70" if raised and band==1 else color
                    items.append(f'<path d="{"".join(parts)}" fill="{shade}" stroke="{shade}" stroke-width=".08"/>')
        return "".join(items)

    def data(w):
        return [w.vertices[4*i:4*i+4] for i in range(len(w.stations))]

    xmin,ymin,xmax,ymax = bounds
    view = f"{xmin} {-ymax} {xmax-xmin} {ymax-ymin}"
    marks = "".join(f'<circle cx="{x:.3f}" cy="{-y:.3f}" r="1.25"/>'
                    for i in sorted(set().union(*exact.errors.values()))
                    for x,y in [exact.axis.pos(exact.stations[i])])
    panels = []
    for label,content in [("V1 · geometria dotychczasowa",layer(rows)),
                          ("V2 · pełny profil na starej osi",layer(data(exact),exact)+f'<g fill="#ff7469">{marks}</g>'),
                          ("V2 · łuki styczne",layer(data(new),new))]:
        panels.append(f'<figure><figcaption>{label}</figcaption><svg viewBox="{view}">{content}</svg></figure>')
    return "".join(panels)


def page(records,plots):
    doc = ["""<!doctype html><html lang="pl"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BSR · Geometry V2</title><style>
*{box-sizing:border-box}body{margin:0 auto;padding:3vw;max-width:1800px;background:#0d141c;color:#e3eaf0;
font:16px/1.5 system-ui,sans-serif}h1{font-size:clamp(25px,3vw,44px);margin:0}
header,nav,.panels,.stats{display:flex;gap:12px;flex-wrap:wrap}header{justify-content:space-between;align-items:center}
nav{margin:24px 0;gap:6px}button{font:inherit;border:1px solid #344655;border-radius:7px;background:#182633;
color:inherit;padding:7px 12px;cursor:pointer}button.active{background:#7ee6c4;color:#071b19}
figure,.stats div{margin:0;flex:1;min-width:250px;border:1px solid #2a3948;border-radius:12px;
background:#121f2b;overflow:hidden}figcaption{padding:14px;font-weight:600}
svg{display:block;width:100%;height:34vh;min-height:250px;background:#101b25;touch-action:none;cursor:grab}
.mesh{fill:none;stroke:#375265;stroke-width:.075;display:none}.wire .mesh{display:block}
.stats{margin:14px 0}.stats div{padding:15px;min-width:170px;color:#b9c9d6}
b{color:#7ee6c4}strong{color:#ffca70}em{color:#ff8b82;font-style:normal}
.stats b{display:block;font-size:21px}p,small{color:#b9c9d6}small{display:block}input{accent-color:#7ee6c4}
</style><header><div><b>BIG SCALE RACING · 05 B</b><h1>Porównanie geometrii</h1></div>
<label><input type="checkbox" onchange="document.body.classList.toggle('wire',this.checked)"> Siatka terenu V2</label>
<button onclick="resetView()">Reset widoku</button></header><nav>"""]
    for i,r in enumerate(records):
        doc.append(f'<button onclick="selectCase({i})">{html.escape(r["name"])}</button>')
    doc.append('</nav><p>Jasna jezdnia · <b>zielone pobocze</b> · <strong>pomost V2</strong> · <em>konflikt pełnej szerokości na starej osi</em></p>')
    for i,(r,(rows,exact,w)) in enumerate(zip(records,plots)):
        x,y = zip(*(p[:2] for data in [w.vertices[:4*len(w.stations)],exact.vertices[:4*len(exact.stations)]] for p in data))
        bounds = min(x)-6,min(y)-6,max(x)+6,max(y)+6
        old,new = r['old'],r['fillets']
        width = old['shoulders']
        low = f"{width[0]:.3f} m" if width else "pole płaskie"
        shift = r["max_knot_shift"]
        info = [('Min. pobocze V1',low),('Pobocze V2',f"{r['shoulder']:.2f} m"),
                ('Długość V1 → V2',f"{old['length']:.1f} → {new['length']:.1f} m"),
                ('Promień V2',f"{r['radius']:g} m"),('Maks. przesunięcie węzła',f"{shift:.2f} m")]
        doc.append('<section hidden><div class="panels">'+diagram(rows,exact,w,bounds)+'</div>')
        doc.append('<div class="stats">'+''.join(f'<div>{k}<b>{v}</b></div>' for k,v in info)+'</div>')
        if w.errors:
            doc.append(f'<em>Konflikt V2 · {html.escape(str(list(w.errors)))}</em>')
        else:
            c = r['codecs']
            doc.append(f"<b>FSO / FST zgodne</b> · {c['triangles']} trójkątów · {c['samples']} prób FST · nachylenie osi {new['grade_pct']:.2f}%")
            if w.min_gap is not None:
                doc.append(f" · min. różnica wysokości nawierzchni {w.min_gap:.3f} m")
            if new['grade_pct'] > r['grade_limit_pct']:
                doc.append(f"<p><strong>Nachylenie przekracza limit projektu {r['grade_limit_pct']:g}%.</strong></p>")
            if "steep_ground" in w.warnings:
                doc.append(f"<p><strong>Stroma skarpa · {w.max_slope:.1f}° w pobliżu XY {w.steep_at} m.</strong></p>")
        doc.append('<p>Środkowy widok to próba narzucenia pełnych szerokości na oryginalną oś. Czerwone miejsca wskazują konflikty tej próby. Po prawej zmieniono przebieg osi. Szerokości są mierzone w przekrojach poza skrzyżowaniem.</p>')
        if not width:
            doc.append('<p>Na płaskiej trasie V1 zewnętrzna granica trawy jest umowna.</p>')
        doc.append('</section>')
    doc.append("""<small>Kółko myszy przybliża wszystkie rzuty. Przeciągnij, aby przesunąć. Widok przedstawia geometrię w planie, bez dekoracji i materiałów gry.</small>
<script>
const views=[...document.querySelectorAll('svg')];
views.forEach(s=>s.dataset.base=s.getAttribute('viewBox'));
function resetView(){views.forEach(s=>s.setAttribute('viewBox',s.dataset.base))}
function selectCase(i){
 document.querySelectorAll('section').forEach((el,j)=>el.hidden=j!==i);
 document.querySelectorAll('nav button').forEach((el,j)=>el.classList.toggle('active',i===j));
 resetView()
}
function sync(s,x,y,w,h){s.closest('section').querySelectorAll('svg').forEach(el=>el.setAttribute('viewBox',[x,y,w,h].join(' ')))}
for(const s of views){
 const point=e=>new DOMPoint(e.clientX,e.clientY).matrixTransform(s.getScreenCTM().inverse());
 let start;
 s.onwheel=e=>{
 e.preventDefault();const p=point(e),v=s.viewBox.baseVal,f=e.deltaY>0?1.2:1/1.2;
 if(v.width*f<4||v.width*f>600)return;
 sync(s,p.x+(v.x-p.x)*f,p.y+(v.y-p.y)*f,v.width*f,v.height*f)};
 s.onpointerdown=e=>{s.setPointerCapture(e.pointerId);start=point(e)};
 s.onpointermove=e=>{if(!s.hasPointerCapture(e.pointerId))return;const p=point(e),v=s.viewBox.baseVal;
 sync(s,v.x+start.x-p.x,v.y+start.y-p.y,v.width,v.height)}
}
selectCase(0)
</script></html>""")
    return ''.join(doc)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root",type=Path,default=ROOT)
    root = parser.parse_args().root.resolve()
    target = root/"BSR_Diagnostics"/"geometry_v2"
    uid = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    D.event(root,"geometry_v2_start",run=uid)
    try:
        records,plots = compare(root)
        target.mkdir(parents=True,exist_ok=True)
        D.atomic(target/"comparison.html",page(records,plots))
        D.atomic(target/"latest.json",json.dumps(dict(run=uid,cases=records),indent=2,ensure_ascii=False,allow_nan=False))
        failed = [r['name'] for r in records if r['fillets']['errors']]
        D.event(root,"geometry_v2_end",run=uid,cases=len(records),failed=failed,
                status="error" if failed else "ok",report=str(target/"latest.json"))
        print(target/"comparison.html")
        return int(bool(failed))
    except Exception:
        D.event(root,"geometry_v2_error",run=uid,traceback=traceback.format_exc())
        raise


if __name__=="__main__":
    raise SystemExit(main())
