"""Build the isolated 5E sample and portable model set. Does not install or activate."""
import json
from pathlib import Path
import struct
from zipfile import ZipFile, ZIP_DEFLATED

import numpy as np
import scene
import bsr_fso_geom as G
import bsr_fsp as FSP
import bsr_fst as F
import bsr_track_gen as T
import bsr_editor_diagnostics as D
import paddock as P

OUT = scene.ROOT/'BSR_Diagnostics'/'objects5e'


def write_obj(dst,m):
    lines = ['# BSR World 5E, metres, Z up','mtllib paddock.mtl','o '+m.slug,'usemtl '+P.MATERIAL]
    for key,values in [('v',m.pos),('vt',m.uv),('vn',m.normals)]:
        lines.extend(key+' '+' '.join(f'{v:.8f}' for v in row) for row in values)
    for t in m.tris:
        lines.append('f '+' '.join(f'{i}/{i}/{i}' for i in (j+1 for j in t)))
    (dst/(m.slug+'.obj')).write_text('\n'.join(lines)+'\n',encoding='ascii')


def textures_and_models(dst,track):
    dst.mkdir(parents=True,exist_ok=True)
    w,h,rgba,_ = P.atlas()
    bgra = np.frombuffer(rgba,'u1').reshape(h,w,4)[:,:,[2,1,0,3]]
    # OBJ/TGA is bottom-up. FSP encoder expects raw UV row zero first.
    header = struct.pack('<BBB9xHHBB',0,0,2,w,h,32,8)
    tga = dst/(P.STEM+'.tga')
    tga.write_bytes(header+bgra.tobytes())
    (dst/'paddock.mtl').write_text(f'newmtl {P.MATERIAL}\nKd 1 1 1\nmap_Kd {tga.name}\n',encoding='ascii')
    for m in P.models():
        write_obj(dst,m)
    paths = [tga,dst/'paddock.mtl']+[dst/(m.slug+'.obj') for m in P.models()]
    with ZipFile(dst.parent/'BSR_Paddock_5E.zip','w',compression=ZIP_DEFLATED) as z:
        for path in paths:
            z.write(path,path.name)
    raw = bgra.tobytes()
    fsp = struct.pack('<5I',w,h,11,1,len(enc := FSP.xor_transform(FSP._rle_encode(raw,4),0)))+enc
    for level in ('Maps_low','Maps_high'):
        path = track/level/'real80'/(P.STEM+'.fsp')
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(fsp)
        if FSP.decode_fsp_to_rgba(path)!=(w,h,11,rgba):
            raise ValueError('FSP round trip failed')


def add_models(g,lod):
    # Reuse an unreferenced single-map material definition in this generated
    # scenery only. Both substitutions preserve byte lengths and alignment.
    slot = 'reclame_m02'
    if any(slot in G.mat_names(r) for r in g.mats):
        raise ValueError('Material slot already used')
    start = g.footer.index(G.padded(slot))
    offset = start+len(G.padded(slot))
    path = g.footer[offset:].split(b'\0',1)[0]
    old = b'BB_reclame_atrianova.tga'
    replacement = (P.STEM+'.tga').encode('ascii')
    if not path.endswith(old) or len(old)!=len(replacement) or len(P.MATERIAL)!=len(slot):
        raise ValueError('Unexpected donor layout')
    footer = bytearray(g.footer)
    footer[start:offset] = G.padded(P.MATERIAL)
    end = offset+len(path)
    footer[end-len(old):end] = replacement
    g.footer = bytes(footer)
    donor = G.GeomFso.load(scene.ROOT/'!Backup_oem'/'Data'/'Tracks'/f'real80_{lod}.fso')
    node,template,record = T.make_prefabs(donor)['ad'][0].parts[0]
    for m in P.models():
        mesh = G.build_mesh(template,m.placed().tolist(),m.normals,m.uv,None,m.tris)
        g.add('bsr5e_'+m.slug,mesh,G.mat_record([P.MATERIAL],record),node)
    raw = g.serialize()
    read = G.GeomFso.parse(raw)
    if G.check(read) or read.serialize()!=raw or replacement not in read.footer:
        raise ValueError('FSO structure')
    for m in P.models():
        index = read.mesh_of(read.find('bsr5e_'+m.slug))
        data = G.decode_mesh(read.meshes[index])
        if (G.mat_names(read.mats[index])!=[P.MATERIAL] or data['tris']!=m.tris
            or not np.allclose(data['pos'],m.placed()) or not np.allclose(data['uv1'],m.uv)
            or not np.allclose(data['nrm'],m.normals)):
            raise ValueError(m.slug)
    return raw


def collisions(src):
    verts,tris = src.verts.copy(),src.tris.copy()
    for m in P.models():
        x,y,z = m.origin
        w,d,h = m.bounds
        for face in T.box_polys(x,y,z-.1,z+h,w/2,d/2):
            i = len(verts)
            verts.extend(face)
            tris.append(F.make_tri(verts,(i,i+1,i+2),T.FENCE_INDEX))
    raw = F.new_fst(verts,tris).serialize()
    read = F.Fst.parse(raw)
    if F.verify_tree(read) or read.serialize()!=raw:
        raise ValueError('FST tree')
    for j in range(len(src.tris),len(tris)):
        pts = read.tri_points(read.tris[j])
        x,y = np.mean(pts,axis=0)[:2]
        if j not in F.query(read,x,y) or read.tris[j].aux!=T.FENCE_INDEX:
            raise ValueError('Missing collider')
    return raw,len(tris)-len(src.tris)


def main():
    track = OUT/'bsr5e_padok'
    report = D.Generation(OUT,'bsr5e_padok',track,'5E')
    with report:
        T.generate(scene.ROOT,P.layout(),track,report=report)
        report.step('5E · atlas i modele')
        textures_and_models(OUT/'models',track)
        result = dict(installed=False,models={m.slug:len(m.tris) for m in P.models()},lods={})
        for lod in T.LODS:
            report.step('5E · '+lod)
            path = track/f'real80_{lod}.fso'
            g = G.GeomFso.load(path)
            raw = add_models(g,lod)
            path.write_bytes(raw)
            col,n = collisions(F.Fst.load(path.with_suffix('.fst')))
            path.with_suffix('.fst').write_bytes(col)
            result['lods'][lod] = dict(nodes=len(g.nodes),fso_bytes=len(raw),fst_bytes=len(col),
                                       collision_triangles_added=n)
        report.data['paddock'] = result
        D.atomic(OUT/'verified.json',json.dumps(result,indent=2))
        print(result)


if __name__=='__main__':
    main()
