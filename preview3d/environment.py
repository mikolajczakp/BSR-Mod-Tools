"""5R.B unified Seasons, Landscapes, Daytimes, Weather and Sky system."""
from dataclasses import dataclass,asdict,replace
import json
import math
import numpy as np
import moderngl as gl
import texture_index as index
from winter import SNOW

SEASONS = ('Wiosna','Lato','Jesień','Zima')

# 4 backdrop landscape motifs (boundary trees + distant mountains)
LANDSCAPES = {
    'Górska kotlina':dict(forest=True,mountains=True,distance=24,height=0),
    'Gęsty las':dict(forest=True,mountains=False,distance=10,height=2),
    'Park klubowy':dict(forest=True,mountains=False,distance=14,height=-1),
    'Otwarta dolina':dict(forest=False,mountains=True,distance=58,height=-3),
}

LANDSCAPE_WOODS = {
    'Park klubowy':[
        'de_sluis/CO_heemstede.fsp',
        'mach/CO_heg2.fsp',
        'de_sluis/CO_heemstede.fsp',
        'mach/CO_heg2.fsp',
    ],
}
DEFAULT_WOODS = [f'baanbreker/CO_coulis0{i}_A[h98a1xxxxxx.fsp' for i in range(1,4)] + [
    'baanbreker/CO_coulis04_A[h78a1xxxxxx.fsp'
]
MOUNTAIN_STRIPS = [f'KZS/CO_berg0{i}.fsp' for i in range(1,4)]
PANORAMAS = DEFAULT_WOODS[:3] + ['de_sluis/CO_heemstede.fsp'] + MOUNTAIN_STRIPS

# 2 times of day (no manual sun sliders needed)
DAYTIMES = {
    'Dzień':dict(azimuth=318,elevation=43,base_power=100),
    'Wieczór':dict(azimuth=285,elevation=15,base_power=86),
}

SKIES = {
    'O':'Błękit klasyczny',
    'T':'Pogodne niebo',
    'G':'Letni dzień',
    'N':'Lekkie obłoki',
    'D':'Jasne zimowe chmury',
    'D1':'Kłębiaste chmury',
    'C2':'Szare niebo (deszcz)',
    'E6':'Ołowiane chmury',
    'A':'Zachmurzenie',
    'A3':'Ciężkie chmury wieczorne',
    'I':'Mleczna mgła',
    'I2':'Gęsta mgła wieczorna',
    'E2B2':'Front burzowy',
    'E2B':'Ciemny front burzowy',
    'E1':'Złoty zmierzch',
    'B':'Zachód słońca',
    'P2':'Różowy zmierzch',
    'P3':'Chłodny wieczór',
}

# Shared weather list for Spring / Summer / Autumn (5 BSR stock weathers + extra presets)
WEATHER_COMMON = {
    'Słonecznie (Sunny)':dict(day_sky='T',eve_sky='E1',fog=8,clouds=0,power_pct=115,wet=False),
    'Lekkie obłoki':dict(day_sky='N',eve_sky='P2',fog=15,clouds=10,power_pct=102,wet=False),
    'Pochmurno (Cloudy)':dict(day_sky='E6',eve_sky='A',fog=36,clouds=48,power_pct=62,wet=False),
    'Zachód słońca (Sunset)':dict(day_sky='B',eve_sky='B',fog=26,clouds=8,power_pct=92,wet=False,daytime='Wieczór'),
    'Mokry tor (Wet)':dict(day_sky='D1',eve_sky='P3',fog=28,clouds=34,power_pct=78,wet=True),
    'Deszcz (Rain)':dict(day_sky='C2',eve_sky='A3',fog=48,clouds=72,power_pct=54,wet=True),
    'Gęsta mgła':dict(day_sky='I',eve_sky='I2',fog=90,clouds=84,power_pct=46,wet=False),
    'Przed burzą':dict(day_sky='E2B2',eve_sky='E2B',fog=34,clouds=18,power_pct=44,wet=True),
}

# Unique weather list for Winter
WEATHER_WINTER = {
    'Mroźne słońce':dict(day_sky='D',eve_sky='P2',fog=22,clouds=4,power_pct=106,wet=False),
    'Zimowe zachmurzenie':dict(day_sky='C2',eve_sky='A',fog=38,clouds=52,power_pct=68,wet=False),
    'Śnieżna mgła':dict(day_sky='I',eve_sky='I2',fog=88,clouds=80,power_pct=50,wet=False),
    'Śnieżyca / Zamieć':dict(day_sky='E6',eve_sky='E2B2',fog=66,clouds=76,power_pct=48,wet=False),
}

# Legacy compatibility dictionaries used by older check_*.py scripts
WEATHER = {
    'Słonecznie':dict(sky='T',fog=7,power=118,clouds=0),
    'Lekkie obłoki':dict(sky='N',fog=15,power=105,clouds=8),
    'Słońce za chmurami':dict(sky='D1',fog=21,power=85,clouds=25),
    'Pochmurno':dict(sky='E6',fog=36,power=56,clouds=48),
    'Gęsta mgła':dict(sky='I',fog=92,power=42,clouds=85),
    'Przed burzą':dict(sky='E2B2',fog=32,power=39,clouds=5),
    'Złoty poranek':dict(sky='E1',fog=25,power=105,clouds=0),
    'Różowy zmierzch':dict(sky='P2',fog=24,power=72,clouds=0),
}

GRIP = ('asphalt_grip','gravel_grip','grass_grip','sand_grip','outside_grip')
WHEELS = {'auto':'Według pory roku i pogody','dry':'Sucho · kurz i trawa',
          'spring':'Wiosna · młoda trawa','autumn':'Jesień · liście',
          'wet':'Mokro · woda i błoto','snow':'Zima · śnieżny puch'}
GRIP_PRESETS = {'Sucho':(100,82,66,72,100),'Mokro':(78,74,55,67,85),
                'Śnieg':(56,60,48,55,70),'Lód':(30,40,36,45,55),'Neutralnie':(100,)*5}
RANGES = {'distance':(5,400),'height':(-10,30),'fog':(0,100),'clouds':(0,100),'rotation':(0,360),
          'azimuth':(0,360),'elevation':(5,85),'power':(0,150),
          'car_shadow':(0,200),'ground_shadow':(0,200)}
RANGES.update({key:(25,125) for key in GRIP})
RANGES['dust_pct'] = (0,200)
RANGES['ai_dust_pct'] = (0,200)


def weathers_for(season):
    return WEATHER_WINTER if season=='Zima' else WEATHER_COMMON


def default_weather_for(season):
    return 'Mroźne słońce' if season=='Zima' else 'Słonecznie (Sunny)'


def woods_for(landscape):
    return LANDSCAPE_WOODS.get(landscape,DEFAULT_WOODS)


def legacy_theme_for(season,landscape,daytime):
    if season=='Zima':
        return 'Zima'
    if season=='Jesień':
        return 'Jesień'
    if daytime=='Wieczór':
        return 'Zachód słońca'
    if landscape=='Gęsty las':
        return 'Leśny tor'
    return 'Pogórze'


THEMES = {
    'Pogórze':dict(season='Lato',landscape='Górska kotlina',daytime='Dzień',weather_name='Słonecznie (Sunny)'),
    'Leśny tor':dict(season='Lato',landscape='Gęsty las',daytime='Dzień',weather_name='Słonecznie (Sunny)',
                     sky='G',mountains=False,distance=10,fog=12,azimuth=62,elevation=52),
    'Pochmurny poranek':dict(season='Lato',landscape='Górska kotlina',daytime='Dzień',weather_name='Pochmurno (Cloudy)',
                             sky='A',distance=46,fog=52,power=48,azimuth=138,elevation=28),
    'Zachód słońca':dict(season='Lato',landscape='Górska kotlina',daytime='Wieczór',weather_name='Zachód słońca (Sunset)',
                         sky='B',distance=38,fog=29,power=88,azimuth=285,elevation=14),
    'Zima':dict(season='Zima',landscape='Górska kotlina',daytime='Dzień',weather_name='Mroźne słońce',
                sky='D',distance=24,height=4,fog=32,power=106,azimuth=310,elevation=30),
    'Jesień':dict(season='Jesień',landscape='Górska kotlina',daytime='Dzień',weather_name='Słonecznie (Sunny)',
                  distance=22,height=2,azimuth=319,elevation=27,**WEATHER['Złoty poranek']),
}


@dataclass(frozen=True)
class Environment:
    theme: str = 'Pogórze'
    sky: str = 'O'
    forest: bool = True
    mountains: bool = True
    distance: int = 24
    height: int = 0
    fog: int = 18
    azimuth: int = 318
    elevation: int = 43
    power: int = 100
    enabled: bool = True
    clouds: int = 0
    rotation: int = 0
    car_shadow: int = 130
    ground_shadow: int = 100
    physics: bool = False
    asphalt_grip: int = 100
    gravel_grip: int = 82
    grass_grip: int = 66
    sand_grip: int = 72
    outside_grip: int = 100
    dust_pct: int = 100
    ai_dust_pct: int = 70
    wheels: str = 'auto'
    season: str = 'Lato'
    landscape: str = 'Górska kotlina'
    daytime: str = 'Dzień'
    weather_name: str = 'Słonecznie (Sunny)'

    def __post_init__(self):
        if not isinstance(self.wheels,str) or self.wheels not in WHEELS:
            raise ValueError('Nieznane efekty kół')
        if self.sky not in SKIES or self.theme not in THEMES:
            raise ValueError('Nieznane niebo lub motyw')
        if self.season not in SEASONS:
            raise ValueError('Nieznana pora roku')
        if self.landscape not in LANDSCAPES:
            raise ValueError('Nieznany motyw miejsca')
        if self.daytime not in DAYTIMES:
            raise ValueError('Nieznana pora dnia')
        for field in ('enabled','forest','mountains','physics'):
            if type(getattr(self,field))!=bool:
                raise ValueError(field)
        for field,(lo,hi) in RANGES.items():
            value = getattr(self,field)
            if type(value)!=int or not lo<=value<=hi:
                raise ValueError(field)

    @property
    def is_winter(self):
        return self.season=='Zima' or self.theme=='Zima'

    @property
    def is_autumn(self):
        return not self.is_winter and (self.season=='Jesień' or self.theme=='Jesień')

    @property
    def is_spring(self):
        return not self.is_winter and not self.is_autumn and self.season=='Wiosna'

    def sun(self):
        a,b = map(math.radians,(self.azimuth,self.elevation))
        return np.array([math.sin(a)*math.cos(b),math.cos(a)*math.cos(b),math.sin(b)])

    def colors(self):
        # Automatic colour grading matched to season + daytime + chosen sky texture
        if self.sky in ('E2B2','E2B'):
            tint,haze = (.84,.90,1.),(.43,.48,.56)
        elif self.sky in ('I','I2'):
            tint,haze = (.94,.96,1.),(.78,.80,.85)
        elif self.sky in ('B','E1'):
            tint,haze = (1.09,.86,.68),(.96,.72,.56)
        elif self.sky in ('P2','P3'):
            tint,haze = (1.03,.91,.96),(.84,.76,.86)
        elif self.sky in ('A','A3','C2','E6'):
            tint,haze = (.93,.95,1.),(.75,.79,.85)
        else:
            tint,haze = (1.,1.,1.),(.79,.86,.93)

        if self.is_winter:
            tint = (tint[0]*.95,tint[1]*.985,min(1.12,tint[2]*1.04))
            haze = (haze[0]*.96+.03,haze[1]*.98+.02,min(1.,haze[2]*1.02))
        elif self.is_autumn:
            tint = (min(1.15,tint[0]*1.06),tint[1]*.97,tint[2]*.88)
            haze = (min(1.,haze[0]*1.06),haze[1]*.97,haze[2]*.84)
        elif self.is_spring:
            tint = (tint[0]*.98,min(1.12,tint[1]*1.03),tint[2]*.97)
            haze = (haze[0]*.98,min(1.,haze[1]*1.02),haze[2])

        if self.daytime=='Wieczór' and self.sky not in ('B','E1','P2','P3'):
            tint = (min(1.15,tint[0]*1.05),tint[1]*.93,tint[2]*.84)
            haze = (min(1.,haze[0]*1.05),haze[1]*.90,haze[2]*.82)
        return tint,haze


def apply_structured(env,*,season=None,landscape=None,daytime=None,weather_name=None,sky=None):
    """Compose Season + Landscape + Daytime + Weather (+ optional Sky override) cleanly."""
    s = season or env.season
    land = landscape or env.landscape
    dt = daytime or env.daytime
    w_table = weathers_for(s)
    w_name = weather_name if weather_name in w_table else (
        env.weather_name if env.weather_name in w_table else default_weather_for(s)
    )
    w = w_table[w_name]
    if daytime is None and 'daytime' in w:
        dt = w['daytime']
    d_cfg = DAYTIMES[dt]
    l_cfg = LANDSCAPES[land]
    chosen_sky = sky if sky in SKIES else (w['eve_sky'] if dt=='Wieczór' else w['day_sky'])
    pwr = max(15,min(150,round(d_cfg['base_power']*w['power_pct']/100)))
    updates = dict(
        season=s,
        landscape=land,
        daytime=dt,
        weather_name=w_name,
        theme=legacy_theme_for(s,land,dt),
        sky=chosen_sky,
        fog=w['fog'],
        clouds=w['clouds'],
        azimuth=d_cfg['azimuth'],
        elevation=d_cfg['elevation'],
        power=pwr,
    )
    if landscape is not None:
        updates.update(l_cfg)
    return replace(env,**updates)


def preset(name):
    return Environment(theme=name,**THEMES[name])


def migrate_settings(raw_settings):
    """Load both legacy 5H.3..5Q environment JSONs and new 5R.B structured JSONs."""
    s = dict(raw_settings)
    theme = s.get('theme','Pogórze')
    if 'season' not in s:
        base = THEMES.get(theme,THEMES['Pogórze'])
        s.setdefault('season',base.get('season','Lato'))
        s.setdefault('landscape',base.get('landscape','Górska kotlina'))
        s.setdefault('daytime',base.get('daytime','Dzień'))
        s.setdefault('weather_name',base.get('weather_name',default_weather_for(s['season'])))
    return Environment(**s)


class Settings:
    def __init__(self,path):
        self.path = path
        self.original = path.read_bytes() if path.exists() else None
        self.value = Environment()
        if self.original is not None:
            data = json.loads(self.original)
            if not isinstance(data,dict) or data.get('format')!='BSR.environment/1':
                raise ValueError('Nieznany format otoczenia')
            self.value = migrate_settings(data['settings'])
        self.saved = self.value

    def save(self):
        current = self.path.read_bytes() if self.path.exists() else None
        if current!=self.original:
            raise ValueError('Plik otoczenia zmienił się poza edytorem.')
        self.path.parent.mkdir(exist_ok=True,parents=True)
        if current is not None:
            index.scene.diag.atomic(self.path.with_suffix('.json.bak'),current.decode('utf8'))
        data = dict(format='BSR.environment/1',settings=asdict(self.value))
        index.scene.diag.atomic(self.path,json.dumps(data,indent=2,ensure_ascii=False))
        self.original = self.path.read_bytes()
        self.saved = self.value


# A full-screen triangle supplies a world ray for each pixel. Terrain and props
# draw over this pass. Distant rings are visual only and never intercept picking.
VERT = """#version 330
out vec2 screen;
void main(){
    screen=vec2((gl_VertexID<<1)&2,gl_VertexID&2)*2.-1.;
    gl_Position=vec4(screen,0.,1.);
}
"""

FRAG = """#version 330
"""+SNOW+"""
in vec2 screen;
out vec4 frag;
uniform vec3 eye,forward,side,up,origin,haze,tint,sun;
uniform float aspect,radius,lift,mist,energy;
uniform float cloudiness,skyTurn;
uniform sampler2D cloudsMap;
uniform bool storm;
uniform bool forest,mountains,hasGrass;
uniform sampler2D sky,grass,woods0,woods1,woods2,woods3,mount0,mount1,mount2;
const float TAU=6.28318530718;
vec2 unitXY(vec3 d){return d.xy/max(length(d.xy),.00001);}
float angle(vec2 p){return atan(p.x,p.y)/TAU+.5;}
vec2 ring(vec3 pos,vec3 dir,float r,float h,float base){
    vec2 p=pos.xy;
    p*=min(1.,.84*r/max(.001,length(p)));
    vec2 n=unitXY(dir);
    float b=dot(p,n);
    float t=sqrt(max(0.,b*b+r*r-dot(p,p)))-b;
    return vec2(angle(p+t*n),(pos.z-base+t*dir.z/max(.00001,length(dir.xy)))/h);
}
vec4 peaks(vec2 uv){
    float x=fract(uv.x*2.+.13)*3.;
    vec2 tc=vec2(fract(x),uv.y);
    vec4 c=x<1.?textureLod(mount0,tc,0.):x<2.?textureLod(mount1,tc,0.):textureLod(mount2,tc,0.);
    c.a*=smoothstep(0.,.09,uv.y)*(1.-smoothstep(.97,1.,uv.y));
    return c;
}
vec4 trees(vec2 uv){
    float x=fract(uv.x*6.)*3.;
    vec2 tc=vec2(fract(x),uv.y);
    vec4 c=x<1.?textureLod(woods0,tc,.5):x<2.?textureLod(woods1,tc,.5):textureLod(woods2,tc,.5);
    c.a*=smoothstep(0.,.11,uv.y)*(1.-smoothstep(.96,1.,uv.y));
    return c;
}
void main(){
    vec3 dir=normalize(forward+.5*(screen.x*aspect*side+screen.y*up));
    vec3 pos=eye-origin;
    vec2 axis=unitXY(dir);
    vec2 east=unitXY(sun);
    vec2 rot=vec2(dot(axis,east),dot(axis,vec2(-east.y,east.x)));
    float zenith=acos(clamp(dir.z,0.,1.))/1.57079633;
    float c=cos(skyTurn),s=sin(skyTurn);
    vec2 uvSky=.5+mat2(c,s,-s,c)*vec2(-rot.x,rot.y)*zenith*.448;
    vec3 skyRGB=mix(texture(sky,uvSky).rgb,texture(cloudsMap,uvSky).rgb,cloudiness)*tint;
    float glow=pow(max(0.,dot(dir,sun)),48.)*energy;
    skyRGB+=vec3(.22,.18,.11)*glow*(1.-cloudiness);
    if(storm) skyRGB*=vec3(.48,.53,.62);
    vec3 rgb=mix(haze,skyRGB,smoothstep(-.06,.16,dir.z));
    float groundT=max(0.,pos.z)/max(.000001,-dir.z);
    vec2 ground=eye.xy+groundT*dir.xy;
    vec2 uv=vec2(ground.x+ground.y,ground.y-ground.x)*.2357+vec2(2.03,3.68);
    vec3 field=hasGrass?texture(grass,uv).rgb*vec3(.85,.91,.85):vec3(.28,.4,.21);
    float light=(.81+.31*sun.z)*(.66+.34*energy);
    if(winter) field=snow(ground,field);
    else if(autumn) field=autumnGrass(ground,field);
    else if(spring) field=springGrass(ground,field);
    field*=light*tint;
    float fade=smoothstep(radius,radius*3.5,length(ground-origin.xy));
    float fog=airFog(max(0.,groundT-20.),mist);
    vec3 land=mix(field,haze,mix(fog,1.,fade));
    if(dir.z<0.) rgb=land;
    float horizon=1.-smoothstep(.42,.95,max(pos.z,length(pos.xy)*.65)/radius);
    if(mountains){
        vec2 st=ring(pos,dir,radius*3.8,radius*1.12*exp(lift*.024),-radius*.15);
        vec4 m=peaks(st);
        if(winter){
            float cover=smoothstep(.40,.98,st.y+1.8*(m.g-.46));
            m.rgb=mix(frost(m.rgb)*.67,vec3(.94,.965,1.),cover*.89);
        }
        rgb=mix(rgb,mix(m.rgb*tint*(.73+.27*energy),haze,.21+.49*mist),m.a*horizon*(1.-denseFog(mist)));
    }
    if(forest){
        float factor=exp(lift*.035);
        vec2 farUV=ring(pos,dir,radius*1.26,23.*factor,-2.*factor);
        float u=fract(farUV.x*12.+.34);
        vec4 f=textureLod(woods3,vec2(.085+.83*u,farUV.y),1.);
        if(winter) f.rgb=frost(f.rgb);
        else if(autumn) f.rgb=autumnLeaves(f.rgb,vec2(farUV.x*162.,farUV.y*2.));
        else if(spring) f.rgb=springLeaves(f.rgb);
        f.a*=smoothstep(0.,.17,farUV.y)*(1.-smoothstep(.94,1.,farUV.y));
        rgb=mix(rgb,mix(f.rgb*light*tint,haze,.12+.38*mist+.47*denseFog(mist)),f.a*horizon);
        vec2 nearUV=ring(pos,dir,radius,17.*factor,-1.6*factor);
        vec4 n=trees(nearUV);
        if(winter) n.rgb=frost(n.rgb);
        else if(autumn) n.rgb=autumnLeaves(n.rgb,vec2(nearUV.x*185.,nearUV.y*2.));
        else if(spring) n.rgb=springLeaves(n.rgb);
        rgb=mix(rgb,mix(n.rgb*light*tint,haze,.05+.25*mist+.6*denseFog(mist)),n.a*horizon);
    }
    frag=vec4(rgb,1.);
}
"""


class Backdrop:
    def __init__(self,ctx):
        self.ctx = ctx
        self.program = ctx.program(vertex_shader=VERT,fragment_shader=FRAG)
        self.vao = ctx.vertex_array(self.program,[])
        self.maps = {}
        self.program['cloudsMap'].value = 9
        for i,k in enumerate(('grass','sky','woods0','woods1','woods2','woods3','mount0','mount1','mount2')):
            self.program[k].value = i

    def texture(self,name):
        if name not in self.maps:
            import asset_library
            pixels = asset_library.backdrop(name)
            h,w = pixels.shape[:2]
            tex = self.ctx.texture((w,h),4,pixels.tobytes())
            tex.repeat_x = tex.repeat_y = False
            tex.build_mipmaps()
            self.maps[name] = tex
        return self.maps[name]

    def draw(self,env,cam,aspect,center,extent,grass):
        self.texture('do_C2_512.fsp').use(9)
        woods = woods_for(env.landscape)
        for slot,name in enumerate([f'do_{env.sky}_512.fsp',*woods,*MOUNTAIN_STRIPS],1):
            self.texture(name).use(slot)
        if grass is not None:
            grass.use(0)
        tint,haze = env.colors()
        params = dict(eye=tuple(cam.eye),forward=tuple(cam.forward),side=tuple(cam.right),
                      up=tuple(np.cross(cam.right,cam.forward)),origin=tuple(center),
                      aspect=aspect,radius=extent+env.distance,lift=env.height,
                      autumn=env.is_autumn,spring=env.is_spring,
                      cloudiness=env.clouds/100,skyTurn=math.radians(env.rotation),
                      storm=env.sky in ('E2B2','E2B'),
                      mist=env.fog/100,energy=env.power/100,sun=tuple(env.sun()),
                      tint=tint,haze=haze,forest=env.forest,mountains=env.mountains,
                      winter=env.is_winter,hasGrass=grass is not None)
        for name,value in params.items():
            self.program[name].value = value
        self.ctx.disable(gl.DEPTH_TEST)
        self.vao.render(vertices=3)
        self.ctx.enable(gl.DEPTH_TEST)

    def release(self):
        for obj in [self.vao,self.program,*self.maps.values()]:
            obj.release()
