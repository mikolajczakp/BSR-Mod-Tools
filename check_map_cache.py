"""Exercise the launcher transaction in isolation, without starting BSR."""
from pathlib import Path
from tempfile import TemporaryDirectory
import json
import sys
from unittest.mock import patch
from zipfile import BadZipFile

sys.path.insert(0,str(Path(__file__).resolve().parent/'preview3d'))
import map_cache as M
import map_builder


def small_build(package,folder,label,key,conditions=None):
    folder.mkdir()
    (folder/'real80_meta.fso').write_bytes(b'test')
    r = dict(name=package[0]['project'],map_cache=key,installed_as=label,
             assets=M.world_assets.compact(folder))
    (folder/'world.json').write_text(json.dumps(r),'utf8')
    return r


def expect(error,action):
    try:
        action()
    except error:
        return
    raise AssertionError(error)


def verify(root):
    c = M.Cache(root)
    with c.lock():
        with patch.object(M.game_export,'check_game_closed'), patch.object(map_builder,'build',small_build):
            run(c)


def run(c):
    maps = M.ROOT/'BSR_AI_WORKSPACE/WORLD_PROJECTS/BSRMAP_5S2C'
    first = maps/'Oval_01.bsrmap'
    original = b'other=1\r\ncustom=Oval_01_D1\r\nuser=Piotr\r\n'
    c.ini.write_bytes(original)
    original_map = c.tracks/'Oval_01_D1'
    original_map.mkdir()
    (original_map/'real80_meta.fso').write_bytes(b'original')
    one,hit = c.prepare(first,False)
    assert not hit and c.ini.read_bytes()==original
    assert c.prepare(first)==(one,True)
    active = c.ini.read_bytes()
    assert active==original.replace(b'Oval_01_D1',one.encode())
    with patch.object(map_builder,'build',side_effect=RuntimeError('interrupted')):
        expect(RuntimeError,lambda:c.prepare(maps/'Grip_100.bsrmap'))
    bad = c.root/'invalid.bsrmap'
    bad.write_bytes(b'bad')
    expect(BadZipFile,lambda:c.prepare(bad))
    assert c.ini.read_bytes()==active
    c.load()
    c.switch(c.state['previous'])
    assert c.ini.read_bytes()==original
    (c.tracks/one/'real80_meta.fso').write_bytes(b'modified')
    two,hit = c.prepare(first)
    assert not hit and two!=one
    donor = c.root/'Data/Tracks'
    donor.mkdir(parents=True)
    (donor/'x.fso').write_bytes(b'new')
    three,hit = c.prepare(first)
    assert not hit and three!=two
    for f in sorted(maps.glob('Grip_*.bsrmap')):
        assert not c.prepare(f,False)[1]
    assert len(c.entries)==3 and three in c.entries
    assert not (c.tracks/two).exists()
    assert (c.tracks/one/'real80_meta.fso').read_bytes()==b'modified'
    assert (original_map/'real80_meta.fso').read_bytes()==b'original'
    assert c.prepare(first)==(three,True)
    c.load()
    c.ini.write_bytes(active+b'new=1\r\n')
    expect(RuntimeError,lambda:c.switch('Oval_01_D1'))
    print('OK · warm, hit, activate, rollback, restore, invalidation, LRU, protection')


if __name__=='__main__':
    with TemporaryDirectory() as tmp:
        verify(Path(tmp))
