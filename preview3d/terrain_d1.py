"""5S.2D.1 compact dual-UV test export. Writes a fresh staging directory only."""
import argparse
import json
from pathlib import Path
import struct
from time import perf_counter

import numpy as np
import terrain_lab_5s2d as lab
from bsr_crypto import BSR_XOR_KEY
import check_game_package

E = lab.E


def reduce2(rgb):
    h,w,_ = rgb.shape
    return rgb.reshape(h//2,2,w//2,2,3).mean(axis=(1,3),dtype='f4')


def encode(rgb,low):
    h,w,_ = rgb.shape
    if low:
        r,g,b = (np.rint(rgb*np.array([31,63,31],dtype='f4')/255).astype('<u2')).transpose(2,0,1)
        raw = ((r<<11)|(g<<5)|b).astype('<u2').tobytes()
        fmt = 2
    else:
        raw = np.rint(rgb[:,:,::-1]).astype('u1').tobytes()
        fmt = 7
    stride = E.FSP.FMT_BPP[fmt]
    packets = E.atlas_packets(raw,stride)
    if E.FSP._rle_decode(packets,stride,w*h)!=raw:
        raise ValueError('FSP RLE verification')
    data = np.frombuffer(packets,'u1')
    key = np.frombuffer(BSR_XOR_KEY,'u1')
    end = len(data)//len(key)*len(key)
    data[:end].reshape(-1,len(key))[:] ^= key
    data[end:] ^= key[:len(data)-end]
    return struct.pack('<5I',w,h,fmt,1,len(data))+packets


def write_pair(out,stem,image,sharpen):
    if image.shape!=(2048,2048,4) or image[:,:,3].min()!=255:
        raise ValueError('Expected opaque 2048² atlas')
    high = reduce2(image[:,:,:3])
    low = reduce2(high)
    # The five-pixel source guard and four-pixel cell alignment prevent
    # averaging one UV island into its neighbour at either output size.
    if sharpen:
        pad = np.pad(high,((1,1),(1,1),(0,0)),mode='edge')
        blur = (pad[2:,1:-1]+pad[:-2,1:-1]+pad[1:-1,2:]+pad[1:-1,:-2])*.25
        high = np.clip(high+np.clip((high-blur)*.32,-7,7),0,255)
    for level,pixels,is_low in [('Maps_high',high,False),('Maps_low',low,True)]:
        file = out/level/'real80'/(stem+'.fsp')
        file.parent.mkdir(exist_ok=True,parents=True)
        file.write_bytes(encode(pixels,is_low))


class Compact(lab.TerrainPass):
    aligned = True

    def __init__(self,winter):
        self.winter = winter

    def grain_texture(self,grain):
        if self.winter:
            # Fine snow without the high contrast clumps of the turf texture.
            rng = np.random.default_rng(501)
            noise = rng.normal(0,1,grain.shape)
            return np.clip(np.rint(248+2.7*noise+1.3*grain),232,255).astype('u1')
        # Preserve blade detail while suppressing large repeating dark patches.
        blur = sum(np.roll(grain,d,axis=a) for a in (0,1) for d in (-4,4))*.25
        return np.clip(np.rint(239+10*(grain-.55*blur)),207,255).astype('u1')

    def write_strip(self,out,stem,image):
        write_pair(out,stem,image,True)

    def write_mask(self,out,stem,image):
        write_pair(out,stem,image,not self.winter)

    def info(self):
        return dict(super().info(),version='5S.2D.1',winter=self.winter,
                    high='1024 RGB888',low='512 RGB565')


def build(out,summer=False):
    name = 'Oval_01'
    source = next(p for n,p,r in E.route.catalogue() if n==name)
    env = E.environment.Settings(E.route.paths(source,name)[1]).value
    if summer:
        env = E.environment.apply_structured(env,season='Lato',daytime='Dzień',
                                             weather_name='Słonecznie (Sunny)')
    start = perf_counter()
    report = E.build(name,out,env,terrain_pass=Compact(env.is_winter))
    mid = perf_counter()
    check_game_package.check(out,env)
    files = report['assets']['files']
    sizes = {k:(out/k).stat().st_size for k in files}
    stats = dict(build=round(mid-start,3),validation=round(perf_counter()-mid,3),
                 unique=sum({files[k]:v for k,v in sizes.items()}.values()),
                 logical=sum(sizes.values()),links=report['assets']['linked'])
    print(stats)
    return stats


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('out',type=Path)
    parser.add_argument('--summer',action='store_true')
    args = parser.parse_args()
    stats = build(args.out,args.summer)
    args.out.with_suffix('.stats.json').write_text(json.dumps(stats,indent=2),'utf8')
