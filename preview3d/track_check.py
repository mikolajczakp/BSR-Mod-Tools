"""Run in a private process. Only temporary metadata and FST in memory."""
import json
from pathlib import Path
import sys
import tempfile
import numpy as np
import scene
import bsrmap as M
import export_world as E
from bsrmap import require

T = E.T


def snapshot(src):
    return M.checksums({k:f.read_bytes() for k,f in M.layers(src).items() if f.exists()})


def inspect(raw,count):
    meta = T.M.MetaFso.parse(raw)
    require(meta.serialize()==raw,'Niezgodny odczyt metadanych')
    names = meta.names()
    def segments(kind,n):
        ids = [i for i in meta.find(kind) if not T.M.classify(names[i])[2]]
        require([T.M.classify(names[i])[1] for i in ids]==list(range(1,n+1)),
                f'{kind} · oczekiwano {n} kolejnych numerów')
        arr = np.array([meta.verts(i) for i in ids])
        require(arr.shape==(n,6,3) and np.isfinite(arr).all(),f'{kind} · uszkodzone punkty')
        ends = arr[:,[0,3]]
        require((np.linalg.norm(ends[:,0]-ends[:,1],axis=1)>.05).all(),f'{kind} · zerowa długość')
        mid = ends.mean(axis=1)
        require(min(np.linalg.norm(mid[i]-mid[j]) for i in range(n) for j in range(i))>.05,
                f'{kind} · zdublowane położenie')
        return ends
    return segments('grid',32),segments('gate',count)


def directions(world,folder):
    axis = world.axis
    layout = axis.corridor.layout
    T.set_gates(layout.gates)
    T.GATE_SHIFT = T.compute_gate_shifts(layout,axis)
    require(np.allclose(world.gates,[T.gate_s(axis.length,i) for i in range(1,T.GATES)]),
            'Niespójność bramek i osi')
    meta = T.build_meta(layout,axis,E.BASE/'real80_meta.fso')
    E.track_details.start_gate(meta,world)
    normal,reverse = folder/'real80_meta.fso',folder/'real80_meta_rev.fso'
    normal.write_bytes(meta.serialize())
    E.bsr_reverse.reverse_track_meta(normal,reverse,update_bin=False)
    grid,gates = inspect(normal.read_bytes(),T.GATES)
    rev,back = inspect(reverse.read_bytes(),T.GATES)
    require(np.allclose(back,gates[[0,*range(T.GATES-1,0,-1)],::-1],atol=.001),
            'Reverse · błędna kolejność lub orientacja bramek')
    # Match the actual deck at crossings, not just the nearest XY segment.
    tri = world.data[world.data[:,0,3]<.5,:,:3].astype(float)
    a,b,c = tri[:,0],tri[:,1],tri[:,2]
    u,v = b-a,c-a
    det = u[:,0]*v[:,1]-u[:,1]*v[:,0]
    for label,slots in [('Normal',grid),('Reverse',rev)]:
        for i,p in enumerate(slots.mean(axis=1),1):
            x,y,z = (p-a).T
            with np.errstate(divide='ignore',invalid='ignore'):
                s = (x*v[:,1]-y*v[:,0])/det
                t = (y*u[:,0]-x*u[:,1])/det
                valid = (s>=-1e-5)&(t>=-1e-5)&(s+t<=1.00001)&(abs(z-s*u[:,2]-t*v[:,2])<.25)
            require(valid.any(),f'{label} · start {i} poza jezdnią lub na innym poziomie')
    return T.GATES


def check(src,progress=lambda msg:None):
    before = snapshot(src)
    progress('Geometria V2 i zasoby projektu')
    base,radius,deps = M.validate(src)
    objects,env,terrain = M.route.paths(src,src.parent.name)
    world = E.sculpt.Terrain(base,terrain).world
    require(not world.axis.corridor.conflicts,'Konflikt krawędzi · popraw plan trasy')
    progress('Normal i Reverse · bramki i starty')
    with tempfile.TemporaryDirectory() as tmp:
        gates = directions(world,Path(tmp))
    progress('Kolizje · budowa i odczyt drzewa FST')
    items = E.P.Document(objects).items
    # tools/racing/launch.settings enables the grip map for every custom race.
    _,stats = E.export_collision.build(world,items,True)
    q = E.world_quality.quality(world,stats)
    require(before==snapshot(src),'Projekt zmienił się podczas kontroli')
    return dict(snapshot=before,gates=gates,triangles=stats['triangles'],queries=stats['queries'],
                warnings=sorted(set(q['warnings'])),radius=radius)


if __name__=='__main__':
    try:
        result = check(Path(sys.argv[1]),lambda s:print('STEP '+s,flush=True))
        print('RESULT '+json.dumps(result))
    except Exception as exc:
        print('ERROR '+(str(exc) or type(exc).__name__))
        sys.exit(1)
