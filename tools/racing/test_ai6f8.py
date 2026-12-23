"""Offline test. Only use temporary map and Jobs paths."""
from pathlib import Path
import tempfile, json, zipfile, struct, math
import launch as L

def run(root):
    P=L.P
    B=L.T.L.bsrmap
    scene=B.scene
    import bsr_reverse
    donor=P.DATA/'Tracks/real80_meta.fso'
    P.DATA=root
    P.JOBS=root/'Jobs'
    P.JOBS.mkdir()
    folder=root/'Tracks'
    folder.mkdir()
    maps=list(L.T.L.MAPS.rglob('*.bsrmap'))
    meta,parts=B.read_map(next(p for p in maps if p.stem=='Pine_Bend'))
    layout=json.loads(parts['layout.json'])
    layout.update(name='New_Test',ctrl=[[x*1.14,y*1.1] for x,y in layout['ctrl']])
    parts['layout.json']=B.encode(layout)
    meta.update(project='New_Test',sha256=B.checksums(parts))
    new=root/'New_Test.bsrmap'
    with zipfile.ZipFile(new,'w',zipfile.ZIP_DEFLATED) as z:
        for name,data in parts.items():
            z.writestr(name,data)
        z.writestr('manifest.json',B.encode(meta))
    tags=[f'{s}{d}{w}' for s in range(4) for d in range(2) for w in range(8 if s==3 else 7)]
    k='zz0064'
    info={}
    for file in maps+[new]:
        raw=B.read_map(file)[1]['layout.json']
        path=root/'layout.json'
        path.write_bytes(raw)
        d=json.loads(raw)
        layout=scene.road_profile.adapt(scene.v1.Layout.from_json(path),d)
        r=layout.effective(d['editor_radius']) if hasattr(layout,'effective') else d['editor_radius']
        axis=scene.v2.Fillets(layout,r)
        normal=folder/(k+'_meta.fso')
        normal.write_bytes(scene.v1.build_meta(layout,axis,donor).serialize())
        bsr_reverse.reverse_track_meta(normal,folder/(k+'_meta_rev.fso'),update_bin=False)
        speeds={}
        for tag in tags:
            assert L.ensure_brakes(k,tag,info)
            assert not L.ensure_brakes(k,tag,info)
            for i in range(2):
                out=P.JOBS/f'{k}-{tag}-{i}.brake'
                nodes=list(struct.iter_unpack('<ffff',out.read_bytes()[4:]))
                assert all(all(map(math.isfinite,p)) and 2.5<=p[3]<=20 for p in nodes)
                speeds[tag,i]=min(p[3] for p in nodes)
        for i in range(2):
            assert speeds['307',i]<=speeds['104',i]<=speeds['100',i]
        out.write_bytes(b'bad')
        assert L.ensure_brakes(k,tag,info)
        out.unlink()
        assert L.ensure_brakes(k,tag,info)
        print(file.stem,len(nodes),[round(speeds[t,0],2) for t in ('100','104','307')])

if __name__=='__main__':
    L.install()
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))
