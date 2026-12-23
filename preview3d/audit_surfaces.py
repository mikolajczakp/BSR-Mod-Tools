"""Compare ground-facing FSO triangles to FST at their centres. Read-only."""
from collections import defaultdict, Counter
import numpy as np
import scene
import bsr_fst as F
import bsr_fso_geom as G


def matches(base):
    fst = F.Fst.parse(base.with_suffix('.fst').read_bytes())
    g = G.GeomFso.load(base.with_suffix('.fso'))
    a,b,c = np.array(fst.verts)[[t.idx for t in fst.tris]].transpose(1,0,2)
    u,v = b-a,c-a
    cross = np.cross(u,v)
    det = cross[:,2]
    for blob,mat in zip(g.meshes,g.mats):
        mesh = G.decode_mesh(blob)
        names = G.mat_names(mat)
        if not mesh['tris']:
            continue
        p = np.array(mesh['pos'])[mesh['tris']]
        n = np.cross(p[:,1]-p[:,0],p[:,2]-p[:,0])
        for k in np.flatnonzero(abs(n[:,2])>.85*np.linalg.norm(n,axis=1)):
            x,y,z = p[k].mean(0)
            hits = set()
            for j in F.query(fst,x,y):
                if abs(det[j])<1e-8:
                    continue
                dx,dy = x-a[j,0],y-a[j,1]
                s = (dx*v[j,1]-dy*v[j,0])/det[j]
                t = (dy*u[j,0]-dx*u[j,1])/det[j]
                if min(s,t,1-s-t)>=-1e-6 and abs(z-a[j,2]-s*u[j,2]-t*v[j,2])<.04:
                    hits.add(fst.tris[j].aux)
            if len(hits)==1:
                yield hits.pop(),names[mesh['sub'][k]]


if __name__=='__main__':
    total = defaultdict(Counter)
    for path in sorted((scene.ROOT/'!Backup_oem/Data/Tracks').glob('*_high.fst')):
        for aux,name in matches(path):
            total[aux][name]+=1
    for aux,row in sorted(total.items()):
        print(aux,' '.join(f'{key}={count}' for key,count in row.most_common(5)))
