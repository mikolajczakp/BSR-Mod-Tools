"""Read-only inventory of local HIGH maps. Cache only previews and metadata."""
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
import numpy as np
from PySide6.QtGui import QImage
from PySide6.QtCore import Qt
import scene
import bsr_fsp as fsp
from bsr_crypto import BSR_XOR_KEY
from bsr_fso_geom import GeomFso

ROOT = scene.ROOT/'Data'
SOURCE = ROOT/'Maps_high'
CACHE = scene.ROOT/'BSR_Diagnostics'/'textures5g'
INDEX = CACHE/'index.json'
GROUPS = {'bo':'Roślinność','co':'Tła i panoramy','do':'Niebo','mu':'Ściany i materiały',
          'ge':'Budynki','bb':'Reklamy','we':'Trasa i nawierzchnie','bd':'Podłoże',
          'sg':'Wyposażenie','hw':'Ogrodzenia','vv':'Oświetlenie','fx':'Efekty',
          'to':'Przeszkody','xt':'Wyposażenie','au':'Pojazdy'}


def category(path):
    name = path.stem.lower()
    if path.parent.name.lower()=='skineditor':
        return 'Skórki'
    if re.fullmatch('256[a-z]+',name):
        return 'Postacie'
    if name.startswith(('shadowmap','spraymap','sunflare')):
        return 'Efekty'
    if name.startswith(('minimap','menu')):
        return 'Mapy i menu'
    return GROUPS.get(name.split('_')[0],'Pozostałe')


def decode(raw):
    w,h,fmt,_,size = struct.unpack_from('<5I',raw)
    offset = 1044 if fmt==1 else 20
    if not (0<w<=8192 and 0<h<=8192 and len(raw)==offset+size):
        raise ValueError('Nieprawidłowy nagłówek FSP')
    bpp = 1 if fmt==1 else fsp.FMT_BPP[fmt]
    key = np.frombuffer(BSR_XOR_KEY,dtype='u1')
    payload = np.frombuffer(raw,dtype='u1',offset=offset).copy()
    whole = size//16*16
    payload[:whole].reshape(-1,16)[:] ^= key
    payload[whole:] ^= key[:size-whole]
    px = fsp._rle_decode(payload.tobytes(),bpp,w*h)
    if len(px)!=w*h*bpp:
        raise ValueError('Błędna długość RLE')
    rgba = np.empty((w*h,4),dtype='u1')
    if fmt==1:
        palette = np.frombuffer(raw[20:1044],'u1').reshape(256,4)
        rgba[:] = palette[np.frombuffer(px,'u1')][:,[2,1,0,3]]
    elif fmt in (7,11):
        src = np.frombuffer(px,'u1').reshape(-1,bpp)
        rgba[:,:3] = src[:,2::-1]
        rgba[:,3] = src[:,3] if fmt==11 else 255
    else:
        bits = {2:(5,6,5,0),4:(5,5,5,1),5:(4,4,4,4)}[fmt]
        v = np.frombuffer(px,'<u2')
        for channel in (2,1,0,3):
            mask = (1<<bits[channel])-1
            rgba[:,channel] = (v & mask)*255//mask if mask else 255
            v = v>>bits[channel]
    return w,h,fmt,rgba


def image(w,h,rgba):
    return QImage(rgba.data,w,h,w*4,QImage.Format.Format_RGBA8888).flipped(Qt.Orientation.Vertical)


def references():
    refs = set()
    for file in sorted((ROOT/'Tracks').glob('*_high.fso')):
        track = file.stem[:-5]
        fields = [s.decode('latin1') for s in GeomFso.load(file).footer.split(b'\0') if s]
        for s in fields:
            if s.lower().endswith('.tga'):
                name = s.replace('\\','/').split('/')[-1][:-4]+'.fsp'
                refs.add((track+'/'+name).casefold())
    return refs


def build():
    CACHE.mkdir(exist_ok=True,parents=True)
    refs = references()
    entries,seen,errors = {},{},[]
    for file in sorted(SOURCE.rglob('*.fsp')):
        rel = file.relative_to(SOURCE).as_posix()
        raw = file.read_bytes()
        digest = sha256(raw).hexdigest()
        fmt = int.from_bytes(raw[8:12],'little')
        if digest not in seen:
            try:
                w,h,fmt,rgba = decode(raw)
                uid = sha256(struct.pack('<II',w,h)+rgba.tobytes()).hexdigest()
                if uid not in entries:
                    alpha = rgba[:,3]
                    mode = 'Pełna' if alpha.min()==255 else 'Maska' if not np.any((alpha>0)&(alpha<255)) else 'Półprzezroczysta'
                    thumb = image(w,h,rgba).scaled(240,150,Qt.AspectRatioMode.KeepAspectRatio,
                                                 Qt.TransformationMode.SmoothTransformation)
                    if not thumb.save(str(CACHE/(uid+'.png'))):
                        raise OSError('Błąd zapisu miniatury')
                    entries[uid] = dict(id=uid,w=w,h=h,alpha=mode,files=[])
                seen[digest] = uid
            except (ValueError,KeyError,struct.error) as exc:
                errors.append([rel,str(exc)])
                continue
        row = entries[seen[digest]]
        row['files'].append(dict(path=rel,group=category(file),fmt=fmt,
                                 fso=rel.casefold() in refs))
    data = dict(entries=list(entries.values()),errors=errors)
    scene.diag.atomic(INDEX,json.dumps(data,ensure_ascii=False,indent=1))
    print(len(entries),len(seen),sum(len(e['files']) for e in entries.values()),len(errors),errors[:4])
    print(Counter(e['files'][0]['group'] for e in entries.values()))


if __name__=='__main__':
    build()
