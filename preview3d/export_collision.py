"""5O.1 · collision-only export of a V2 scene. No activation or game writes."""
import hashlib
import json
import re
from uuid import uuid4
import numpy as np
import scene
import bsr_fst as F
import bsr_track_gen as T


def build(world,items=None,physics=False):
    if not world.cross_section or world.pack.missing or any(
            label.startswith('Niepełna geometria') for label,_ in world.warnings):
        raise ValueError('Eksport wymaga kompletnej geometrii V2.')
    kinds = world.data[:,0,3]
    points = [world.data[:,:,:3]]
    # Keep road contact identical in the controlled profiles. Use original track
    # FST indices observed on overgang_m and gras_m outside the driving lanes.
    materials = [np.where(kinds<.5,T.ROAD_INDEX,np.where(kinds==1,15,14)) if physics
                 else np.where(kinds<.3,T.ROAD_INDEX,T.GRASS_INDEX)]
    for (layer,material),data in world.pack.groups.items():
        if layer!='fence' or material=='post':
            continue
        quads = data[:,:3].copy().reshape(-1,6,3)
        quads[:,[2,4,5],2] += T.FENCE_COLLISION_Z0-T.GROUND_Z
        points.append(quads.reshape(-1,3,3))
        materials.append(np.full(2*len(quads),T.FENCE_INDEX))
    fences = sum(map(len,points[1:]))
    counts = {}
    if items is not None:
        from track_details import solids
        for key,aux,polys in solids(world,items):
            points.append(np.asarray(polys,dtype='f4'))
            materials.append(np.full(len(polys),aux))
            counts[key] = counts.get(key,0)+1
    xyz = np.concatenate(points)
    if not np.isfinite(xyz).all():
        raise ValueError('Błędne współrzędne siatki')
    cross = np.cross(xyz[:,1]-xyz[:,0],xyz[:,2]-xyz[:,0])
    if (cross[:len(kinds),2]<=0).any() or (np.linalg.norm(cross,axis=1)<1e-9).any():
        raise ValueError('Odwrócony lub zdegenerowany trójkąt')
    vertices,idx = np.unique(xyz.reshape(-1,3),axis=0,return_inverse=True)
    verts = list(map(tuple,vertices.tolist()))
    faces = list(map(tuple,idx.reshape(-1,3).tolist()))
    aux = np.concatenate(materials).tolist()
    tris = [F.make_tri(verts,t,m) for t,m in zip(faces,aux,strict=True)]
    raw = F.new_fst(verts,tris).serialize()
    fst = F.Fst.parse(raw)
    if (fst.serialize()!=raw or fst.verts!=verts or [t.idx for t in fst.tris]!=faces
            or [t.aux for t in fst.tris]!=aux):
        raise ValueError('Niezgodność danych po ponownym odczycie FST')
    for i,(x,y) in enumerate(xyz[:,:,:2].mean(axis=1,dtype=float)):
        if i not in F.query(fst,x,y):
            raise ValueError(f'Brak trójkąta {i} w drzewie FST')
    if F.verify_tree(fst,samples=1000):
        raise ValueError('Błąd próbkowania drzewa FST')
    return raw,dict(vertices=len(verts),triangles=len(tris),queries=len(tris)+1000,
                    fence_triangles=fences,obstacles=counts,obstacle_triangles=len(tris)-len(kinds)-fences,
                    physics=physics,sand_as_road=int((kinds==.125).sum()),grass_road=int((kinds==.375).sum()),
                    gravel_as_road=int((kinds==.25).sum()),
                    sha256=hashlib.sha256(raw).hexdigest(),
                    scope='V2 · podłoże i płoty. Dodatkowe bryły opisuje pole obstacles.')


def export(world,name,physics=False):
    raw,report = build(world,physics=physics)
    directory = scene.ROOT/'BSR_Diagnostics'/'preview3d'/'5o1'
    directory.mkdir(exist_ok=True,parents=True)
    stem = 'collision_'+re.sub(r'[^\w-]','_',name)[:48]+'_'+report['sha256'][:12]
    target = directory/(stem+'.fst')
    tmp = directory/(uuid4().hex+'.tmp')
    try:
        tmp.write_bytes(raw)
        if tmp.read_bytes()!=raw:
            raise OSError('Błąd zapisu FST')
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)
    scene.diag.atomic(target.with_suffix('.json'),json.dumps(dict(report,project=name),indent=2,ensure_ascii=False))
    return target,report
