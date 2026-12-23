"""Inflatable advertising arches. Local X runs across the road."""
from dataclasses import replace
from functools import lru_cache
import math
import numpy as np

STYLES = {
    'arch_red':('Dmuchana · czerwona','atrianova',(198,34,32)),
    'arch_blue':('Łuk · granatowy','bumblebeast',(22,68,135)),
    'arch_truss':('Kratownica','haws',(75,81,92)),
    'arch_timber':('Drewniana','coffee',(139,89,45)),
    'arch_pylon':('Wieże startowe','ctech',(236,164,32))}
ADS = dict(atrianova='reclame_m02',bumblebeast='reclame_m03',bumblebeast2='reclame_m04',
           coffee='reclame_m06',cornflakes='reclame_m07',ctech='reclame_m08',
           dentron='reclame_m09',haws='reclame_m10',shampoo='reclame_m12')


@lru_cache(maxsize=None)
def texture(key):
    import scenery
    if key in ADS:
        return scenery.texture(ADS[key])
    rgb = STYLES[key][2]
    h,w = 128,128
    y,x = np.indices((h,w))
    a = np.full((h,w,4),255,dtype='u1')
    grain = 11*np.sin(x*.81+np.sin(y*.04))+6*np.sin(x*.32+y*.08) if key=='arch_timber' else 0
    a[:,:,:3] = np.clip(np.array(rgb)+np.asarray(grain)[...,None],0,255)
    a[:17,:,:3] = (34,38,47)
    a[18:32,:,:3] = (232,228,206)
    return w,h,a.tobytes(),key


def tube(key):
    # Sweep a round tube through two quarter bends. Split the UVs at
    # the crown to read the lettering from either direction.
    rings = [(-3.65,-.42,0),(-3.65,.23,0),(-3.65,.4,0),(-3.65,2.1,0),(-3.65,2.27,0)]
    for angle in np.linspace(0,math.pi/2,7):
        rings.append((-2.64-1.01*math.cos(angle),2.6+1.01*math.sin(angle),angle))
    middle = len(rings)-1
    rings += [(-x,z,math.pi-a) for x,z,a in reversed(rings)]
    data = []
    def vertex(i,j,u,v):
        x,z,a = rings[i]
        t = math.tau*j/16
        r = .46 if i in (0,len(rings)-1) else .415
        return (x+r*math.cos(a)*math.sin(t),r*math.cos(t),z-r*math.sin(a)*math.sin(t),u,v,0,0,0,0)
    for i in range(len(rings)-1):
        ix = min(i,len(rings)-2-i)
        tone = .08 if ix==0 else .2 if ix in (1,3) else .28
        for j in range(16):
            def point(k,t):
                return vertex(i+k,t,.5,tone)
            a,b,c,d = point(0,j),point(1,j),point(1,j+1),point(0,j+1)
            data.extend((a,b,c,a,c,d))
    return data


def parts(key):
    frame = tube(key) if key=='arch_red' else []
    def beam(x,z,X,Z,width,depth,tone=.37):
        length = math.hypot(X-x,Z-z)
        dx,dz = (Z-z)*width/(2*length),(x-X)*width/(2*length)
        corners = [(x+dx,z+dz),(X+dx,Z+dz),(X-dx,Z-dz),(x-dx,z-dz)]
        pts = [(a,b,c) for b in (-depth/2,depth/2) for a,c in corners]
        for face in [(0,1,2,3),(7,6,5,4)]+[(j,(j+1)%4,(j+1)%4+4,j+4) for j in range(4)]:
            for i in (0,1,2,0,2,3):
                frame.append((*pts[face[i]],.03 if i<2 else .97,tone+(.55 if tone>.3 and i in (1,2) else 0),0,0,0,0))
    if key!='arch_red':
        for s in (-1,1):
            x = s*3.65
            beam(x,-.35,x,.26,.88,.92,.08)
            if key=='arch_truss':
                for d in (-.31,.31):
                    beam(x+d,.2,x+d,4.14,.11,.44)
                for j in range(7):
                    d = .31*(-1)**j
                    beam(x+d,.21+j*.54,x-d,.75+j*.54,.08,.28,.2)
            elif key=='arch_blue':
                beam(x,.2,x,2.4,.51,.5)
                beam(x,2.27,x*.76,3.8,.51,.5)
                beam(x,.55,x,.92,.54,.53,.2)
            else:
                beam(x,.2,x,4.27,.68 if key=='arch_pylon' else .42,.56)
                if key=='arch_timber':
                    beam(x,2.36,x*.69,3.64,.21,.25)
                else:
                    for z in (.6,1.,3.9):
                        beam(x,z,x,z+.18,.72,.61,.08)
        beam(-3.92,3.63,3.92,3.63,.43,.45)
    beam(-2.87,3.63,2.87,3.63,1.27,1.,.08)
    panel = []
    for sign in (-1,1):
        for j in (0,1,2,0,2,3):
            u,v = ((0,0),(1,0),(1,1),(0,1))[j]
            panel.append(((u-.5)*5.56*sign,-.51*sign,3.06+1.14*v,u,v,0,0,0,0))
    return [(key,np.asarray(frame,dtype='f4')),(STYLES[key][1],np.asarray(panel,dtype='f4'))]


def snap(item,world,point):
    axis = world.axis
    stations = getattr(getattr(axis,'corridor',None),'stations',None)
    if stations is None or not world.cross_section:
        return item.at(point)
    if not hasattr(axis,'arch_samples'):
        axis.arch_samples = np.array([(*axis.pos(s),axis.z(s)) for s in stations])
    idx = np.argmin(np.sum((axis.arch_samples-point)**2,axis=1))
    s = stations[idx]
    x,y,u,v = axis.at(s)
    width = world.cross_section[0]
    if math.hypot(point[0]-x,point[1]-y)>width/2+.5:
        return item.at(point)
    shift = (point[0]-x)*u+(point[1]-y)*v
    s = (s+shift)%axis.length
    x,y,u,v = axis.at(s)
    return replace(item,x=float(x),y=float(y),z=float(axis.z(s)),
                   angle=math.degrees(math.atan2(-u,v)),scale=min(10.,max(.5,(width+.45)/6.47)))
