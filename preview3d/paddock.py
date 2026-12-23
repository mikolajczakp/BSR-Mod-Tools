"""Original static low-poly assets. Coordinates in metres, local front faces -Y."""
from dataclasses import dataclass, field
from functools import lru_cache
import math
import numpy as np

MATERIAL = 'bsr5e_atlas'
STEM = 'bsr5e_paddock_512_v1'
TITLE = 'Padok 5E'
# RGB tiles, 64 px each, arranged bottom-up for the game and GL.
PALETTE = [
    (28,43,57),(220,229,224),(224,71,39),(23,134,144),
    (156,162,154),(78,98,108),(245,178,42),(35,40,47),
    (230,89,37),(31,137,148),(174,195,193),(44,75,94),
    (206,214,209),(37,47,57),(229,217,189),(55,68,76),
    (22,66,79),(222,68,35),(36,57,71),(207,213,206),
    (178,55,30),(25,99,110),(220,222,215),(238,165,33)
]
NAVY, WHITE, ORANGE, TEAL, STONE, METAL, GOLD, RUBBER = range(8)
RIB, PANEL, SHUTTER, GLASS, HAZARD, TREAD, PLANK, ROOF = range(8,16)
PIT, NUMBER, RACE, SPEED, CARGO, ENTRY, BSR, WARN = range(16,24)
FONT = {
    '0':'6999996','1':'2622227','2':'e11e88f','3':'e11611e','5':'f88e11e',
    '7':'f112244','A':'699f999','B':'e99e99e','C':'7888887','D':'e99999e',
    'E':'f88e88f','G':'788b997','I':'7222227','L':'888888f','N':'9dddbb9',
    'O':'6999996','P':'e99e888','R':'e99ea99','S':'788611e','T':'f222222',
    'X':'9996999',' ':'0000000'
}


def finish(k,base,x,y):
    """Local material details. Retain the original UV rectangles and 512 px budget."""
    edge = np.minimum.reduce([x-4,59-x,y-4,59-y])
    rng = np.random.default_rng(1081+k)
    if k in (RIB,PANEL,ROOF,SHUTTER):
        pitch = 4 if k==RIB else 7
        if k!=SHUTTER:
            base[:] = PALETTE[k]
            base += np.take([-44,-14,24,7,3,0,0],(x-4)%pitch)[:,:,None]
        base += (np.minimum(0,y-16)*1.6)[:,:,None]
        base[edge==0] *= .55
        base[edge==1] += 14
        if k==SHUTTER:
            base[7:10,26:38] = PALETTE[NAVY]
            base[9,28:36] = PALETTE[METAL]
        else:
            for row in (7,55):
                base[row,7:59:pitch] = (48,56,60)
                base[row+1,7:59:pitch] += 42
        if k==RIB:
            for start in (8,21,49):
                length = rng.integers(3,14)
                base[56-length:56,start] = (128,63,40)
    elif k==STONE:
        base += (rng.normal(0,7,(8,8,1)).repeat(8,0).repeat(8,1))
        base -= np.maximum(0,13-y)[:,:,None]*3
        base[rng.random(x.shape)<.055] *= .66
        base[edge==0] -= 18
    elif k in (HAZARD,WARN):
        base[edge<3] = PALETTE[NAVY]
        base[edge==3] = PALETTE[WHITE]
        base[rng.random(x.shape)<.02] = PALETTE[STONE]
    elif k==TREAD:
        base[:] = (44,48,51)
        groove = (x+abs(y-32)//3)%14
        base[(groove<3)|(y%14<3)] = (14,16,19)
        base[groove==3] += 13
        base[(y<9)|(y>54)] *= .6
    elif k==RUBBER:
        base[(y==10)|(y==48)] += 14
    elif k==GLASS:
        base += np.where(y<28,-18,14)[:,:,None]
        base[edge<=1] = PALETTE[NAVY]
        base[edge==2] = PALETTE[METAL]
    elif k in (CARGO,NUMBER,RACE,PIT,SPEED,ENTRY,BSR):
        base[edge<2] = PALETTE[NAVY]
        base[edge==2] = PALETTE[WHITE]
        if k==CARGO:
            base[7:10,10:54] = PALETTE[WHITE]
            base[7:10,10:54:3] = PALETTE[NAVY]
    elif k in (NAVY,TEAL,WHITE,ORANGE,METAL):
        base += ((y-32)*.32)[:,:,None]
        base[edge==0] *= .75


@lru_cache(maxsize=3)
def atlas(enhanced=True):
    buf = np.zeros((512,512,4),dtype='u1')
    buf[:,:,3] = 255
    y,x = np.indices((64,64))
    rng = np.random.default_rng(515)
    for k,color in enumerate(PALETTE):
        base = np.full((64,64,3),color,dtype=float)
        if k in (RIB,PANEL,ROOF):
            base += np.take([0,5,14,-38,-24,-8,0,0],x%8)[:,:,None]
        elif k==SHUTTER:
            base += np.take([-45,14,4,0,0,0],y%6)[:,:,None]
        elif k==GLASS:
            base += (.9*y-.38*x)[:,:,None]
            base[(x+y)%48<5] += 18
            base[(x%16<2)|(y%32<2)] = PALETTE[NAVY]
        elif k in (HAZARD,WARN):
            base[(x+y//2)%20<10] = PALETTE[ORANGE if k==HAZARD else NAVY]
        elif k==TREAD:
            base[(x+abs(y-32)//3)%8<2] -= 18
            base[y%16==0] -= 12
        elif k==PLANK:
            base[y%12<1] -= 56
        if k in (PIT,NUMBER,RACE,SPEED,CARGO,ENTRY,BSR):
            label = {PIT:'PIT',NUMBER:'07',RACE:'RACE',SPEED:'01',CARGO:'BOX',ENTRY:'IN',BSR:'BSR'}[k]
            ink = PALETTE[NAVY if k in (BSR,SPEED) else WHITE]
            scale = min(7,56//(len(label)*5-1))
            for i,ch in enumerate(label):
                for j,row in enumerate(FONT[ch]):
                    for b in range(4):
                        if int(row,16)&(8>>b):
                            xx = (64-(5*len(label)-1)*scale)//2+(5*i+b)*scale
                            yy = (64-7*scale)//2+(6-j)*scale
                            base[yy:yy+scale,xx:xx+scale] = ink
        if enhanced:
            finish(k,base,x,y)
        base += rng.normal(0,6 if k==STONE else 2,(64,64,1))
        # Mip-safe borders.
        tile = np.pad(base[3:61,3:61],((3,3),(3,3),(0,0)),mode='edge')
        a,b = 64*(k//8),64*(k%8)
        buf[a:a+64,b:b+64,:3] = tile.clip(0,255).astype('u1')
    return 512,512,buf.tobytes(),STEM+('.fsp' if enhanced else '_original.fsp')


@dataclass
class Model:
    slug: str
    label: str
    origin: tuple
    # local collision footprint and height
    bounds: tuple
    pos: list = field(default_factory=list)
    uv: list = field(default_factory=list)
    normals: list = field(default_factory=list)
    tris: list = field(default_factory=list)

    def quad(self,k,a,b,c,d):
        p = np.array([a,b,c,d],float)
        normal = np.cross(p[1]-p[0],p[2]-p[0])
        normal /= np.linalg.norm(normal)
        i = len(self.pos)
        self.pos.extend(map(tuple,p))
        self.normals.extend([tuple(normal)]*4)
        u,v = (k%8)*64+4,(k//8)*64+4
        self.uv.extend([((u+x)/512,(v+y)/512) for x,y in [(0,0),(56,0),(56,56),(0,56)]])
        self.tris.extend([(i,i+1,i+2),(i,i+2,i+3)])

    def box(self,k,x,y,z,w,d,h):
        a,b,l,r = x-w/2,x+w/2,y-d/2,y+d/2
        corners = [(a,l),(b,l),(b,r),(a,r)]
        bot = [(u,v,z) for u,v in corners]
        top = [(u,v,z+h) for u,v in corners]
        for j in range(4):
            self.quad(k,bot[j-1],bot[j],top[j],top[j-1])
        self.quad(k,*top)
        self.quad(k,*reversed(bot))

    def panel(self,k,x,y,z,w,h):
        self.quad(k,(x-w/2,y,z),(x+w/2,y,z),(x+w/2,y,z+h),(x-w/2,y,z+h))

    def placed(self):
        return np.asarray(self.pos)+self.origin

    def preview(self):
        data = np.zeros((len(self.pos),9),dtype='f4')
        data[:,:3],data[:,3:5] = self.placed(),self.uv
        return data[np.asarray(self.tris)].reshape(-1,9)


def barrier():
    m = Model('barrier','Bariera betonowa',(-4.,5.,0.),(3.2,.62,.86))
    profile = [(-.31,0),(-.31,.16),(-.12,.48),(-.09,.86),(.09,.86),(.12,.48),(.31,.16),(.31,0)]
    for (a,b),(c,d) in zip(profile,profile[1:]+profile[:1]):
        m.quad(STONE,(-1.6,a,b),(1.6,a,b),(1.6,c,d),(-1.6,c,d))
    for sign in (-1,1):
        for i in range(3):
            pts = [(sign*1.6,*profile[j]) for j in (i,7-i,6-i,i+1)]
            m.quad(STONE,*(pts if sign>0 else pts[::-1]))
    for x in (-1.,0.,1.):
        m.quad(HAZARD,(x-.46,-.126,.49),(x+.46,-.126,.49),
               (x+.46,-.099,.81),(x-.46,-.099,.81))
    return m


def container():
    m = Model('container','Kontener transportowy',(9.,8.,0.),(6.1,2.44,2.58))
    m.box(RIB,0,0,.06,6,2.36,2.44)
    for z in (0,2.44):
        m.box(ORANGE,0,0,z,6.1,2.44,.14)
    for x in (-2.97,2.97):
        for y in (-1.15,1.15):
            m.box(ORANGE,x,y,.13,.16,.14,2.31)
    for y in (-.55,.55):
        m.box(RIB,3.015,y,.17,.04,1.04,2.24)
        m.box(WHITE,3.05,y,.22,.035,.045,2.11)
    m.panel(CARGO,-1.62,-1.19,1.18,2.02,.92)
    m.panel(WARN,2.17,-1.19,.25,1.12,.25)
    return m


def garage():
    m = Model('garage','Garaż serwisowy',(0.,9.,0.),(8.2,4.6,3.72))
    m.box(PANEL,0,0,0,8.2,4.6,3.35)
    m.box(NAVY,0,0,0,8.24,4.64,.25)
    for x in (-2.25,.84):
        m.box(NAVY,x,-2.36,0,2.94,.1,2.87)
        m.panel(SHUTTER,x,-2.425,.04,2.69,2.64)
        m.panel(GLASS,x,-2.44,1.65,2.64,.55)
        m.panel(GOLD,x,-2.44,.09,2.7,.1)
    m.box(NAVY,3.15,-2.36,0,1.08,.12,2.46)
    m.panel(GLASS,3.15,-2.43,1.15,.84,1.06)
    m.box(ROOF,0,-.4,3.46,8.8,5.75,.26)
    m.box(WHITE,0,-3.22,2.95,8.8,.14,.6)
    m.panel(PIT,-2.55,-3.31,2.97,1.95,.56)
    m.panel(NUMBER,-.76,-3.31,2.97,1.12,.56)
    m.panel(BSR,2.7,-3.31,2.97,2.,.56)
    m.box(ORANGE,0,-3.25,2.89,8.8,.16,.09)
    return m


def stand():
    m = Model('stand','Trybuna',(-10.,9.,0.),(9.2,4.2,3.2))
    for i in range(5):
        y = -1.65+.78*i
        z = .44+i*.46
        m.box(METAL,0,y,0,9.2,.78,z)
        for x in (-2.43,2.43):
            m.box(TEAL if i%2 else WHITE,x,y,z,4.05,.44,.17)
            m.box(NAVY,x,y+.24,z,4.05,.075,.39)
    for x in (-4.47,4.47):
        for y in (-1.9,1.9):
            m.box(NAVY,x,y,0,.13,.13,4.8)
        m.box(WHITE,x,0,3.26,.09,3.93,.085)
    m.box(ROOF,0,0,4.7,9.85,4.9,.2)
    m.box(TEAL,0,-2.4,4.25,9.85,.13,.6)
    m.panel(RACE,0,-2.48,4.26,2.65,.58)
    m.box(GOLD,0,-2.41,4.19,9.85,.15,.07)
    m.box(NAVY,0,1.93,2.65,9.1,.13,1.05)
    return m


def tyres():
    m = Model('tyres','Stos opon',(4.76,5.,0.),(1.,1.,1.05))
    for j in range(3):
        z = .35*j
        def p(i,r,h):
            a = i*math.tau/12 + j*.09
            return r*math.cos(a),r*math.sin(a),z+h
        for i in range(12):
            m.quad(TREAD,p(i,.5,.02),p(i+1,.5,.02),p(i+1,.5,.3),p(i,.5,.3))
            m.quad(RUBBER,p(i,.5,.3),p(i+1,.5,.3),p(i+1,.44,.35),p(i,.44,.35))
            m.quad(RUBBER,p(i,.44,.35),p(i+1,.44,.35),p(i+1,.23,.35),p(i,.23,.35))
            m.quad(NAVY,p(i,.23,.35),p(i+1,.23,.35),p(i+1,.23,0),p(i,.23,0))
            m.quad(RUBBER,p(i,.23,0),p(i+1,.23,0),p(i+1,.5,.02),p(i,.5,.02))
    return m


@lru_cache(maxsize=1)
def models():
    return (garage(),stand(),container(),barrier(),tyres())


def layout():
    import bsr_track_gen as T
    return T.Layout('bsr5e_padok',[(21,0),(42,0),(42,40),(-42,40),(-42,0),(-21,0)],
                    walls=False,curbs=True,mountains=0,decor=dict.fromkeys(T.DECOR_DEFAULT,0))


def populate(pack):
    pack.images[MATERIAL] = atlas()
    pack.groups['custom',MATERIAL] = np.concatenate([m.preview() for m in models()])
    pack.counts['custom'] = len(models())


def aim(cam,model=None):
    cam.top = cam.fly = False
    cam.pitch = -.32
    cam.yaw = -.32
    if model is None:
        cam.target = np.array([-1.,8.,1.55])
        cam.distance = 23.
    else:
        cam.target = np.array(model.origin)+[0,0,max(p[2] for p in model.pos)*.47]
        cam.distance = 1.18*max(model.bounds)+.45
        cam.pitch = -.43
        cam.yaw = -.55
