"""Headless round trips in a separate editor catalogue."""
from pathlib import Path
from unittest.mock import patch
import sys
import tempfile
import time
import zipfile

import bsrmap as M
import route


def reject(fn):
    try:
        fn()
    except (ValueError,KeyError,zipfile.BadZipFile):
        return
    raise AssertionError('Expected rejection')


def test(root,full):
    saved = list(route.catalogue())
    for name,src,radius in saved:
        package = root/(name+'.bsrmap')
        details = M.metadata(name,'Piotr','Próba ąęść','1.1')
        size = M.export_map(src,package,details)
        original = {k:p.read_bytes() for k,p in M.layers(src).items() if p.exists()}
        with patch.object(route,'ROOT',root/'import'):
            t = time.perf_counter()
            data = M.read_map(package)
            t1 = time.perf_counter()
            path,r,w = M.import_map(data,name)
            t2 = time.perf_counter()
            assert r==radius and M.info(path)==details
            assert original=={k:p.read_bytes() for k,p in M.layers(path).items() if p.exists()}
            reject(lambda:M.import_map(data,name))
            reject(lambda:M.import_map(data,'../escape'))
            copy,_,_ = M.import_map(data,name+'_2')
            assert M.decode(copy.read_bytes())['name']==name+'_2'
            again = root/'again.bsrmap'
            M.export_map(path,again,M.info(path))
            assert data==M.read_map(again)
            print(name,size,'read_ms',round((t1-t)*1000,2),'import_ms',round((t2-t1)*1000),flush=True)
            if full:
                import export_world
                import check_game_package
                with tempfile.TemporaryDirectory(dir=root) as work:
                    out = Path(work)/'out'
                    start = time.perf_counter()
                    export_world.build(name,out)
                    mid = time.perf_counter()
                    check_game_package.check(out)
                    print(name,'build',round(mid-start,2),'check',round(time.perf_counter()-mid,2),flush=True)
    manifest,parts = data
    bad = root/'bad.bsrmap'
    for m,files in [(dict(manifest,format='BSR.map/2'),parts),
                    (dict(manifest,generator='future'),parts),
                    (manifest,dict(parts,**{'../layout.json':b'x'})),
                    (manifest,dict(parts,**{'layout.json':b'{}'})),
                    (manifest,{'preview.jpg':b'x'}),
                    (manifest,dict(parts,**{'preview.jpg':bytes(262145)}))]:
        with zipfile.ZipFile(bad,'w') as archive:
            archive.writestr('manifest.json',M.encode(m))
            for k,v in files.items():
                archive.writestr(k,v)
        reject(lambda:M.read_map(bad))
    with patch.object(route,'ROOT',root/'invalid'):
        reject(lambda:M.import_map((dict(manifest,requires={}),parts),'Invalid'))
        assert not list(route.catalogue())
    print('5S.2B OK',len(saved))


if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        test(Path(tmp),'--full' in sys.argv)
