"""Shared, lazy library for World V2. IDs are logical slots, never paths from a map."""
from functools import lru_cache
from collections import OrderedDict
from hashlib import sha256
import struct
import numpy as np
import placements as P
import environment as env
import scenery as S

L = P.landscape
PACK = 'bsr.core'
VERSION = 1


class TextureCache:
    """Keep immutable encoded FSP payloads in the export process, never on disk."""
    def __init__(self, budget=12*1024**2):
        self.budget = budget
        self.entries = OrderedDict()
        self.size = self.hits = self.misses = 0

    def encode(self,w,h,bgra):
        key = (w,h,sha256(bgra).digest())
        if key in self.entries:
            self.hits += 1
            self.entries.move_to_end(key)
            return self.entries[key]
        self.misses += 1
        enc = S.FSP.xor_transform(S.FSP._rle_encode(bgra,4),0)
        data = struct.pack('<5I',w,h,11,1,len(enc))+enc
        if len(data)<=self.budget:
            while self.size+len(data)>self.budget:
                self.size -= len(self.entries.popitem(last=False)[1])
            self.entries[key] = data
            self.size += len(data)
        return data


encoded = TextureCache()


def model_id(slug):
    if slug not in P.MODELS:
        raise ValueError('Brak modelu '+slug)
    return PACK+'/model/'+slug


def model(slug):
    model_id(slug)
    return P.MODELS[slug]


@lru_cache(maxsize=256)
def mesh(item):
    """Only camera-independent instances. Frozen Item includes size, sponsor and pose."""
    data = item.mesh()
    data.setflags(write=False)
    return data


def material_id(family,key):
    return f'{PACK}/material/{family}/{key}'


def surface_id(name):
    return material_id('track',name.replace(' #','_'))


def slots(slug,sponsor=None):
    """Stable order of material slots for the base mesh, including optional sponsor."""
    model_id(slug)
    if slug not in L.STATIC:
        if slug in P.CARDS:
            yield material_id('card',slug),slug,None
        elif slug in P.BUILDINGS:
            yield material_id('building',slug),slug,None
        else:
            yield material_id('paddock','atlas'),slug,None
        return
    for i,(name,part) in enumerate(L.parts(slug)):
        if slug in L.track_props.ASSETS:
            # Even a renamed source file retains its slot on the same model.
            key = material_id('prop',f'{slug}/{i}')
        elif slug in L.ARCHES:
            if name in L.arches.ADS:
                name = sponsor or name
            key = material_id('gate',name)
        else:
            key = surface_id(name)
        yield key,name,part


@lru_cache(maxsize=96)
def material(key):
    """Resolve a logical ID to immutable width, height, RGBA and render key."""
    pack,kind,family,name = key.split('/',3)
    if (pack,kind)!=(PACK,'material'):
        raise ValueError(key)
    if family=='prop':
        slug,index = name.split('/')
        if slug not in L.track_props.ASSETS:
            raise ValueError(key)
        source = L.parts(slug)[int(index)][0]
        w,h,raw,_ = L.track_props.texture(source)
    elif family=='gate':
        w,h,raw,_ = L.arches.texture(name)
    elif family=='track':
        if name=='wild':
            w,h,raw,_ = L.nature.texture()
        elif name=='needles':
            w,h,raw,_ = L.needles()
        else:
            w,h,raw,_ = S.texture(name.replace('Material_','Material #'))
    elif family=='paddock' and name=='atlas':
        return P.paddock.atlas()
    elif family in ('building','card'):
        image = P.CARDS[name].pixels() if family=='card' else P.BUILDINGS[name].atlas()
        h,w = image.shape[:2]
        raw = image.tobytes()
    else:
        raise ValueError(key)
    return w,h,raw,key


@lru_cache(maxsize=24)
def _backdrop(name,stamp):
    w,h,_,image = env.index.decode((env.index.SOURCE/name).read_bytes())
    image = image.reshape(h,w,4)
    image.setflags(write=False)
    return image


def backdrop(name):
    f = env.index.SOURCE/name
    st = f.stat()
    return _backdrop(name,(st.st_mtime_ns,st.st_size))


def backgrounds(settings):
    if settings.enabled:
        for code in sorted({settings.sky,'C2'}):
            yield material_id('sky',code),f'do_{code}_512.fsp'
        if settings.forest:
            style = 'park' if settings.landscape in env.LANDSCAPE_WOODS else 'default'
            for i,path in enumerate(env.woods_for(settings.landscape)):
                yield material_id('forest',f'{style}/{i}'),path
        if settings.mountains:
            for i,path in enumerate(env.MOUNTAIN_STRIPS):
                yield material_id('mountains',str(i)),path


def fingerprint(array):
    data = np.ascontiguousarray(array)
    h = sha256(str(data.shape).encode('ascii'))
    h.update(data)
    return h.hexdigest()


@lru_cache(maxsize=128)
def model_hash(slug):
    base = mesh(P.Item(slug,0,0,0))
    h = sha256(fingerprint(base.astype('<f4')).encode())
    for key,_,part in slots(slug):
        h.update(f'{key}:{len(part) if part is not None else len(base)}\n'.encode())
    return h.hexdigest()


@lru_cache(maxsize=192)
def material_hash(key):
    w,h,pixels,_ = material(key)
    digest = sha256(struct.pack('<II',w,h))
    digest.update(pixels)
    return digest.hexdigest()


def describe(world,items,settings):
    if world.pack.missing:
        raise ValueError('Brak materiału · '+str(world.pack.missing[0]))
    hashes = {}
    materials = {surface_id(name) for name in world.pack.images}
    for slug,sponsor in {(item.model,item.sponsor) for item in items}:
        hashes[model_id(slug)] = model_hash(slug)
        materials.update(key for key,_,_ in slots(slug,sponsor))
    for key in sorted(materials):
        hashes[key] = material_hash(key)
    for key,name in backgrounds(settings):
        hashes[key] = fingerprint(backdrop(name))
    return dict(packs={PACK:VERSION},sha256=dict(sorted(hashes.items())))


def compare(expected,current):
    if expected.get('packs')!=current['packs']:
        raise ValueError('Niezgodne pakiety zasobów · '+str(expected.get('packs')))
    before,after = expected['sha256'],current['sha256']
    diff = sorted(k for k in before.keys()|after.keys() if before.get(k)!=after.get(k))
    if diff:
        raise ValueError(f'Niezgodne zasoby ({len(diff)}) · '+', '.join(diff[:5]))


def catalogue():
    """Enumerate all built-in models and available materials for diagnostics."""
    rows = {}
    keys = set()
    for slug in sorted(P.MODELS):
        ids = [key for key,_,_ in slots(slug)]
        rows[model_id(slug)] = dict(label=model(slug).label,materials=ids,sha256=model_hash(slug))
        keys.update(ids)
    keys.update(material_id('gate',ad) for ad in L.arches.ADS)
    keys.update(surface_id(k) for k in (S.ROAD,S.GRASS,S.STRIPE,'curb_m','hekwerkfull',
                'pilon','paal','stoponder_m','Material #14',*S.SOLID,
                *('barrier/'+s for s in ('timber','rail','stripe','ranch','mesh')),
                *(f'reclame_m{i:02}' for i in range(2,14))))
    for key in sorted(keys):
        rows[key] = dict(size=material(key)[:2],sha256=material_hash(key))
    for code in env.SKIES:
        settings = env.Environment(sky=code)
        for key,path in backgrounds(settings):
            if key not in rows:
                rows[key] = dict(sha256=fingerprint(backdrop(path)))
    for landscape in env.LANDSCAPE_WOODS:
        for key,path in backgrounds(env.Environment(landscape=landscape)):
            if key not in rows:
                rows[key] = dict(sha256=fingerprint(backdrop(path)))
    return dict(pack=PACK,version=VERSION,entries=rows)
