"""OEM seasonal material cache. Source textures stay read-only."""
from contextlib import ExitStack
from hashlib import sha256
import logging
import struct
import time
import numpy as np
import fast_fsp as codec
import layers
from oem_weather import KEYS, ALL


def role(name):
    if name.startswith(('xt_shadowrucphen','xt_shadow_baanbr_wet_', 'fx_shadowvelp',
                        'fx_shadowmach','fx_shadowmap_velo','fx_shadowmap_kzs','fx_shadow_zwolle_')):
        return 'light'
    if name.startswith(('bd_overgangag','bd_overgangcurbs')):
        return 'edge'
    if name.startswith(('bd_grint_', 'bd_zand_')):
        return 'soil'
    if name.startswith(('we_asphalt_', 'we_kzs_bodem_', 'we_beton_', 'bd_beton')):
        return 'road'
    if name.startswith(('we_velodrome_', 'bd_grenenplanken','bd_zijbaan','bd_tennis')):
        return 'indoor'
    if name.startswith(('we_asfalt_machstartpos','we_asfalt_lijn','we_asfalt_ster')):
        return None
    if name.startswith(('fx_realschaduw_', 'fx_shadowmbc')):
        return 'light'
    if name.startswith('bd_') and 'gras' in name:
        return 'edge' if 'overgang' in name else 'grass'
    if name.startswith(('bo_tak_', 'bo_eik_', 'bo_boomdeel_', 'bo_mbc_', 'reflectieboom')):
        return 'leaves'
    if name.startswith(('we_asfalt_', 'we_stoeptile_', 'we_voetpad_', 'we_klinkvis_')):
        return 'road'


def backdrop(a, s, weather, seasons):
    # Distant foliage has a baked haze. Preserve the silhouette and
    # soften the contrast relative to the foreground tree cutouts.
    out = a.copy()
    rgb = a[:,:,:3].astype('f4')
    if s == 1:
        target = rgb*[.91,1.04,.92]
    else:
        target = weather.foliage(a,seasons[s])[:,:,:3].astype('f4')
    if s == 3:
        # Keep dark branches under the snow, including opaque hedges.
        amount = .78 + .22*np.clip(rgb[:,:,1:2]/110,0,1)
    elif s == 2:
        amount = .68 + .28*np.clip((rgb[:,:,1:2]-rgb[:,:,2:3])/28,0,1)
    else:
        amount = .8
    out[:,:,:3] = np.clip(np.rint(rgb+(target-rgb)*amount),0,255)
    return out


def mountain(a):
    # Distant mountain ridges: row 0 is the valley floor, row -1 is the sky.
    # Natural alpine snow dusting on brighter high slopes without a hard crest halo.
    out = a.copy()
    rgb = a[:,:,:3].astype('f4')
    lum = rgb @ np.array([.24,.63,.13],dtype='f4')
    height = np.linspace(0.,1.,len(a),dtype='f4')[:,None]
    snow = np.clip((lum-88.)/105. + .38*height - .10,0.,1.)
    snow = (.08 + .82*snow*snow*(3.-2.*snow))[:,:,None]
    rock = lum[:,:,None]*[.60,.66,.76] + [10,16,26]
    out[:,:,:3] = np.clip(np.rint(rock*(1.-snow) + snow*[222,232,242]),0,255)
    return out


def grade(a, kind, s, weather, seasons):
    if kind == 'mountain':
        return mountain(a)
    if kind == 'backdrop':
        return backdrop(a,s,weather,seasons)
    if kind == 'soil':
        return grade(a,'grass' if s==3 else 'indoor',s,weather,seasons)
    if kind == 'indoor':
        # Retain the wooden racing surface and markings in winter.
        out = a.copy()
        gain = ((1,1.04,.97), (1.04,1,.97), (1.06,.96,.89), (.88,.96,1.08))[s]
        out[:,:,:3] = np.clip(np.rint(a[:,:,:3]*gain),0,255)
        return out
    if kind == 'light':
        # Keep the native shadow gradient and wet reflection channel.
        gain = ((1.02,1.04,1), (1,1,1), (1.05,.965,.87), (.91,.985,1.06))[s]
        lift = ((1,2,1), (0,0,0), (3,1,0), (4,7,11))[s]
        lut = np.clip(np.rint(np.arange(256)[:,None]*gain+lift),0,255).astype('u1')
        out = a.copy()
        for i in range(3):
            out[:,:,i] = lut[a[:,:,i],i]
        return out
    if kind == 'leaves' and s != 1:
        return weather.foliage(a,seasons[s])
    rgb = a[:,:,:3].astype('f4')
    y = rgb @ np.array([.24,.63,.13],dtype='f4')
    if s == 3:
        # Keep aggregate visible through a thin layer on the racing surface.
        road = rgb*[.62,.65,.68]+[53,59,64]
        grass = y[:,:,None]*[.41,.4,.36]+[152,163,178]
    else:
        road = rgb
        gain = ((1.08,1.16,.83),(.84,1.03,.86),(1.24,.86,.58))[s]
        grass = rgb*gain + ((8,6,0),(0,0,1),(14,3,0))[s]
    if kind == 'edge':
        mask = np.clip((rgb[:,:,1]-rgb[:,:,2]-3)/26,0,1)[:,:,None]
        color = road+(grass-road)*mask
    else:
        color = road if kind == 'road' else grass
    out = a.copy()
    out[:,:,:3] = np.clip(np.rint(color),0,255)
    return out


def snow_bank(a,kind):
    # De Sluis has baked grass coloration even on the wet lighting layer.
    out = a.copy()
    rgb = a[:,:,:3].astype('f4')
    y = (rgb[:,:,0]*.24 + rgb[:,:,1]*.63 + rgb[:,:,2]*.13)[:,:,None]
    if kind == 'light':
        neutral = y*[.91,.985,1.06]+[4,7,11]
        mix = np.clip((rgb[:,:,1]-rgb[:,:,2]-1)/9,0,1)[:,:,None]
        original = grade(a,kind,3,None,None)[:,:,:3]
        color = original*(1-mix)+neutral*mix
    else:
        snow = y*[.41,.4,.36]+[152,163,178]
        if kind == 'edge':
            mix = np.clip((rgb[:,:,1]-rgb[:,:,2]-1)/10,0,1)[:,:,None]
            road = rgb*[.62,.65,.68]+[53,59,64]
            color = road*(1-mix)+snow*mix
        else:
            color = snow
    out[:,:,:3] = np.clip(np.rint(color),0,255)
    return out


def prepare(game, weather, seasons, write, improved=False, expanded=False):
    start = time.perf_counter()
    folder = game/'Jobs/OEM5Z3'
    folder.mkdir(exist_ok=True)
    rows, seen = [], {}
    built = 0
    with ExitStack() as stack:
        layers.native(stack,codec.F)
        for key in (ALL if expanded else KEYS):
            for quality in ('maps_high','maps_low'):
                base = game/'Data'/quality/key
                kinds = set()
                for path in sorted(base.glob('*.fsp')):
                    stem = path.stem.lower()
                    kind = role(stem)
                    if expanded and (stem.startswith(('co_coulis01_a','co_coulis02_a',
                                                       'co_coulis03_a','co_coulis04_a'))
                                     or stem in ('co_heemstede','co_heg2','05coultotaal')):
                        kind='backdrop'
                    elif expanded and stem in ('co_berg01','co_berg02','co_berg03'):
                        kind='mountain'
                    if key=='zwolle' and path.stem.lower()=='bd_beton':
                        kind='indoor'
                    if not kind:
                        continue
                    kinds.add(kind)
                    raw = path.read_bytes()
                    flags = struct.unpack_from('<I',raw,12)[0]
                    source = sha256(raw).digest()
                    pixels = None
                    for s in range(4):
                        if (kind=='light' and s==1) or (kind in ('road','mountain') and s!=3):
                            continue
                        bank = improved and key!='real80' and s==3 and kind in ('light','edge')
                        version = b'5Z3a.1' if bank else (b'5Z5.2' if kind=='mountain' else b'5Z3.1')
                        token = sha256(version+kind.encode()+bytes([s])+source).hexdigest()
                        dst = folder/(token+'.fsp')
                        if token not in seen:
                            if not dst.exists() or dst.stat().st_size<21:
                                if pixels is None:
                                    w,h,fmt,data = codec.decode(path)
                                    pixels = np.frombuffer(data,'u1').reshape(h,w,4)
                                result = snow_bank(pixels,kind) if bank else grade(pixels,kind,s,weather,seasons)
                                write(dst,codec.encode(w,h,fmt,flags,result.tobytes()))
                                built += 1
                            seen[token] = dst.stat().st_size
                        rows.append(f'{s}\t{quality}/{key}/{path.name.lower()}\t{token}')
                required = {'light','indoor'} if key=='velodrome' else {'light','road'}
                if key=='kzs':
                    required.update(('leaves','soil'))
                elif key not in ('velodrome','zwolle'):
                    required.update(('leaves','grass'))
                if not required <= kinds:
                    raise ValueError((base,kinds))
    write(folder/'materials.tsv', ('\n'.join(rows)+'\n').encode('ascii'))
    stats = (len(rows),len(seen),built,sum(seen.values()),round(time.perf_counter()-start,3))
    logging.info('5Z3 routes=%d unique=%d built=%d bytes=%d elapsed=%.3fs',*stats)
    return stats
