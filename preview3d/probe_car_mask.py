"""One known region of car shading, independent of the playable ZERO track."""
from hashlib import sha256
import shutil
import struct
from uuid import uuid4

import numpy as np
import scene
import route
import test_car_mask_5o7 as source

T,F = scene.v1,source.F


def make_mask():
    axis = next(scene.load(p,2,r).axis for n,p,r in route.catalogue() if n==source.TRACK.name)
    meta = T.M.MetaFso.load(source.TRACK/'real80_meta.fso')
    idx = next(i for i,n in enumerate(meta.names()) if T.M.classify(n)==('gate',1,False))
    a,b = np.array(meta.verts(idx))[[0,3],:2]
    side = (a-b)/np.linalg.norm(a-b)
    forward = np.array([side[1],-side[0]])
    raw = F.xor_transform((source.TRACK/'real80.bin').read_bytes(),0)
    ox,oy,sx,sy = struct.unpack_from('<4f',raw,32)
    y,x = np.ogrid[:512,:512]
    x,y = (x-ox)/sx-(a[0]+b[0])/2,(y-oy)/sy-(a[1]+b[1])/2
    distance = x*forward[0]+y*forward[1]
    inside = (distance>=0)&(distance<12)&(abs(x*side[0]+y*side[1])<6)
    pixels = np.where(inside,105,0).astype('u1')
    data = F.encode_shadow(512,512,pixels.tobytes())
    decoded = np.frombuffer(source.mask(data),'u1').reshape(512,512)
    if not np.array_equal(decoded,pixels):
        raise ValueError('FSP roundtrip')
    for d in (-axis.corridor.layout.width/2,0,axis.corridor.layout.width/2):
        s = np.arange(0,axis.length,.05)
        pts = np.array([axis.offset(t,d) for t in s])
        u,v = np.rint(pts*[sx,sy]+[ox,oy]).astype(int).T
        edges = s[1:][np.diff((decoded[v,u]>0).astype(int))!=0]
        print('offset',d,'edges',edges)
        if len(edges)!=2 or edges[0]>.5 or not 11<edges[1]<14:
            raise ValueError('Unexpected shading interval')
    return data


def install():
    target = source.TRACK.with_name('Oval_01_TEST')
    if target.exists():
        raise FileExistsError(target)
    source.run('check')
    before = source.hashes()
    if any(any(source.mask((source.TRACK/k).read_bytes())) for k in source.FILES):
        raise ValueError('Expected ZERO')
    data = make_mask()
    stage = source.BACKUP.parent/uuid4().hex
    shutil.copytree(source.TRACK,stage)
    for k in source.FILES:
        (stage/k).write_bytes(data)
    expected = before | {k:sha256(data).hexdigest() for k in source.FILES}
    actual = {f.relative_to(stage).as_posix():sha256(f.read_bytes()).hexdigest()
              for f in stage.rglob('*') if f.is_file()}
    if actual!=expected or source.hashes()!=before:
        raise ValueError('Unexpected change')
    stage.rename(target)
    print(target)


if __name__=='__main__':
    install()
