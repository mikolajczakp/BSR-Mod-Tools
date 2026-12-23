"""Validate D1 against D, render the original and D1 without starting BSR."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
import compare_5s2d as cmp
import terrain_d1 as d1

E = cmp.E


def compare(original, detail, candidate, output):
    folders = [original,detail,candidate]
    reports = [json.loads((f/'world.json').read_bytes()) for f in folders]
    for folder, report in zip(folders,reports):
        E.world_assets.verify(folder,report)
    old,new = reports[1:]
    assert old['environment']==new['environment']
    a,b = old['assets']['files'],new['assets']['files']
    stems = [new['visuals']['bindings'][k][1] for k in (cmp.lab.FIELD,'road','verge')]
    allowed = {f'{level}/real80/{stem}.fsp' for level in ('Maps_high','Maps_low')
               for stem in stems+[cmp.lab.MASK]}
    allowed.update(f'real80_{lod}.fso' for lod in E.T.LODS)
    assert a.keys()==b.keys() and {k for k in a if a[k]!=b[k]} <= allowed
    for k,v in old['visuals'].items():
        if k!='experimental_terrain':
            assert new['visuals'][k]==v,k
    for lod in E.T.LODS:
        ga,gb = [cmp.G.GeomFso.load(f/f'real80_{lod}.fso') for f in folders[1:]]
        assert ga.footer==gb.footer and ga.mats==gb.mats and len(ga.meshes)==len(gb.meshes)
        for ma,mb,mat in zip(ga.meshes,gb.meshes,ga.mats):
            if ma==mb:
                continue
            assert cmp.G.mat_names(mat)==['curb_m']
            x,y = map(cmp.G.decode_mesh,(ma,mb))
            for mesh in (x,y):
                uv = np.asarray(mesh.pop('uv1'))
                assert uv.min()>=0 and uv.max()<=1
            assert x==y
    center = np.asarray(next(cmp.parts(gb,E.S.ROAD))['pos'])[:6,:2].mean(0)
    for level in ('Maps_high','Maps_low'):
        images = [cmp.render(f,r,level,720,center,24.)[-1]
                  for f,r in zip(folders[::2],reports[::2])]
        assert np.array_equal(images[0][:,:,3],images[1][:,:,3])
        assert images[1][:,:,:3].std()>5
        cmp.save(output.with_name(output.name+'_'+level+'.png'),images)
        print(level,'OK')


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('candidate',type=Path,nargs='?',help='winter D1, omit for temporary summer run')
    args = parser.parse_args()
    root = E.scene.ROOT/'BSR_Diagnostics'
    if args.candidate:
        base = root/'5S2D'/'Oval_01'
        compare(base/'baseline',base/'detail',args.candidate,root/'5S2D1'/'winter')
    else:
        with TemporaryDirectory() as tmp:
            base = Path(tmp)
            name = 'Oval_01'
            source = next(p for n,p,r in E.route.catalogue() if n==name)
            saved = E.environment.Settings(E.route.paths(source,name)[1]).value
            env = E.environment.apply_structured(saved,season='Lato',daytime='Dzień',
                                                 weather_name='Słonecznie (Sunny)')
            for variant in ('baseline','detail'):
                cmp.lab.build(name,base/variant,variant,env)
            stats = d1.build(base/'summer',True)
            compare(base/'baseline',base/'detail',base/'summer',root/'5S2D1'/'summer')
            (root/'5S2D1'/'summer.stats.json').write_text(json.dumps(stats,indent=2),'utf8')
