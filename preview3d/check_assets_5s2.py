"""Headless tests. Only write to a new temporary directory."""
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
from unittest.mock import patch
import numpy as np
import export_world as E
import world_assets as A
import check_game_package as C


def check(tmp):
    for bound in (1,2,7,100000):
        x = np.random.default_rng(42).integers(bound,size=128*1025,dtype='u4')
        assert E.FSP._rle_decode(E.atlas_packets(x.tobytes()),4,x.size)==x.tobytes()
    stage = tmp/'source'
    stage.mkdir()
    for name in ('high','low'):
        (stage/(name+'.fsp')).write_bytes(b'pixels')
    with patch.object(A.os,'link',side_effect=PermissionError):
        assets = A.compact(stage)
    assert assets['fallback']==1 and not assets['saved']
    (stage/'world.json').write_text(json.dumps(dict(assets=assets)))
    with closing(sqlite3.connect(':memory:')) as db:
        key = A.store(db,stage)
        assert A.store(db,stage)==key
        assert db.execute('select count(*) from assets').fetchone()==(1,)
        target = tmp/'out'
        A.restore(db,key,target)
        A.verify(target,dict(assets=assets))
        try:
            A.restore(db,key,target)
        except FileExistsError:
            pass
        else:
            raise AssertionError('overwrite')
        (target/'high.fsp').write_bytes(b'changed')
        try:
            A.verify(target,dict(assets=assets))
        except ValueError:
            pass
        else:
            raise AssertionError('hash')
        assert (stage/'high.fsp').read_bytes()==b'pixels'


def atlas_pixels(file):
    from bsr_crypto import BSR_XOR_KEY
    w,h,fmt,flags,n = map(int,np.fromfile(file,'<u4',count=5))
    data = np.fromfile(file,'u1',offset=20)
    assert len(data)==n
    key = np.frombuffer(BSR_XOR_KEY,'u1')
    split = n//len(key)*len(key)
    data[:split].reshape(-1,len(key))[:] ^= key
    data[split:] ^= key[:n-split]
    return w,h,fmt,flags,E.FSP._rle_decode(data.tobytes(),4,w*h)


def oval(tmp):
    folder = tmp/'oval'
    report = E.build('Oval_01',folder)
    C.check(folder)
    stats = report['assets']
    paths = [folder/p for p in stats['files']]
    unique = {p.stat().st_ino:p.stat().st_size for p in paths}
    print('links',stats['linked'],'fallback',stats['fallback'],'bytes',sum(unique.values()))
    assert stats['linked'] and stats['logical']-stats['saved']==sum(unique.values())
    old = E.scene.ROOT/'CustomTracks'/'Oval_01'
    for f in paths:
        orig = old/f.relative_to(folder)
        assert not f.samefile(orig)
        if f.suffix=='.fsp' and orig.stat().st_size>4000000:
            assert atlas_pixels(f)==atlas_pixels(orig)
        else:
            assert A.digest(f)==A.digest(orig),f


if __name__=='__main__':
    with tempfile.TemporaryDirectory(dir=E.scene.ROOT/'BSR_Diagnostics') as tmp:
        check(Path(tmp))
        if '--oval' in sys.argv:
            oval(Path(tmp))
    print('5S.2 OK')
