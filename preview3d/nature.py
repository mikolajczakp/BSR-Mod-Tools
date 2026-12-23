"""Low-poly waterside and forest props. Deterministic local geometry in metres."""
from functools import lru_cache
import math
import numpy as np

MODELS = {
    'granite':('Głaz granitowy',(2.6,2.1,1.6)),
    'mossrock':('Kamień z mchem',(1.7,1.5,.9)),
    'outcrop':('Wychodnia skalna',(4.8,3.8,3.1)),
    'pebbles':('Otoczaki · brzeg',(2.5,1.6,.38)),
    'reeds':('Pałka wodna',(1.6,1.6,1.85)),
    'meadow':('Kępa trawy',(1.3,1.3,.59)),
    'flowers':('Łąka · stokrotki',(1.6,1.6,.68)),
    'log':('Powalony pień',(3.6,.7,.74)),
    'stump':('Pniak',(1.,1.,.82))}


@lru_cache(maxsize=1)
def texture():
    rng = np.random.default_rng(42)
    colors = [(139,139,136),(97,111,58),(160,143,122),(103,72,48),
              (170,143,98),(98,130,44),(167,172,78),(90,54,30),
              (241,237,204),(247,183,36),(92,101,110),(56,93,35)]
    atlas = np.full((384,512,4),255,'u1')
    y,x = np.indices((128,128))
    for i,c in enumerate(colors):
        dust = rng.normal(0,7,(128,128))
        if i in (0,1,2,10):
            for step in (3,8,19):
                dust += rng.normal(0,9,(128//step+1,128//step+1))[y//step,x//step]
        elif i==3:
            dust += 17*np.sin(.85*x+np.sin(.08*y))+10*np.cos(.37*x)
        elif i==4:
            dust += 20*np.sin(.81*np.hypot(x-64,y-64))
        else:
            dust += (y-64)*.42
        a,b = i//4*128,i%4*128
        atlas[a:a+128,b:b+128,:3] = np.clip(np.array(c)+dust[:,:,None],0,255)
    return 512,384,atlas.tobytes(),'wild'


def parts(slug):
    rng = np.random.default_rng(217+list(MODELS).index(slug))
    verts = []
    def face(tile,*points):
        for i in ((0,1,2) if len(points)==3 else (0,1,2,0,2,3)):
            u,v = ((0,0),(1,0),(1,1),(0,1))[i]
            verts.append((*points[i],(tile%4*128+7+114*u)/512,
                          (tile//4*128+7+114*v)/384,0,0,0,0))
    def stone(x,y,w,d,h,tile,n=8):
        last = None
        for z,r in [(-.26,.79),(.28,1.),(.86,.66)]:
            ring = []
            for i in range(n):
                a = math.tau*i/n+rng.uniform(-.14,.14)
                k = r*rng.uniform(.78,1.1)
                ring.append((x+w*(math.cos(a)*k+.09*z),y+d*math.sin(a)*k,h*(z+rng.uniform(-.09,.09))))
            if last:
                for i in range(n):
                    face(0 if tile==1 else tile,last[i-1],last[i],ring[i],ring[i-1])
            last = ring
        for i in range(n):
            face(tile,ring[i-1],ring[i],(x,y,h))
    def stick(x,y,z,r,h,tile,cap,n=8):
        def place(a,b,c):
            return (c,b,a) if slug=='log' else (a,b,c)
        for i in range(n):
            a,b = math.tau*i/n,math.tau*(i+1)/n
            def at(t,q):
                return place(x+math.cos(t)*r,y+math.sin(t)*r,z+q)
            face(tile,at(a,0),at(b,0),at(b,h),at(a,h))
            for q in (0,h):
                face(cap,at(a,q),at(b,q),place(x,y,z+q))
    if slug=='granite':
        stone(0,0,1.3,1.05,1.6,0)
    elif slug=='mossrock':
        stone(0,0,.85,.75,.9,1)
    elif slug=='outcrop':
        for x,y,h in [(0,0,3.1),(-1.24,.23,1.68),(.84,.72,2.2),(.86,-.7,1.)]:
            stone(x,y,1.19,1.04,h,10)
    elif slug=='pebbles':
        for i in range(12):
            r = rng.uniform(.14,.32)
            stone(rng.uniform(-1,1),rng.uniform(-.52,.52),r,r*.76,r*1.14,(0,2,10)[i%3],5)
    elif slug=='log':
        stick(.25,0,-1.8,.33,3.6,3,4,10)
    elif slug=='stump':
        stick(0,0,-.17,.43,.99,3,4,10)
    else:
        reed = slug=='reeds'
        for i in range(65):
            a = math.tau*i*.618
            r = rng.uniform(.03,.51)
            x,y = math.cos(a)*r,math.sin(a)*r
            h = rng.uniform(.73,1.45) if reed else rng.uniform(.27,.59)
            dx,dy = math.cos(a)*.045,math.sin(a)*.045
            face((5,11,6)[i%3],(x-dy,y+dx,-.1),(x+dy,y-dx,-.1),(x+dx*6,y+dy*6,h))
            if i<9 and reed:
                stick(x,y,-.13,.014,h+.28,5,5,4)
                stick(x,y,h+.12,.045,.29,7,7,5)
            if i<20 and slug=='flowers':
                stick(x,y,-.07,.009,h+.12,5,5,3)
                for j in range(6):
                    t = j*math.pi/3
                    u,v = .073*math.cos(t),.073*math.sin(t)
                    face(8,(x,y,h+.04),(x+u-v*.46,y+v+u*.46,h+.08),(x+u+v*.46,y+v-u*.46,h+.08))
                face(9,(x-.032,y-.032,h+.066),(x+.032,y-.032,h+.066),(x+.032,y+.032,h+.066),(x-.032,y+.032,h+.066))
    return [('wild',np.asarray(verts,dtype='f4'))]


def shoreline(world,existing):
    """Find wet/dry transitions on visible ground, including high islands."""
    import placements as P
    import scenery
    paint = world.paint
    if not paint or paint.level is None or not paint.water.any():
        return ()
    ground = scenery.ground_sampler(world.data[world.data[:,0,3]==2,:,:3])
    step = max(1,round(.65/paint.step))
    water = paint.water[::step,::step,0]>46
    wet = np.zeros_like(water)
    def coord(row,col):
        return paint.origin+paint.step*(np.array([col,row])*step+.5)
    for row,col in np.argwhere(water):
        z = ground(*coord(row,col))
        wet[row,col] = z is not None and z<paint.level
    coast = np.zeros_like(wet)
    coast[1:] |= wet[1:]!=wet[:-1]
    coast[:,1:] |= wet[:,1:]!=wet[:,:-1]
    rng = np.random.default_rng(576)
    candidates = np.argwhere(coast)
    rng.shuffle(candidates)
    used = []
    for item in existing:
        width = item.span or item.width or P.MODELS[item.model].bounds[0]
        used.append((item.x,item.y,.5*max(width,item.depth or 0)*item.scale))
    items = []
    for row,col in candidates:
        x,y = coord(row,col)
        if any(math.hypot(x-u,y-v)<r+.89 for u,v,r in used):
            continue
        z = ground(x,y)
        if z is None or abs(z-paint.level)>.44:
            continue
        if any(h is None or abs(h-z)>.36 for h in
               (ground(x+dx,y+dy) for dx,dy in ((.5,0),(-.5,0),(0,.5),(0,-.5)))):
            continue
        keys = ('reeds','reeds','mossrock') if wet[row,col] else ('mossrock','meadow','flowers','pebbles')
        slug = keys[int(rng.integers(len(keys)))]
        items.append(P.Item(slug,float(x),float(y),float(z),float(rng.uniform(0,360)),float(rng.uniform(.72,1.12))))
        used.append((x,y,1.1))
    return tuple(items)
