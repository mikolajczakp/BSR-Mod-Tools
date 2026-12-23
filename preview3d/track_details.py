"""Game-side details built from the same world data as the preview."""
import math
import numpy as np
import environment
import landscape
import placements
import scenery as S
import bsr_track_gen as T


def start_gate(meta,world):
    axis = world.axis
    s = T.gate_s(axis.length,0)
    # First two lights are the pair at the stripe. The other pair is at the final checkpoint.
    pair = {p.variant:p for p in world.pack.obstacles if p.kind=='light' and p.variant in (0,1)}
    if len(pair)!=2:
        return axis.corridor.layout.width
    a,b = [(pair[k].x,pair[k].y,axis.z(s)) for k in (0,1)]
    idx = next(i for i,n in enumerate(meta.names()) if T.M.classify(n)==('gate',1,False))
    meta.set_points(idx,T.seg6(a,b))
    return math.dist(a,b)


def cylinder(x,y,z,r,top,height,angle=0,ratio=1):
    def ring(radius,h):
        for j in range(8):
            t = math.tau*j/8
            u,v = radius*ratio*math.cos(t),radius*math.sin(t)
            yield (x+u*math.cos(angle)-v*math.sin(angle),y+u*math.sin(angle)+v*math.cos(angle),z+h)
    a,b = list(ring(r,0)),list(ring(top,height))
    return [tri for i in range(8) for tri in
            ((a[i-1],a[i],b[i]),(a[i-1],b[i],b[i-1]),(b[i-1],b[i],(x,y,z+height)))]


def piers(world):
    """Keep the entire support clear of the lower carriageway and verges."""
    axis = world.axis
    if not axis.bridge_zones or world.gap is None or world.gap<.65:
        return
    cor = axis.corridor
    surface = placements.Surface(world)
    for i,s in enumerate(cor.stations):
        if not any(abs((s-(a+b)/2+axis.length/2)%axis.length-axis.length/2)
                   <(b-a)%axis.length/2-.6 for a,b in axis.bridge_zones):
            continue
        if i%max(1,round(3.2/cor.step)):
            continue
        top = axis.z(s)-.06
        for d in (cor.rows[i][0]+.31,cor.rows[i][-1]-.31):
            x,y = axis.offset(s,d)
            nearby = ((surface.low[:,0]<x+.36)&(surface.high[:,0]>x-.36)&
                      (surface.low[:,1]<y+.36)&(surface.high[:,1]>y-.36))
            if np.any(nearby & (world.data[:,0,3]<1.5) & (surface.low[:,2]<top-.22)):
                continue
            z = surface.height(x,y,top-100.)
            if z is not None and .30<top-z<20:
                yield x,y,z-.12,top


def solids(world,items):
    for x,y,z,top in piers(world):
        yield 'pier',T.POST_FOOT_INDEX,cylinder(x,y,z,.22,.19,top-z)
    for p in world.pack.obstacles:
        z = p.z-T.GROUND_Z
        if p.kind=='cone':
            yield 'cone',T.CONE_INDEX,T.cone_polys(p.x,p.y,z)
        elif p.kind=='light':
            for part,index in [(T.POST_FOOT,T.POST_FOOT_INDEX),(T.POST_BOX,T.POST_BOX_INDEX)]:
                dx,dy,lo,hi = part
                yield ('signal' if lo==0 else 'housing'),index,T.box_polys(p.x,p.y,z+lo,z+hi,dx,dy)
    surface = placements.Surface(world)
    for item in items:
        shapes = {'mossrock':(.64,1.1,.74),'granite':(.91,1.17,1.35),
                  'stump':(.43,1.,.82),'log':(.3,1.,.55)}
        if item.model not in shapes and item.model!='lamp3d' and item.model not in landscape.ARCHES:
            continue
        obj = surface.ground(item)
        k = obj.scale
        if obj.model in shapes:
            r,ratio,h = shapes[obj.model]
            angle = math.radians(obj.angle)
            if obj.model=='log':
                local = T.box_polys(0,0,obj.z-.05*k,obj.z+h*k,1.78*k,.30*k)
                c,s = math.cos(angle),math.sin(angle)
                polys = [[(obj.x+c*u-s*v,obj.y+s*u+c*v,z) for u,v,z in tri] for tri in local]
            else:
                taper = 1 if obj.model=='stump' else .62
                polys = cylinder(obj.x,obj.y,obj.z-.08*k,r*k,r*k*taper,(h+.08)*k,angle,ratio)
            yield obj.model,T.POST_FOOT_INDEX,polys
            continue
        if obj.model=='lamp3d':
            foot = cylinder(obj.x,obj.y,obj.z-.09*k,.22*k,.097*k,.68*k)
            shaft = cylinder(obj.x,obj.y,obj.z+.59*k,.097*k,.06*k,2.31*k)
            yield 'lamp',T.POST_FOOT_INDEX,foot+shaft
            continue
        a = math.radians(obj.angle)
        c,s = math.cos(a),math.sin(a)
        for side in (-1,1):
            d = side*obj.span*k/2
            x,y = obj.x+c*d,obj.y+s*d
            h = k*obj.rise/3
            if obj.model=='arch_red':
                polys = cylinder(x,y,obj.z-.42*h,.46*k,.415*k,3.02*h,a,obj.span/7.3)
            else:
                def box(w,depth,lo,hi):
                    local = T.box_polys(0,0,obj.z+h*lo,obj.z+h*hi,w*k*obj.span/7.3,depth*k)
                    return [[(x+c*u-s*v,y+s*u+c*v,z) for u,v,z in tri] for tri in local]
                w = {'arch_truss':.365,'arch_timber':.21,'arch_blue':.255,'arch_pylon':.34}[obj.model]
                polys = box(.44,.46,-.35,.26)+box(w,.25,.26,2.4)
            yield 'arch_leg',T.POST_FOOT_INDEX,polys


def quad(out,points,uv):
    out.append(np.column_stack((points,uv))[[0,1,2,0,2,3]])


def deck(world,groups,maps):
    axis = world.axis
    cor = axis.corridor
    thickness = min(.14,max(0.,(world.gap if world.gap is not None else .9)-.55))
    if not axis.bridge_zones or thickness<.01:
        return 0.
    # Reconstruct the four road/verge columns, including asymmetric shoulders.
    def row(i):
        s = cor.stations[i]
        return np.array([(*axis.offset(s,d),axis.z(s)) for d in cor.rows[i]])
    shift = [0,0,thickness]
    rng = np.random.default_rng(4)
    image = np.empty((64,256,4),dtype='u1')
    image[:,:,:3] = np.clip([126,124,118]+rng.normal(0,7,(64,256,1)),0,255)
    image[:4,:,:3] = 77
    image[-6:,:,:3] = 95
    image[:,:2,:3] = 72
    image[:,:,3] = 255
    maps['concrete'] = image
    out = groups['concrete']
    for x,y,z,top in piers(world):
        for tri in cylinder(x,y,z,.22,.19,top-z):
            out.append(np.column_stack((tri,[(0,0),(1,0),(.5,1)])))
    def wall(a,b,u,v):
        quad(out,[a,b,b-shift,a-shift],[(u,1),(v,1),(v,0),(u,0)])
    flags = [T.in_zone(axis.bridge_zones,s+cor.step/2,axis.length) for s in cor.stations]
    for i,raised in enumerate(flags):
        if not raised:
            continue
        j = (i+1)%len(flags)
        a,b = row(i),row(j)
        for k in (0,3):
            wall(a[k],b[k],i*cor.step/2,(i+1)*cor.step/2)
            # Raised edge beam with a narrow cap. Keep the underpass clear.
            inner = 1 if k==0 else 2
            def lip(row):
                v = row[inner]-row[k]
                return row[k]+v*min(.65,.085/max(.001,np.linalg.norm(v)))
            p,q = lip(a),lip(b)
            up = np.array([0,0,.065])
            uv = [(0,0),(1,0),(1,1),(0,1)]
            quad(out,[a[k],b[k],b[k]+up,a[k]+up],uv)
            quad(out,[a[k]+up,b[k]+up,q+up,p+up],uv)
            quad(out,[p,q,q+up,p+up],uv)
        for k in range(3):
            pts = np.array([a[k],a[k+1],b[k+1],b[k]])-shift
            quad(out,pts,pts[:,:2]/[2.,.7])
            if not flags[i-1]:
                wall(a[k],a[k+1],0,1)
            if not flags[j]:
                wall(b[k],b[k+1],0,1)
    return thickness


def panorama(world,env,groups,maps):
    if not env.enabled or not (env.forest or env.mountains):
        return
    pts = world.data[world.data[:,0,3]==2,:,:3].reshape(-1,3)
    lo,hi = pts.min(0),pts.max(0)
    center = (lo+hi)[:2]/2
    radius = np.linalg.norm((hi-lo)[:2])/2+min(env.distance,40)
    base = lo[2]-1
    # Grass apron beyond the editable field. Follow the actual sculpted boundary.
    for k in (0,1):
        for at in (lo[k],hi[k]):
            edge = np.unique(pts[pts[:,k]==at],axis=0)
            edge = edge[np.argsort(edge[:,1-k])]
            for a,b in zip(edge,edge[1:]):
                def outer(p):
                    return (*((p[:2]-center)*(2.5*radius/min(hi[:2]-lo[:2]))+center),base)
                face = np.array([a,b,outer(b),outer(a)])
                if np.cross(face[1]-face[0],face[2]-face[0])[2]<0:
                    face = face[::-1]
                quad(groups[S.GRASS],face,face[:,:2]/3)

    season = 'Zima' if env.is_winter else 'Jesień' if env.is_autumn else 'Wiosna' if env.is_spring else 'Lato'

    def tint_panorama(rgb,key):
        c = rgb.astype('f4')/255.
        lum = c[:,:,0]*.24+c[:,:,1]*.62+c[:,:,2]*.14
        if season=='Zima':
            t = np.clip((lum-.095)/(.68-.095),0.,1.)
            s = t*t*(3.-2.*t)
            frosted = np.array([.09,.15,.23])*(1.-s[:,:,None])+np.array([.96,.985,1.])*s[:,:,None]
            if key=='mountains':
                h = rgb.shape[0]
                v = np.linspace(1.,0.,h,dtype='f4')[:,None]
                raw_cov = np.clip((v+1.8*(c[:,:,1]-.46)-.40)/(.98-.40),0.,1.)
                cov = raw_cov*raw_cov*(3.-2.*raw_cov)*.89
                c = frosted*.67*(1.-cov[:,:,None])+np.array([.94,.965,1.])*cov[:,:,None]
            else:
                c = frosted
        elif season=='Jesień' and key=='forest':
            h,w = rgb.shape[:2]
            xs = np.linspace(0.,1.,w,dtype='f4')[None,:]
            ys = np.linspace(0.,1.,h,dtype='f4')[:,None]
            wave = .5+.35*np.sin(xs*37.7+ys*4.1)+.15*np.cos(xs*113.1-ys*7.3)
            t1 = np.clip((wave-.19)/(.54-.19),0.,1.)
            s1 = t1*t1*(3.-2.*t1)
            pigment = np.array([.74,.82,.36])*(1.-s1[:,:,None])+np.array([1.86,1.14,.24])*s1[:,:,None]
            t2 = np.clip((wave-.52)/(.80-.52),0.,1.)
            s2 = t2*t2*(3.-2.*t2)
            pigment = pigment*(1.-s2[:,:,None])+np.array([1.62,.45,.16])*s2[:,:,None]
            c = c*.08+(lum[:,:,None]*pigment)*.92
        elif season=='Wiosna' and key=='forest':
            c = c*np.array([.96,1.12,.88])
        return np.clip(c*255.,0.,255.)

    def ring(key,paths,r,h,repeats,fog):
        strips = []
        import asset_library
        for path in paths:
            strips.append(asset_library.backdrop(path))
        image = np.concatenate(strips,axis=1)
        rgb = tint_panorama(image[:,:,:3],key)
        haze = np.array([202,218,236] if season=='Zima' else [224,207,184] if season=='Jesień' else [180,192,201])
        image[:,:,:3] = np.clip(rgb*(1-fog)+haze*fog,0,255).astype('u1')
        image[:,:,3] = np.where(image[:,:,3]>=100,255,0)
        image[:3,:,3] = 255
        image[-2:,:,3] = 0
        maps[key] = image
        for i in range(96):
            def point(j):
                ang = math.tau*j/96+math.radians(env.rotation)
                return np.array([*(center+r*np.array([math.cos(ang),math.sin(ang)])),base-.5])
            a,b = point(i),point(i+1)
            # DX7 clamps the donor panoramas. Restart U at each seam.
            span = 96//repeats
            u,v = (i%span)/span,((i%span)+1)/span
            dz = [0,0,h]
            quad(groups[key],[a,b,b+dz,a+dz],[(u,.005),(v,.005),(v,.995),(u,.995)])
    if env.mountains:
        ring('mountains',environment.MOUNTAIN_STRIPS,radius*1.14,42*math.exp(env.height*.024),2,.26)
    if env.forest:
        woods = environment.woods_for(getattr(env,'landscape','Górska kotlina'))[:3]
        ring('forest',woods,radius,19*math.exp(env.height*.035),6,.12)
