"""Shared library checks. No desktop, no installed package changes."""
from pathlib import Path
import tempfile
from unittest.mock import patch
import moderngl
import numpy as np
import asset_library as A
import bsrmap as M
import route
import scene
import sculpt
from renderer import Renderer, Camera


def test_catalogue():
    entries = A.catalogue()['entries']
    for slug in A.P.MODELS:
        item = A.P.Item(slug,0,0,0)
        data = A.mesh(item)
        assert not data.flags.writeable and np.array_equal(data,item.mesh())
        assert data is A.mesh(item)
        assert set(entries[A.model_id(slug)]['materials'])<=entries.keys()
    for ad in A.L.arches.ADS:
        key = list(A.slots('arch_red',ad))[-1][0]
        assert A.material(key)[:3]==A.L.arches.texture(ad)[:3]
    cache = A.TextureCache(48)
    first = cache.encode(1,1,bytes(4))
    assert cache.encode(1,1,bytes(4))==first and cache.hits==1
    assert cache.encode(1,1,b'abcd')!=first and cache.size<=48
    assert cache.encode(1,1,bytes(4))==first and cache.misses==3
    print('Catalogue',len(entries),len(A.P.MODELS),'models')
    return entries


def test_imports(root,entries):
    old = route.ROOT.parent/'BSRMAP_5S2B'
    files = sorted(old.glob('*.bsrmap'))
    assert len(files)==5
    with patch.object(route,'ROOT',root/'import'):
        for archive in files:
            legacy = M.read_map(archive)
            path,radius,world = M.import_map(legacy,archive.stem)
            dest = root/archive.name
            M.export_map(path,dest,M.info(path))
            manifest,data = M.read_map(dest)
            required = manifest['requires']['library']
            assert all(entries[k]['sha256']==v for k,v in required['sha256'].items())
            M.import_map((manifest,data),archive.stem+'_new')
            print(archive.stem,len(required['sha256']),dest.stat().st_size)
        for part in ('/material/','/model/','pack'):
            field = required['packs'] if part=='pack' else required['sha256']
            key = A.PACK if part=='pack' else next(k for k in field if part in k)
            saved = field[key]
            field[key]='changed'
            try:
                M.import_map((manifest,data),'Conflict')
            except ValueError as exc:
                assert key in str(exc),exc
                assert not (route.ROOT/'Conflict').exists()
            else:
                raise AssertionError('Missing mismatch detection')
            field[key]=saved


def test_renderer():
    _,p,r = next(t for t in route.catalogue() if t[0]=='Oval_01')
    world = sculpt.Terrain(scene.load(p,2,r),route.paths(p,'Oval_01')[2]).world
    ctx = moderngl.create_standalone_context(require=330)
    renderer = Renderer(ctx)
    target = ctx.simple_framebuffer((640,360))
    try:
        renderer.upload(world)
        items = tuple(A.P.Item(slug,(i%8)*6-21,(i//8)*6-18,0) for i,slug in enumerate(A.P.MODELS))
        renderer.set_objects(items)
        camera = Camera()
        camera.reset(world,16/9)
        for season in ('Zima','Lato'):
            env = A.env.apply_structured(A.env.Environment(),season=season)
            renderer.draw(target,(640,360),camera,issues=False,textured=True,
                          layers=A.S.LAYERS,environment=env)
            assert np.ptp(np.frombuffer(target.read(),dtype='u1'))>25
            assert ctx.error=='GL_NO_ERROR'
    finally:
        renderer.release()
        target.release()
        ctx.release()


if __name__=='__main__':
    entries = test_catalogue()
    with tempfile.TemporaryDirectory() as tmp:
        test_imports(Path(tmp),entries)
    test_renderer()
    print('5S.2C OK')
