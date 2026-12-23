"""Build the isolated 7C test car from the local 7A source archive."""
from pathlib import Path
import sys,struct,json,hashlib
import numpy as np
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import bsr_car7a as A, bsr_fso_geom as G, bsr_minimap as M, bsr_fsp as F

def tyre(index,center):
    # The PRM side cones are for alpha cutouts. Build real shoulders and recessed rim instead.
    side=-1 if index%2==0 else 1
    half=.034 if index<2 else .042
    rim=.045
    out=[]
    def point(x,r,a,hub):
        c,s=np.cos(a),np.sin(a)
        u,v=((32+26*c)/256,(192-52*s)/256) if hub and r else ((32/256,192/256) if hub else (7/256,131/256))
        return [*(center+[x,r*c,r*s]),*( [np.sign(x),0,0] if hub else [0,c,s]),u,v,1,1,1]
    def face(*vs):
        p=np.array(vs)
        if np.cross(p[1,:3]-p[0,:3],p[2,:3]-p[0,:3])@p[:,3:6].mean(0)<0:p=p[::-1]
        out.extend(p)
    rings=[(-half,rim),(-half,.056),(.006-half,.062),(half-.006,.062),(half,.056),(half,rim)]
    for a,b in zip(np.linspace(0,2*np.pi,25)[:-1],np.linspace(0,2*np.pi,25)[1:]):
        for (x,r),(y,t) in zip(rings,rings[1:]):
            p,q,z,w=point(x,r,a,False),point(x,r,b,False),point(y,t,b,False),point(y,t,a,False)
            face(p,q,z);face(p,z,w)
        for x in [side*half,-side*half]:
            face(point(x,0,a,True),point(x,rim,a,True),point(x,rim,b,True))
    return np.array(out)

def corrected(model):
    for i,tag in enumerate(['fl','fr','bl','br']):
        center=np.array([(-1 if i%2==0 else 1)*.1595,.254 if i<2 else -.254,.061])
        old=np.array([(-1 if i%2==0 else 1)*18,42 if i<2 else -42,12 if i<2 else 10])*(.508/84)
        model['wheel_'+tag]=tyre(i,center)
        for name in ['spring_','axle_']:
            p=model[name+tag][:,:3]
            d=np.linalg.norm(p-old,axis=1)
            p+=np.clip(1-d/d.max(),0,1)[:,None]*(center-old)
    model['body'][:,2]-=.012
    return model

def build(game,src,detail=None):
    txt,parts,img=A.read_package(src)
    assert txt==(A.OUT/'parameters.txt').read_bytes().decode('latin1')
    profile=json.loads((A.OUT/'physics.json').read_text())
    model,_=A.assemble(txt,parts,.508)
    assert A.glb(model,img)==(A.OUT/'RC_Bandit.glb').read_bytes() or A.glb(A.assemble(txt,parts,json.loads((A.OUT/'audit.json').read_text())['wheelbase'])[0],img)==(A.OUT/'RC_Bandit.glb').read_bytes()
    corrected(model)
    low={k:v.copy() for k,v in model.items()} if detail else None
    if detail: detail(model)
    data=template(game,model,low)
    rgba=bytes(img.bits())
    fsp=M.encode_fsp(256,256,7,1,rgba)
    tga=struct.pack('<BBBHHBHHHHBB',0,0,2,0,0,0,0,0,256,256,24,0)+np.frombuffer(rgba,np.uint8).reshape(256,256,4)[::-1,:,2::-1].tobytes()
    import garage7
    files={'Garage7B/bandit7ca.mesh':garage7.compile_model(A.glb(model,img)),'Data/Cars/car_7ca_bandit.fso':data}
    if detail:
        files={k.replace('7ca','8c'):v for k,v in files.items()}
    for key in ['B7body001','B7whls']:
        for level in ['high','low']:files[f'Data/Maps_{level}/{key}.fsp']=fsp
        for level in ['cars','wheels']:files[f'Data/Maps_{level}/{key}.tga']=tga
    wheels=[profile[f'WHEEL {i}'] for i in range(4)]
    assert all(w['IsPowered'] and w['EngineRatio']==6500 and w['StaticFriction']==1.5 and w['KineticFriction']==1.45 for w in wheels)
    assert [w['IsTurnable'] for w in wheels]==[True,True,False,False]
    params=[profile['TopEnd']*.005,profile['BODY']['Gravity']*.005,abs(wheels[0]['SteerRatio']),wheels[0]['StaticFriction'],wheels[0]['KineticFriction'],sum(w['EngineRatio'] for w in wheels[:2])/sum(w['EngineRatio'] for w in wheels)]
    files['Garage7B/drive7c.bin']=struct.pack('<6d',*params)
    for k,v in files.items():
        p=game/k
        if not p.exists():
            with p.open('xb') as f:f.write(v)
        assert p.read_bytes()==v,k
    assert F.decode_fsp_to_rgba(game/'Data/Maps_high/B7body001.fsp')[3][::4]==rgba[::4]
    print('7C OK',len(data),params)
    return {k:hashlib.sha256(v).hexdigest() for k,v in files.items()}
def template(game,model,low=None,hubs=None):
    donor=game/'Data/Cars/car_junior_std.fso'
    b=donor.read_bytes()
    s,m,c,d=struct.unpack('<4I',b[-16:])
    at=13+s
    rec=[]
    counts=[]
    for tag in ('body','wheel_fl','wheel_fr','wheel_bl','wheel_br'):
        q=model[tag].copy()
        if tag=='body':
            q=np.concatenate([v for k,v in model.items() if not k.startswith('wheel')])
            q[:,1]+=.254
        else:
            q[:,1]+=.254
        counts.append([])
        assert struct.unpack_from('<H',b,at+8)[0]==4
        for i in range(4):
            if i==2 and low:
                q=low[tag].copy() if tag!="body" else np.concatenate([v for k,v in low.items() if not k.startswith("wheel")])
                q[:,1]+=.254
            counts[-1].append(len(q)//3)
            shared=96 if i else 0
            hdr=bytes(shared)+b[at:at+156-shared]
            n=G.mesh_size_from_header(hdr)-shared
            if tag!='body' and not i:
                orig=np.array(G.decode_mesh(b[at:at+n])['pos'])
                center=(orig.min(0)+orig.max(0))/2
                p=q[:,:3]
                assert np.allclose((p.min(0)+p.max(0))/2,center if hubs is None else hubs[tag]+[0,.254,0],atol=.002)
            at+=n
            tri=np.arange(len(q)).reshape(-1,3)
            pts=q[tri,:3]
            normal=np.cross(pts[:,1]-pts[:,0],pts[:,2]-pts[:,0])
            flip=(normal*q[tri,3:6].mean(1)).sum(1)<0
            tri[flip]=tri[flip,::-1]
            record=G.build_mesh(hdr,q[:,:3],q[:,3:6],q[:,6:8],None,tri.tolist())
            check=G.decode_mesh(record)
            assert np.allclose(check['pos'],q[:,:3]) and np.allclose(check['uv1'],q[:,6:8])
            rec.append(record[shared:])
    mesh=b''.join(rec)+b[at:13+s+m]
    tail=b[13+s+m:-16]
    for old,new in [(b'rcalfamapr',b'7c_bandit1'),(b'Material #1\0',b'7c_bandit_w\0'),(b'RCcoupe01.tga',b'B7body001.tga'),(b'wheels.tga',b'B7whls.tga')]:
        assert old in tail and len(old)==len(new)
        tail=tail.replace(old,new)
    data=b[:13+s]+mesh+tail+struct.pack('<4I',s,len(mesh),c,d)
    class Blob:
        def read_bytes(self):return data
    groups=A.inspect_car(Blob())
    assert groups[:5]==counts and groups[5:]==A.inspect_car(donor)[5:]
    return data

if __name__=='__main__':
    game=A.ROOT/'BSR_Diagnostics/5X2/Game'
    assert (game/'e4.lab').read_bytes()==b'5S4E4'
    files=build(game,Path(sys.argv[1]))
    (game/'Garage7B/manifest7ca.json').write_text(json.dumps(files,indent=2))


