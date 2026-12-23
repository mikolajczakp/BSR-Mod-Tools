"""World V2 player grip map, one tagged triangle per driving or ground face."""
import struct
import numpy as np
from environment import GRIP,GRIP_PRESETS

FILE = 'world_grip.bin'
DUST = 'world_dust.bin'
DUST_PCT = 'world_dust_pct.txt'
AI_DUST_PCT = 'world_ai_dust_pct.txt'

WHEELS = 'world_wheels.txt'

def wheel_effects(env):
    mode = env.wheels
    season = 'Zima' if env.is_winter else 'Jesień' if env.is_autumn else 'Wiosna' if env.is_spring else 'Lato'
    if mode=='auto':
        from environment import weathers_for
        grip = tuple(getattr(env,key) for key in GRIP)
        w_cfg = weathers_for(season).get(getattr(env,'weather_name',''),{})
        if season=='Zima' or grip in (GRIP_PRESETS['Śnieg'],GRIP_PRESETS['Lód']):
            mode = 'snow'
        elif grip==GRIP_PRESETS['Mokro'] or w_cfg.get('wet'):
            mode = 'wet'
        elif season=='Jesień':
            mode = 'autumn'
        elif season=='Wiosna':
            mode = 'spring'
    return (mode+'\n').encode('ascii') if mode in ('wet','snow','autumn','spring') else None


def dust_map(world,env):
    """Two layers per cell. 0 grass, 1 sand, 2 soil, 3 other paint or water."""
    paint = getattr(world,'paint',None)
    if paint is None:
        return None
    def layer(mask):
        sand,earth,gravel,slab = mask.transpose(2,0,1)
        cover = np.maximum(sand,earth)
        strong = (cover>=100)&(cover>gravel)&(cover>slab)&(paint.water[:,:,0]<=46)
        blocked = (np.maximum(gravel,slab)>=100)|(paint.water[:,:,0]>46)
        return np.where(strong,np.where(sand>earth,1,2),np.where(blocked,3,0)).astype('u1')
    pixels = layer(paint.mask) | (layer(paint.verge)<<2)
    if not pixels.any():
        return None
    h,w = pixels.shape
    flags = (world.data[:,0,3]==1).astype('u1')
    return (struct.pack('<8sIIfffI',b'BSRDUST1',w,h,*paint.origin,paint.step,len(flags))
            +flags.tobytes()+pixels.tobytes())


def values(env):
    return {k:getattr(env,k) for k in GRIP} if env.physics else {}


def encode(world,env):
    if not env.physics:
        return None
    return fx_map(world,tuple(values(env).values()))


def fx_map(world,percentages=(100,)*5):
    n = len(world.data)
    if not 0<n<=250000:
        raise ValueError('Mapa przyczepności wymaga 1–250000 trójkątów.')
    result = np.empty(n,dtype=[('xyz','<f4',(3,3)),('kind','u1')])
    result['xyz'] = world.data[:,:,:3]
    kinds = world.data[:,0,3]
    result['kind'] = np.select([kinds==0,kinds==.25,kinds==.375,kinds==.125],[0,1,2,3],4)
    if not np.isfinite(result['xyz']).all() or np.any(abs(result['xyz'])>100000):
        raise ValueError('Pozycja poza zakresem mapy przyczepności.')
    return struct.pack('<8s5B3xI',b'BSRGRIP1',*percentages,n)+result.tobytes()
