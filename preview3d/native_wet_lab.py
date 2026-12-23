"""Native wet road materials, reflection geometry and spray masks for World V2."""
import struct
import numpy as np
from bsr_minimap import encode_fsp
import bsr_fsp as FSP
import bsr_fso_geom as G

def water(x,y):
    # Same field as surface_hud::puddle_at, sampled only at export.
    cx,cy=np.floor(x/8),np.floor(y/8)
    h=cx.astype('u4')*np.uint32(0x9E3779B1) ^ cy.astype('u4')*np.uint32(0x85EBCA6B)
    h ^= h>>15
    h *= np.uint32(0x27D4EB2D)
    h ^= h>>13
    dx=x-(cx+.34+((h>>8)&255)/255*.32)*8
    dy=y-(cy+.34+((h>>16)&255)/255*.32)*8
    a=(h&255)*.37
    u=dx*np.cos(a)+dy*np.sin(a)
    v=dy*np.cos(a)-dx*np.sin(a)
    r=1.8+(h>>24)/255*.88
    d=np.hypot(u,1.48*v+.16*np.sin(u*3.1))+.11*np.sin(x*4.3+y*2.7)+.07*np.cos(y*7.2-x)
    t=np.clip((1-d/r)*2.1,0,1)
    return np.where((h&255)<175,t*t*(3-2*t),0)


def road_mask(roads,frame,spray=None,kinds=None):
    """Use one XY mask for the lightmap and both spray resolutions.
    Leave multi-level intersections dry where a 2D lookup cannot select a deck."""
    size,scale,ox,oy=frame
    lo_z=np.full((size,size),np.inf)
    hi_z=-lo_z
    for index,tri in enumerate(roads):
        a,b,c=tri[:,:2]*scale+[ox,oy]
        lo=np.floor(np.minimum(np.minimum(a,b),c)).astype(int).clip(0,size)
        hi=(np.ceil(np.maximum(np.maximum(a,b),c)).astype(int)+1).clip(0,size)
        sl=np.s_[lo[1]:hi[1],lo[0]:hi[0]]
        j,i=np.ogrid[sl]
        def cross(p,q):
            return (q[0]-p[0])*(j-p[1])-(q[1]-p[1])*(i-p[0])
        area=(b[0]-a[0])*(c[1]-a[1])-(b[1]-a[1])*(c[0]-a[0])
        if abs(area)<1e-8:
            continue
        u,v=cross(b,c)/area,cross(c,a)/area
        inside=(u>=-1e-5)&(v>=-1e-5)&(u+v<=1.00001)
        if spray is not None:
            gain = {0.:.65, .25:.87, .125:.87}.get(float(kinds[index]),1.)
            np.minimum(spray[sl],gain,out=spray[sl],where=inside)
        z=u*tri[0,2]+v*tri[1,2]+(1-u-v)*tri[2,2]
        np.minimum(lo_z[sl],z,out=lo_z[sl],where=inside)
        np.maximum(hi_z[sl],z,out=hi_z[sl],where=inside)
    mask=np.isfinite(lo_z)
    strength=mask.astype('f4')
    blocked=hi_z-lo_z>.25
    # The export frame has at least 16 m of clear margin.
    steps=max(2,round(.625*scale))
    for dist in range(1,steps):
        for axis in (0,1):
            for step in (dist,-dist):
                strength=np.maximum(strength,np.roll(mask,step,axis)*(1-dist/steps))
    for axis in (0,1):
        blocked=blocked|np.roll(blocked,1,axis)|np.roll(blocked,-1,axis)
    strength[blocked]=0
    return strength,int(blocked.sum())


def maps(folder,roads,frame,files,*,snow_kinds=None):
    size,scale,ox,oy=frame
    spray = np.ones((size,size),dtype='f4') if snow_kinds is not None else None
    strength,blocked=road_mask(roads,frame,spray,snow_kinds)
    y,x=np.ogrid[:size,:size]
    rain=np.rint(255*np.minimum(1.,water((x-ox)/scale,(y-oy)/scale)*2.)*strength).astype('u1')
    if spray is not None:
        rain=np.rint(rain*spray).astype('u1')
    for weather,indices in [('rain',rain.tobytes()),('sun',bytes(rain.size))]:
        encoded=FSP.encode_shadow(size,size,indices)
        if FSP.read_indexed(encoded)!=(size,size,FSP.SHADOW_PALETTE,indices):
            raise ValueError('Spray FSP round trip')
        for level in ('Maps_high','Maps_low'):
            (folder/level/'real80'/f'spraymap{weather}.fsp').write_bytes(encoded)
    for level,n in [('Maps_high',1024),('Maps_low',size)]:
        path=folder/level/'real80'
        line=(np.arange(n)+.5)*size/n
        pos=line-.5
        blend=strength[np.ix_(line.astype(int),line.astype(int))]
        alpha=np.rint(255-134*water((pos[None,:]-ox)/scale,(pos[:,None]-oy)/scale)*blend).astype('u1')
        for key,name in files.items():
            f=path/name
            _,_,fmt,flags,_=struct.unpack_from('<5I',f.read_bytes())
            wet=key in ('wet','wet2')
            # The ground atlas already contains the daylight shadows.
            rgba=np.full((n,n,4),220 if wet else 255,'u1')
            rgba[:,:,3]=alpha if wet else 255
            f.write_bytes(encode_fsp(n,n,fmt,flags,rgba.tobytes()))
            if wet:
                raw=FSP.decode_fsp_to_rgba(f)[3]
                actual=np.frombuffer(raw,'u1')[3::4].reshape(n,n)
                if np.abs(actual.astype(int)-alpha).max()>16:
                    raise ValueError('Wet alpha mismatch')
    (folder/'world_native_wet.txt').write_bytes(b'BSR_NATIVE_2\n')
    return dict(spray_pixels=int(np.count_nonzero(rain)),crossing_pixels=blocked)


def reflect(g,indices,roads):
    """Mirror static scenery about the nearest road height, including banked roads."""
    if g.children('g_reflection')!=1 or g.names()[3]!='m_dome02':
        raise ValueError('Unexpected reflection tree')
    nodes=[]; meshes=[]; mats=[]
    flat=np.ptp(roads[:,:,2])<1e-5
    # Spatial bins bound the cost on large worlds. At crossings prefer the
    # elevation closest to the object's base. Cache nearby samples.
    bins={}
    for x,y,z in roads.mean(axis=1):
        bins.setdefault((int(x//8),int(y//8)),[]).append((float(x),float(y),float(z)))
    from functools import lru_cache
    @lru_cache(maxsize=16384)
    def height(ix,iy,iz):
        x,y,z=ix*.25,iy*.25,iz*.5
        a,b=int(x//8),int(y//8)
        nearby=(p for i in range(a-1,a+2) for j in range(b-1,b+2) for p in bins.get((i,j),()))
        return min(nearby,key=lambda p:(p[0]-x)**2+(p[1]-y)**2+min(4.,(p[2]-z)**2),
                   default=(0.,0.,base))[2]
    base=float(np.median(roads[:,:,2]))
    total=0
    for node in g.with_mesh():
        i=g.mesh_of(node)
        if i not in indices:
            continue
        d=G.decode_mesh(g.meshes[i])
        if d['flags']&G.MESH_NO_ZWRITE and indices[i]!='hekwerkfull':
            if indices[i]=='barrier/rail' and 'rail_core' in indices.values():
                continue
        distant=indices[i] in ('mountains','forest')
        pos=[(x,y,2*(base if flat or distant else height(round(x*4),round(y*4),round(z*2)))-z)
             for x,y,z in d['pos']]
        normals=[(x,y,-z) for x,y,z in d['nrm']]
        m=G.build_mesh(g.meshes[i],pos,normals,d['uv1'],d['uv2'] or None,
                       [(c,b,a) for a,b,c in d['tris']],d['sub'])
        n=bytearray(g.nodes[node])
        n[G.NAME_REL:G.NAME_REL+G.NAME_LEN]=f'm_refl_v2_{i:03}'.encode().ljust(G.NAME_LEN,b'\0')
        nodes.append(n);meshes.append(m);mats.append(g.mats[i])
        total+=len(d['tris'])
    g.nodes[4:4]=nodes
    g.meshes[1:1]=meshes
    g.mats[1:1]=mats
    g._bump(len(nodes),'g_reflection')
    g.renumber()
    return len(nodes),total
