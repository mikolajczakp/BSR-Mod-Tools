"""Validate a completed game package against the saved editor project, without launching BSR."""
from pathlib import Path
import argparse
import json
import struct
import numpy as np
import scene
import export_world as E
from export_world import T,G


def check(folder,env=None,*,source=None):
    report = json.loads((folder/'world.json').read_text('utf8'))
    E.world_assets.verify(folder,report)
    name = report['name']
    path,radius = source or next((p,r) for n,p,r in E.route.catalogue() if n==name)
    files = E.route.paths(path,name)
    world = E.sculpt.Terrain(scene.load(path,2,radius),files[2]).world
    items = E.P.Document(files[0]).items
    if env is None:
        env = E.environment.Settings(files[1]).value
    if 'library' in report:
        E.assets.compare(report['library'],E.assets.describe(world,items,env))
    if 'environment' in report and report['environment']!=E.asdict(env):
        raise ValueError('Niezgodne ustawienia otoczenia')
    raw,stats = E.export_collision.build(world,items,env.physics)
    grip = folder/E.surface_grip.FILE
    assert report.get('grip',{})==E.surface_grip.values(env)
    assert (grip.read_bytes() if grip.exists() else None)==E.surface_grip.encode(world,env)
    if 'spray_pixels' in report['visuals']:
        fx=folder/'world_fx.bin'
        assert (fx.read_bytes() if fx.exists() else None)==(None if env.physics else E.surface_grip.fx_map(world))
        assert (folder/'world_native_wet.txt').read_bytes()==b'BSR_NATIVE_2\n'
        for level in ('Maps_high','Maps_low'):
            base=folder/level/'real80'
            n=T.shadow_frame(world.axis,world.axis.corridor.layout)[0]
            for weather in ('sun','rain'):
                w,h,palette,mask=E.FSP.read_indexed((base/f'spraymap{weather}.fsp').read_bytes())
                assert w==h==n and palette==E.FSP.SHADOW_PALETTE
                assert np.count_nonzero(np.frombuffer(mask,'u1'))==(0 if weather=='sun' else report['visuals']['spray_pixels'])
    dust = folder/E.surface_grip.DUST
    intensity = folder/E.surface_grip.DUST_PCT
    ai_intensity = folder/E.surface_grip.AI_DUST_PCT
    assert not ai_intensity.exists()
    wheels = folder/E.surface_grip.WHEELS
    assert (wheels.read_bytes() if wheels.exists() else None)==E.surface_grip.wheel_effects(env)
    assert not intensity.exists()
    assert (dust.read_bytes() if dust.exists() else None)==E.surface_grip.dust_map(world,env)
    assert report['collision']['sha256']==stats['sha256']
    if 'quality' in report:
        half,lim = T.ai_widths(world.axis)
        centers = np.array(T.ai_anchors(world.axis,0))
        for suffix in ('','_rev'):
            meta = T.M.MetaFso.load(folder/f'real80_meta{suffix}.fso')
            for kind in ('ai_line','ai_left','ai_right'):
                nodes = meta.find(kind)
                assert nodes
                for idx in nodes:
                    pts = np.array(meta.verts(idx))[::3,:3]
                    assert len(pts)==len(centers)+1 and np.allclose(pts[0],pts[-1])
                    ordered = np.roll(centers[::-1],1,axis=0) if suffix else centers
                    dist = np.linalg.norm(pts[:-1]-ordered,axis=1)
                    if kind=='ai_line':
                        assert dist.max()<=lim+.001, (suffix,kind,dist.max())
                    else:
                        assert np.allclose(dist,half,atol=.001), (suffix,kind,dist.max())
    triggers = sorted((p.variant,p.x,p.y) for p in world.pack.obstacles if p.kind=='light' and p.variant<2)
    if len(triggers)==2:
        for suffix in ('','_rev'):
            meta = T.M.MetaFso.load(folder/f'real80_meta{suffix}.fso')
            idx = next(i for i,n in enumerate(meta.names()) if T.M.classify(n)==('gate',1,False))
            endpoints = np.asarray(meta.verts(idx))[[0,3],:2]
            expected = np.asarray(triggers)[:,1:]
            assert np.allclose(endpoints,expected[::-1] if suffix else expected,rtol=0,atol=.0001)
    bindings = report['visuals']['bindings']
    filtered = any('filtered terrain shadows' in entry for entry in report['log'])
    if filtered:
        n,scale,ox,oy = T.shadow_frame(world.axis,world.axis.corridor.layout)
        params = struct.unpack_from('<8f',E.FSP.xor_transform((folder/'real80.bin').read_bytes(),0),32)
        assert np.allclose(params,(ox,oy,scale,scale)*2)
        masks = []
        for level in ('Maps_high','Maps_low'):
            for weather in ('sun','sunset','rain'):
                data = (folder/level/'real80'/f'Shadowmap{weather}.fsp').read_bytes()
                assert struct.unpack_from('<3I',data)==(n,n,1)
                _,_,palette,mask = E.FSP.read_indexed(data)
                if palette!=E.FSP.SHADOW_PALETTE:
                    raise ValueError('Invalid car shadow palette')
                if weather=='rain':
                    assert not any(mask)
                    continue
                percent = report['visuals'].get('car_shadow',100)
                assert 0<=percent<=200 and len(mask)==n*n and max(mask)<=(105*percent+50)//100
                masks.append(mask)
        assert len(set(masks))==1
    assert len({stem for slot,stem in bindings.values()})==len(bindings)
    for lod in T.LODS:
        assert (folder/f'real80_{lod}.fst').read_bytes()==raw
        g = G.GeomFso.load(folder/f'real80_{lod}.fso')
        assert not G.check(g)
        if 'spray_pixels' in report['visuals']:
            assert g.children('g_reflection')==1+report['visuals']['native_reflections']
            for key in ('road','verge'):
                slot=bindings[key][0]
                chunks=[G.decode_mesh(m) for m,r in zip(g.meshes,g.mats) if G.mat_names(r)==[slot]]
                assert chunks and all(len(d['uv2'])==len(d['pos']) for d in chunks)
        E.check_surface(world,g)
        names = {n for rec in g.mats for n in G.mat_names(rec)}
        assert all(slot in names for slot,stem in bindings.values())
        if filtered:
            for key,repeats in [('mountains',2),('forest',6)]:
                if key not in bindings:
                    continue
                i = next(i for i,r in enumerate(g.mats) if G.mat_names(r)==[bindings[key][0]])
                uv = np.array(G.decode_mesh(g.meshes[i])['uv1']).reshape(-1,6,2)
                assert uv.min()>=0 and uv.max()<=1
                assert np.count_nonzero(uv[:,0,0]==0)==repeats
                assert np.count_nonzero(uv[:,1,0]==1)==repeats
        if 'concrete' in bindings:
            idx = next(i for i,r in enumerate(g.mats) if G.mat_names(r)==[bindings['concrete'][0]])
            pos = np.asarray(G.decode_mesh(g.meshes[idx])['pos'])
            parts = {'concrete':[]}
            E.track_details.deck(world,parts,{})
            expected = np.concatenate(parts['concrete'])[:,:3].astype('f4')
            assert pos.shape==expected.shape and np.allclose(pos,expected,rtol=0,atol=1e-5)
            dz = report['visuals']['deck_thickness']
            assert world.gap is None or world.gap-dz>=.55
    for level in ('Maps_high','Maps_low'):
        for key,(slot,stem) in bindings.items():
            rel = Path(level)/'real80'/(stem+'.fsp')
            assert (scene.ROOT/'Data'/rel).is_file()
            f = folder/rel
            with f.open('rb') as stream:
                w,h,fmt,flags,n = struct.unpack('<5I',stream.read(20))
            assert f.stat().st_size==20+n
            if key in ('mountains','forest','needles'):
                rgba = E.FSP.decode_fsp_to_rgba(f)[3]
                alpha = np.frombuffer(rgba,'u1')[3::4]
                assert alpha.min()==0 and alpha.max()==255
    print(name,stats['obstacles'],stats['queries'],len(bindings),'materials')


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder',type=Path)
    check(parser.parse_args().folder)
