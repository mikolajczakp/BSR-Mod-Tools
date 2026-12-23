"""Build player-only assets from the locally supplied RC Bandit and RVGL WAV."""
from pathlib import Path
import math
import hashlib
import json
import wave
import numpy as np
import build7c

# Existing Bandit atlas. Sample rubber, graphite, steel and polished metal.
DARK=(121,38)
RUBBER=(33,191)
STEEL=(203,111)
LIGHT=(215,186)

def vertex(p,n,uv):
    return [*p,*n,uv[0]/256,uv[1]/256,1,1,1]

def quad(out,a,b,c,d):
    for tri in ((a,b,c),(a,c,d)):
        q=np.array(tri)
        n=np.cross(q[1,:3]-q[0,:3],q[2,:3]-q[0,:3])
        if n@n<1e-18:
            continue
        out.extend(q if n@q[:,3:6].mean(0)>0 else q[::-1])

def wheel(center,half):
    # Lathed shoulder, recessed dish and stepped hub. Keep original contact radius.
    out=[]
    angles=np.linspace(0,2*math.pi,25)
    profile=[(0,.061),(.004,.061),(.006,.059),(.008,.061),
             (half-.009,.061),(half-.003,.059),(half,.054),(half,.044),
             (half-.002,.043),(half-.006,.040),(half-.007,.014),
             (half-.003,.010),(half-.003,0)]
    for side in (-1,1):
        for i,((x,r),(y,t)) in enumerate(zip(profile,profile[1:])):
            nx,radial=r-t,y-x
            length=math.hypot(nx,radial)
            def point(z,radius,a):
                c,s=math.cos(a),math.sin(a)
                uv=(32+26*c*radius/.044,192-52*s*radius/.044) if i>=8 else (RUBBER if i in (0,3,4,7) else DARK)
                return vertex(center+[side*z,radius*c,radius*s],
                              [side*nx/length,c*radial/length,s*radial/length],uv)
            for a,b in zip(angles,angles[1:]):
                quad(out,point(x,r,a),point(x,r,b),point(y,t,b),point(y,t,a))
    return np.array(out)

def tube(points,radius,color):
    out=[]
    prev=None
    for p,d in zip(points,np.gradient(points,axis=0)):
        d=d/np.linalg.norm(d)
        e=np.cross(d,[0,1,0])
        e/=np.linalg.norm(e)
        f=np.cross(d,e)
        normals=[e*math.cos(a)+f*math.sin(a) for a in np.linspace(0,2*math.pi,5)]
        ring=[vertex(p+radius*n,n,color) for n in normals]
        if prev is not None:
            for j in range(len(ring)-1):
                quad(out,prev[j],prev[j+1],ring[j+1],ring[j])
        prev=ring
    return np.array(out)

def detail(model):
    for i,k in enumerate(("fl","fr","bl","br")):
        sign=(-1,1)[i%2]
        y=.254 if i<2 else -.254
        half=.034 if i<2 else .042
        center=np.array([sign*.1595,y,.061])
        model["wheel_"+k]=wheel(center,half)
        # Angled coil around a shock shaft, anchored just inside each wheel.
        top=np.array([sign*.047,y,.163])
        bottom=center-[sign*(half+.003),0,0]
        axis=bottom-top
        v=np.cross(axis,[0,1,0])
        v/=np.linalg.norm(v)
        turn=np.linspace(0,8*math.pi,33)
        path=[top+axis*(.08+.84*a/turn[-1])+.010*(v*math.sin(a)+np.array([0,math.cos(a),0])) for a in turn]
        model["spring_"+k]=np.concatenate([tube(path,.0022,LIGHT),tube([top,bottom],.0045,STEEL)])
        model["axle_"+k]=np.concatenate([tube([[sign*.034,y+dy,.069],center],.005,DARK) for dy in (-.033,.033)])
    for p in model.values():
        assert np.isfinite(p).all()
    print("triangles",sum(len(p)//3 for p in model.values()))

def build(src,sound):
    game=build7c.A.ROOT/"BSR_Diagnostics/5X2/Game"
    assert (game/"e4.lab").read_bytes()==b"5S4E4"
    with wave.open(str(sound)) as w:
        assert w.getparams()[:4]==(1,2,22050,24408) and w.getcomptype()=="NONE"
        pcm=w.readframes(w.getnframes())
        assert len(pcm)==48816
    files=build7c.build(game,src,detail)
    # Native BSR lookup falls back from .fsw to .wav. Standard PCM with no metadata.
    key="Data/Audio/B8moto.wav"
    import io
    buf=io.BytesIO()
    with wave.open(buf,"wb") as w:
        w.setparams((1,2,22050,0,"NONE","not compressed"))
        w.writeframes(pcm)
    path=game/key
    if not path.exists():
        path.write_bytes(buf.getvalue())
    assert path.read_bytes()==buf.getvalue() and not path.with_suffix(".fsw").exists()
    files[key]=hashlib.sha256(path.read_bytes()).hexdigest()
    manifest=game/"Garage7B/manifest8c.json"
    manifest.write_bytes(json.dumps(files,indent=2).encode())
    print(hashlib.sha256(manifest.read_bytes()).hexdigest())

if __name__=="__main__":
    import sys
    build(*map(Path,sys.argv[1:]))
