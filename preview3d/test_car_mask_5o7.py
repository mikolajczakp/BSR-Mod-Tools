"""Reversible Oval_01 lighting comparison. Run with the game closed."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import struct
from uuid import uuid4

import scene
import bsr_fsp as F

TRACK = scene.ROOT/'CustomTracks'/'Oval_01'
BACKUP = scene.ROOT/'BSR_Diagnostics'/'5o7c'/'Oval_01_corrected'
FILES = [f'Maps_{level}/real80/Shadowmap{sky}.fsp'
         for level in ('high','low') for sky in ('sun','sunset')]


def hashes():
    return {p.relative_to(TRACK).as_posix():sha256(p.read_bytes()).hexdigest()
            for p in TRACK.rglob('*') if p.is_file()}


def mask(data):
    w,h,fmt,flags,n = struct.unpack('<5I',data[:20])
    if (w,h,fmt,flags,n)!=(512,512,1,1,len(data)-1044):
        raise ValueError('Unexpected FSP header')
    _,_,palette,result = F.read_indexed(data)
    if palette!=F.SHADOW_PALETTE:
        raise ValueError('Unexpected shadow palette')
    if len(result)!=w*h:
        raise ValueError('Incomplete FSP')
    return result


def write(path,data):
    tmp = path.with_name(uuid4().hex+'.tmp')
    tmp.write_bytes(data)
    tmp.replace(path)


def run(mode):
    before = hashes()
    manifest = BACKUP/'sha256.json'
    if mode in ('prepare','backup'):
        originals = {k:(TRACK/k).read_bytes() for k in FILES}
        if not all(any(mask(d)) for d in originals.values()):
            raise ValueError('Expected non-empty baseline')
        BACKUP.mkdir(parents=True,exist_ok=False)
        for k,d in originals.items():
            (BACKUP/k).parent.mkdir(exist_ok=True,parents=True)
            (BACKUP/k).write_bytes(d)
        manifest.write_text(json.dumps(before,indent=2),'utf8')
    baseline = json.loads(manifest.read_text('utf8'))
    original = {k:(BACKUP/k).read_bytes() for k in FILES}
    zero = {k:(TRACK/k).with_name('Shadowmaprain.fsp').read_bytes() for k in FILES}
    test = baseline.copy()
    for k in FILES:
        if sha256(original[k]).hexdigest()!=baseline[k] or any(mask(zero[k])):
            raise ValueError(k)
        test[k] = sha256(zero[k]).hexdigest()
    if before not in (baseline,test):
        raise ValueError('Package changed since backup')
    if mode not in ('check','backup'):
        target = original if mode=='restore' else zero
        current = {k:(TRACK/k).read_bytes() for k in FILES}
        try:
            for k,d in target.items():
                write(TRACK/k,d)
            if hashes()!=(baseline if mode=='restore' else test):
                raise ValueError('Verification failed')
        except Exception:
            for k,d in current.items():
                write(TRACK/k,d)
            raise
    after = hashes()
    print('5O.7C ZERO' if after==test else '5O.7C SHADOWS',len(after),'files')
    print('Changed:',[k for k in after if after[k]!=baseline[k]])
    for k in FILES:
        print(k,'peak',max(mask((TRACK/k).read_bytes())))


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('mode',choices=('prepare','backup','restore','zero','check'))
    run(parser.parse_args().mode)
