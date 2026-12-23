"""Headless climate and launcher tests. No window and no game process."""
import json
import struct
from pathlib import Path
import sys
from unittest.mock import patch
from tempfile import TemporaryDirectory
import numpy as np

sys.path.insert(0,str(Path(__file__).resolve().parent/'preview3d'))
import map_cache as cache
import race_weather as climate
import map_builder


def verify():
    with patch.object(cache.subprocess,'Popen') as spawn, patch.object(cache.os,'startfile') as shell:
        cache.launch()
        shell.assert_not_called()
        denied = OSError()
        denied.winerror = 740
        spawn.side_effect = denied
        cache.launch()
        shell.assert_called_once_with(str(cache.ROOT/'Big Scale Racing.exe'),'runas',cwd=str(cache.ROOT))
        denied.winerror = 2
        try:
            cache.launch()
        except OSError as err:
            assert err.winerror==2
        else:
            raise AssertionError('Launch error ignored')
        assert shell.call_count==1
    settings = climate.env.Environment()
    seen = set()
    for season in climate.env.SEASONS:
        for day in climate.env.DAYTIMES:
            for weather in climate.choices(season):
                pick = season,day,weather
                env = climate.settings(settings,pick)
                raw,info = climate.record(pick)
                assert len(raw)==1344 and env.season==season and env.daytime==day
                for slot in climate.SLOTS:
                    check_slot(raw,slot,info['profile'])
                assert env.is_winter==(season=='Zima')
                assert info['snow']==0 or env.is_winter
                assert env.wheels=='snow' if env.is_winter else (env.wheels=='wet')==(info['native'] in ('rain','wet'))
                seen.add(pick)
    assert len(seen)==56
    print('56 settings, profiles, fallback 740 OK')
    c=cache.Cache(cache.ROOT)
    c.load()
    for label,entry in c.entries.items():
        path=c.tracks/label
        if not (path/'world_climate_v2.txt').exists():
            continue
        assert cache.verified(path,entry)
        report=json.loads((path/'world.json').read_bytes())
        v=report['visuals']['climate']
        pick=v['season'],v['daytime'],v['weather']
        assert climate.record(pick)[1]==v
        for slot in climate.SLOTS:
            assert (path/f'real80_weather_{slot}.bin').read_bytes()==climate.slot_record(climate.record(pick)[0],slot)
        if entry['project']=='Oval_01' and v['season']=='Zima':
            for level in ('Maps_high','Maps_low'):
                for stem in ('bo_tak_a','bo_tak_b'):
                    rgba=map_builder.d1.E.FSP.decode_fsp_to_rgba(path/level/'real80'/(stem+'.fsp'))[3]
                    px=np.frombuffer(rgba,'u1').reshape(-1,4)
                    assert px[:,3].min()==0 and px[:,3].max()==255
                    avg=px[px[:,3]>127,:3].mean(axis=0)
                    if stem=='bo_tak_a':
                        assert avg[1]>avg[2]>avg[0] and (px[px[:,3]>127,0]>160).mean()>.05,avg
                    else:
                        assert avg[2]>avg[1]>avg[0],avg
        print(label,v['weather'],v['profile'],'OK')


def check_slot(data,slot,profile):
    source=cache.ROOT/'Data'/'Tracks'/f'real80_weather_{slot}.bin'
    original=climate.xor_transform(source.read_bytes(),0)
    record=climate.xor_transform(climate.slot_record(data,slot),0)
    assert len(record)==1344 and record[:8]==original[:8]
    assert record[764:768]==original[764:768]
    n=struct.unpack_from('<I',record,764)[0]
    assert 1<=n<=18
    for i in range(n):
        assert record[768+i*32:800+i*32].split(b'\0')[0]==profile.encode('ascii')


if __name__=='__main__':
    verify()
