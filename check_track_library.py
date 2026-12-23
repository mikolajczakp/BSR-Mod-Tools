"""Offline integration exercise. Never launches the game. Uses the 5S4D lab."""
import json
import logging
import re
from pathlib import Path
from unittest.mock import patch
from tempfile import TemporaryDirectory
import shutil
import zipfile
import track_library as L
import bsr_fsp as F


def check(entry,c):
    data=L.GAME/'Data'
    tracks=data/'Tracks'
    L.check_order(tracks)
    active=L.current()
    assert active['uid']==entry.uid
    src=c.tracks/active['cache']
    assert L.M.verified(src,c.entries[src.name])
    assert L.digest(tracks/'real80.bin')==L.digest(L.ROOT/'Data/Tracks/real80.bin')
    assert L.digest(tracks/'zzov01_meta.fso')==L.digest(src/'real80_meta.fso')
    assert F.xor_transform((tracks/'zzov01.bin').read_bytes(),0)[:4]==bytes([8,0,0,0])
    assert b'zzov01\0'+entry.project.encode()+b'\0' in F.xor_transform((data/'Languages/English.bin').read_bytes(),0)
    assert len(list(tracks.glob('zzov01_weather_*')))==5
    assert {p.name for p in tracks.glob('world*')}=={p.name for p in src.glob('world*') if p.suffix!='.json'}
    for lod in ('high','mid','low'):
        assert L.digest(tracks/f'zzov01_{lod}.fst')==L.digest(src/f'real80_{lod}.fst')
        raw=(tracks/f'zzov01_{lod}.fso').read_bytes()+(tracks/'menutrack_zzov01.fso').read_bytes()
        textures={s.decode().split('\\')[-1][:-4] for s in re.findall(rb'[ -~]{3,}\.(?:tga|bmp|jpg)',raw,re.I)}
        assert textures
        for quality in ('Maps_high','Maps_low'):
            folder=data/quality/L.SLOT
            missing=[name for name in textures if not (folder/(name+'.fsp')).is_file()]
            assert not missing,missing
            for name in ('top','shadow'):
                assert F.decode_fsp_to_rgba(folder/('menuov01'+name+'.fsp'))[:2]==(512,512)
    print('OK',entry.project,active['cache'],len(c.entries),flush=True)


def exercise():
    c=L.cache()
    logging.basicConfig(filename=L.LAB/'library.log',level=20,format='%(asctime)s %(message)s')
    with c.lock():
        projects={p.project:p for p in L.catalog()[0]}
        for name in ('Grip_Snow','Grip_Wet','Grip_100','Grip_5Q','Oval_01'):
            entry=projects[name]
            L.activate(c,entry)
            check(entry,c)
            assert L.warm(c,entry)[1]
            assert len(c.entries)<=3
        print('5/5, warm reads OK')


def catalog_test(folder,entry):
    manifest,parts=L.bsrmap.read_map(entry.file)
    layout=json.loads(parts['layout.json'])
    for i in range(25):
        layout['ctrl'][0][0]+=0.001
        parts['layout.json']=L.bsrmap.encode(layout)
        manifest['sha256']=L.bsrmap.checksums(parts)
        with zipfile.ZipFile(folder/f'{i}.bsrmap','w') as z:
            for name,raw in parts.items():
                z.writestr(name,raw)
            z.writestr('manifest.json',L.bsrmap.encode(manifest))
    shutil.copyfile(folder/'0.bsrmap',folder/'duplicate.bsrmap')
    (folder/'broken.bsrmap').write_bytes(b'bad')
    entries,issues=L.catalog(folder)
    assert len(entries)==25 and len(issues)==2
    print('25 catalog entries, duplicate and invalid archive skipped')


def transaction_test(folder,a,b):
    game=folder/'Game'
    with patch.multiple(L,LAB=folder,GAME=game,SAVES=folder/'Profiles',
                        ACTIVE=folder/'active.json',PENDING=folder/'switch.json',
                        TX=folder/'Transaction',check_order=lambda p:None):
        seed=game/'Seed'
        for rel in L.PERSONAL:
            p=seed/rel
            if not p.suffix:
                p.mkdir(parents=True)
            else:
                p.write_bytes(b'initial')
        for rel in L.RESOURCES:
            (game/rel).parent.mkdir(parents=True,exist_ok=True)
        (game/'Data/Languages/English.bin').write_bytes(b'original')
        def stage(entry):
            root=folder/'stage'
            for rel in L.RESOURCES:
                p=root/rel
                p.parent.mkdir(parents=True,exist_ok=True)
                p.write_text(entry.project)
            return root
        L.publish(stage(a),a,'one')
        player=game/'Data/Players/test.bin'
        ghost=game/'Data/Times/test.bin'
        player.write_bytes(b'first')
        ghost.write_bytes(b'ghost')
        L.publish(stage(b),b,'two')
        assert not player.exists() and not ghost.exists()
        player.write_bytes(b'second')
        L.publish(stage(a),a,'three')
        assert player.read_bytes()==b'first' and ghost.read_bytes()==b'ghost'
        prev=L.current()
        before=L.state_hash(game)
        # Simulate a process interrupt half way through installing profiles.
        original=Path.rename
        def fail(p,dest):
            if p==L.TX/'new/Data/Times':
                raise InterruptedError
            return original(p,dest)
        with patch.object(Path,'rename',fail),patch.object(L,'recover',lambda:None):
            try:
                L.publish(stage(b),b,'four')
            except InterruptedError:
                pass
        assert L.PENDING.exists()
        L.recover()
        assert L.current()==prev and L.state_hash(game)==before
        assert L.resource_hash(game)==prev['resources']
        L.publish(stage(b),b,'five')
        assert player.read_bytes()==b'second' and not ghost.exists()
        print('Profile and Times isolation, interruption, recovery OK')


def offline():
    a,b=L.catalog()[0][:2]
    with TemporaryDirectory() as tmp:
        catalog_test(Path(tmp),a)
    with TemporaryDirectory() as tmp:
        transaction_test(Path(tmp),a,b)


if __name__=='__main__':
    offline()
    exercise()
