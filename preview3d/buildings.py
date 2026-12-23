"""Parametric 5H.2 scenery. Original local FSP facades and procedural trims."""
from dataclasses import dataclass
from functools import lru_cache
import math
import numpy as np
import texture_index as index


@dataclass(frozen=True)
class Building:
    slug: str
    label: str
    path: str
    bounds: tuple
    # Source row boundaries from ground to roof, in top-down image coordinates.
    courses: tuple
    window: tuple
    brick: tuple

    @property
    def floors(self):
        return max(1,len(self.courses)-1)

    @lru_cache(maxsize=None)
    def pixels(self):
        w,h,_,rgba = index.decode((index.SOURCE/self.path).read_bytes())
        if self.slug=='evmc_light' and (w,h)==(256,128):
            return np.repeat(rgba.reshape(h,w,4),2,axis=0)
        if h!=256 or w not in (256,512):
            raise ValueError('Niezgodny rozmiar elewacji '+self.path)
        return rgba.reshape(h,w,4)

    @lru_cache(maxsize=None)
    def atlas(self):
        # Bilinear and mip-safe margins. Stored upside down for GL, like local FSPs.
        photo = self.pixels()[::-1]
        a = np.full((512,1024,4),255,dtype='u1')
        a[:,:576] = np.pad(photo,((16,240),(16,560-photo.shape[1]),(0,0)),mode='edge')
        rng = np.random.default_rng(815)
        y,x = np.indices((128,128))
        for i,col in enumerate((self.brick,(72,84,89),(143,143,134),(58,63,64),
                                (192,192,178),(170,75,38),(46,61,72),(98,106,109))):
            tex = np.full((128,128,3),col,dtype=float)
            noise = rng.normal(0,4,(128,128))
            if i==0:
                sx = x+10*(y//8%2)
                if self.slug=='club':
                    noise += np.where(x%12==0,-37,np.where(x%12==1,16,0))
                    noise += rng.normal(0,8,11)[x//12]
                else:
                    noise += rng.normal(0,8,(16,8))[y//8,sx//20]
                    noise[(y%8==0)|(sx%20==0)] = 29
                noise -= np.maximum(0,14-y)*1.6
            elif i==1:
                noise += np.take([0,-29,-38,37,8,0,0,0,0,0,0,0],x%12)
                noise[y%60==0] -= 18
            elif i==2:
                noise += rng.normal(0,6,(16,16)).repeat(8,0).repeat(8,1)
                noise -= np.maximum(0,y-76)*.85
            elif i==3:
                noise[(x%30==4)|(y%60==4)] -= 16
                noise[x%30==5] += 12
            elif i==6:
                noise += (62-y)*.34
                noise[(x%30<4)|(y%60<4)] = 93
            elif i==7:
                noise += np.take([-45,-26,20,5,0,0],y%6)
            else:
                noise += (64-y)*.2
            tile = np.clip(tex+noise[:,:,None],0,255).astype('u1')
            r,c = (i//3)*160,576+i%3*144
            a[r:r+144,c:c+144,:3] = np.pad(tile,((8,8),(8,8),(0,0)),mode='edge')
        return np.ascontiguousarray(a[::-1])


BUILDINGS = {m.slug:m for m in (
    Building('club','Klub · De Sluis','de_sluis/GE_kantineR.fsp',
             (12,9,5.9),(),(53,145,185,194),(98,64,53)),
    Building('school','Szkoła','de_sluis/GE_school_A.fsp',
             (12,8,10.2),(255,182,112,49),(102,126,251,174),(145,114,97)),
    Building('maas_a','Kamienica · Maas A','de_sluis/GE_zuidpl_maas_A_mbc.fsp',
             (12,9,12.4),(255,192,126,63,5),(21,128,78,174),(151,132,97)),
    Building('maas_b','Kamienica · Maas B','de_sluis/GE_zuidpl_maas_B_mbc.fsp',
             (12,9,12.4),(255,199,147,98,43),(11,103,76,138),(101,65,58)),
    Building('zuid','Apartamenty · Zuidplein','evmc/GE_flatzuidpl_16mx11m_A[h98n2xxxxxx.fsp',
             (16,10,11),(254,168,83,2),(43,91,143,144),(165,143,111)),
    Building('evmc_light','Jasny blok · EVMC','evmc/GE_flatzuidplein_16mx12m_C[h87n3xxxxxx.fsp',
             (16,10,12),(255,171,86,1),(12,102,75,159),(189,188,177)),
    Building('evmc_office','Biurowiec · EVMC','evmc/GE_zakenflat_12mx6m_A[h98n3xxxxxx.fsp',
             (12,8,6),(254,127,1),(79,42,148,88),(137,120,115))
)}


def tile(k):
    x,y = 588+144*(k%3),12+160*(k//3)
    return x,y,x+119,y+119


@lru_cache(maxsize=128)
def local(slug,width,depth,height,floors):
    m = BUILDINGS[slug]
    vertices = []
    def quad(rect,a,b,c,d):
        x,y,X,Y = rect
        uv = ((x,Y),(X,Y),(X,y),(x,y))
        for i,p in enumerate((a,b,c,d)):
            u,v = uv[i]
            vertices.append((*p,(u+.5)/1024,1-(v+.5)/512,0,0,0,0))

    def box(k,x,y,z,w,d,h):
        pts = [(x-w/2,y-d/2),(x+w/2,y-d/2),(x+w/2,y+d/2),(x-w/2,y+d/2)]
        base = [(*p,z) for p in pts]
        top = [(*p,z+h) for p in pts]
        for j in range(4):
            quad(tile(k),base[j-1],base[j],top[j],top[j-1])
        quad(tile(k),*top)
        quad(tile(k),*reversed(base))

    def photo(x,y,X,Y):
        return x+16,y+16,X+16,Y+16

    a,b = width/2,depth/2
    base = .18
    box(2,0,0,-.82,width+.09,depth+.09,1.)
    box(3,0,0,base,width+.03,depth+.03,.045)
    base += .045
    h = height-base
    if slug=='club':
        # The photo includes trees in the corners. Fit strips inside the arch.
        # Additional floors extend the straight side walls below the vault.
        rise = h if floors==1 else min(h*.6,5.7)
        extra = h-rise
        columns = max(3,2*int(width/10)+1)
        for sign in (-1,1):
            y,xside = sign*b,sign*a
            for i in range(floors-1):
                z = base+extra*i/(floors-1)
                Z = base+extra*(i+1)/(floors-1)
                for j in range(columns):
                    x,X = -a+width*j/columns,-a+width*(j+1)/columns
                    region = photo(147,114,366,239) if i==0 and j==columns//2 else photo(54,130,185,233)
                    quad(region,(x,y,z),(X,y,z),(X,y,Z),(x,y,Z))
                count = max(1,round(depth/4))
                for j in range(count):
                    p,q = -b+depth*j/count,-b+depth*(j+1)/count
                    quad(tile(0),(xside,p,z),(xside,q,z),(xside,q,Z),(xside,p,Z))
                    xw = xside+.02*sign
                    lo,hi = z+.38*(Z-z),z+.78*(Z-z)
                    p,q = p+(q-p)*.14,q-(q-p)*.14
                    quad(photo(*m.window),(xw,p,lo),(xw,q,lo),(xw,q,hi),(xw,p,hi))
                box(1,0,y,Z-.055,width+.1,.12,.11)
        def arch(t):
            return a*math.sin(t),base+extra+rise*math.cos(t)
        for i in range(16):
            t,T = (i-8)*math.pi/16,(i-7)*math.pi/16
            x,z = arch(t)
            X,Z = arch(T)
            quad(tile(1),(x,-b-.14,z),(x,b+.14,z),(X,b+.14,Z),(X,-b-.14,Z))
        # Horizontal strips sample only the arched portion, without the sky.
        for i in range(8):
            t,T = i*math.pi/16,(i+1)*math.pi/16
            x,z = arch(t)
            X,Z = arch(T)
            for sign in (-1,1):
                y = sign*b
                pts = [(-X,y,Z),(X,y,Z),(x,y,z),(-x,y,z)]
                for px,py,pz in pts:
                    u = 256+px/a*248
                    v = 242-(pz-base-extra)/rise*234
                    if extra:
                        # Continuous crop of the transom above the entrance.
                        u = 256+px/a*179
                        v = 145-(pz-base-extra)/rise*130
                    vertices.append((px,py,pz,(16.5+u)/1024,1-(16.5+v)/512,0,0,0,0))
        box(5,0,-b-.04,base-.035,width,.10,.045)
    else:
        step = h/floors
        bays = max(1,round(width/m.bounds[0]))
        span = width/bays
        side_bays = max(1,round(depth/5))
        side = depth/side_bays
        pw = m.pixels().shape[1]
        for i in range(floors):
            z,Z = base+i*step,base+(i+1)*step
            # Preserve the door band once. Repeat middle floors, cap with the top row.
            level = 0 if i==0 else m.floors-1 if i==floors-1 else 1+(i-1)%max(1,m.floors-2)
            band = photo(1,m.courses[level+1],pw-2,m.courses[level])
            for j in range(bays):
                x,X = -a+span*j,-a+span*(j+1)
                quad(band,(x,-b,z),(X,-b,z),(X,-b,Z),(x,-b,Z))
                back = band if i else photo(1,m.courses[2],pw-2,m.courses[1])
                quad(back,(X,b,z),(x,b,z),(x,b,Z),(X,b,Z))
                if i==0 and slug in ('maas_a','maas_b'):
                    box(1,x+span/2,-b-.41,z+step*.83,span*.38,.86,.12)
                    box(2,x+span/2,-b-.35,.015,span*.4,.76,.19)
            for sign in (-1,1):
                x = sign*a
                for j in range(side_bays):
                    y,Y = -b+side*j,-b+side*(j+1)
                    quad(tile(0),(x,y,z),(x,Y,z),(x,Y,Z),(x,y,Z))
                    xw = x+.018*sign
                    p,q = y+side*.21,Y-side*.21
                    lo,hi = z+step*.28,z+step*.81
                    quad(photo(*m.window),(xw,p,lo),(xw,q,lo),(xw,q,hi),(xw,p,hi))
                    box(4,x+.05*sign,(p+q)/2,lo-.07,.16,q-p+.14,.08)
            if not i and slug.startswith('evmc_'):
                # Recessed glass entrance, canopy and step on the main facade.
                box(3,0,-b-.055,base,2.4,.15,2.18)
                for x in (-.51,.51):
                    quad(photo(*m.window),(x-.47,-b-.14,base+.1),(x+.47,-b-.14,base+.1),
                         (x+.47,-b-.14,base+2.03),(x-.47,-b-.14,base+2.03))
                box(1,0,-b-.63,base+2.12,3.2,1.35,.14)
                box(2,0,-b-.47,.01,3.,1.,.22)
            if i and slug in ('zuid','school','evmc_light'):
                box(4,0,0,z-.045,width+.12,depth+.12,.09)
        for x in (-a,a):
            for y in (-b,b):
                box(1,x,y,base,.105,.105,h)
        # Recessed membrane, raised parapet and service housing.
        box(3,0,0,height-.15,width+.17,depth+.17,.15)
        for sign in (-1,1):
            box(4,0,sign*b,height,width+.18,.14,.18)
            box(4,sign*a,0,height,.14,depth-.14,.18)
        if slug!='school':
            box(7,-.34*a,.25*b,height,1.8,1.15,.66)
            box(1,-.34*a,.25*b,height+.66,1.89,1.25,.08)
        else:
            box(1,0,0,height,width*.76,depth*.43,.24)
            box(6,0,0,height+.24,width*.74,depth*.39,.06)
    data = np.asarray(vertices,dtype='f4').reshape(-1,4,9)[:,[0,1,2,0,2,3]].reshape(-1,9)
    # Omit the two collapsed triangles at the apex.
    t = data.reshape(-1,3,9)
    edges = t[:,1:,:3]-t[:,:1,:3]
    return t[np.linalg.norm(np.cross(edges[:,0],edges[:,1]),axis=1)>1e-7].reshape(-1,9)
