from pathlib import Path
import build7c as base, garage7, import_rv7 as rv
from PySide6.QtGui import QImage
import zipfile,json,hashlib,struct
import numpy as np
game=base.A.ROOT/'BSR_Diagnostics/5X2/Game'
def source(i):
    if i<4:
        key=['rc','bumblebee','chapman','triton'][i]
        name,file=rv.MODELS[key]
        with zipfile.ZipFile(rv.ROOT/'Imports'/file) as z:
            files={Path(s).name.lower():z.read(s) for s in z.namelist() if s.startswith('cars/'+key+'/')}
        read=lambda f:files[f.lower()]
    else:
        name,sub=[('Volken_Turbo','game_files/cars/volken'),('Big_Volt','rvgl_dcpack/cars/bigvolt')][i-4]
        root=Path('C:/Games/Revolt/game/packs')/sub
        read=lambda f:(root/f).read_bytes()
    raw=read('parameters.txt')
    d=rv.parameters(raw)
    img=QImage.fromData(read('car.bmp' if i<4 else Path(d['TPAGE']).name)).convertToFormat(QImage.Format_RGBA8888)
    assert not img.isNull()
    parts={int(k):next(rv.c.meshes(read(Path(v).name),pages=(0,15,17) if i==2 else (0,-1))) for k,v in d['models'].items() if v.lower().endswith('.prm')}
    model,scale=rv.assemble(d,parts,.508)
    return name,raw,d,img,model,scale

from PySide6.QtCore import Qt
def geometry(i,d,m,scale):
    # BSR rotates the wheel nodes around the Expert STD template pivots.
    center=(d['WHEEL 0']['Offset1'][2]+d['WHEEL 3']['Offset1'][2])*scale/2
    sx=.19/abs(m['body'][:,0]).max()
    for k,q in m.items():
        q[:,1]-=center
        q[:,0]*=sx
        q[:,2]*=[1,.77,.88,.84,.93,.72][i]
        q[:,3]/=sx
        q[:,3:6]/=np.maximum(1e-8,np.linalg.norm(q[:,3:6],axis=1)[:,None])
    hubs={}
    if i==1:
        m['body'][:,2]-=.016
        # Identical rim, tread and shoulder construction on all three axles.
        # Reserve a free rectangle of the body atlas for the non-driven middle pair.
        uv=m['body'][:,6:8].reshape(-1,3,2)*256
        assert not np.any(((uv.max(1)>=[16,187]) & (uv.min(1)<[64,235])).all(1))
        m['middle_pair']=np.concatenate([tyre_shape(j,np.array([x,.020,.068]),.068,.036) for j,x in enumerate((-.157,.157))])
        m['middle_pair'][:,6:8]=wheel_uv(m['middle_pair'][:,6:8])
    if i==5:
        m['body'][:,2]+=.014
    for j,key in enumerate(('fl','fr','bl','br')):
        r,w,x={1:((.060 if j<2 else .079),.036 if j<2 else .040,.157),
               3:(.080,.037,.164),5:(.105,.056,.195)}.get(i,(.062,.034 if j<2 else .042,.1595))
        hub=np.array([x if j%2 else -x,.254 if j<2 else -.254,r if i in (1,3,5) else .061])
        m['wheel_'+key]=tyre_shape(j,hub,r,w)
        hubs['wheel_'+key]=hub
    return m,hubs

def tyre_shape(j,hub,r,w):
    tyre=base.tyre(j,hub)
    tyre[:,:3]=hub+(tyre[:,:3]-hub)*[w/(.034 if j<2 else .042),r/.062,r/.062]
    assert abs(tyre[:,2].min())<.002
    return tyre

def wheel_uv(uv):
    return ((uv*256-[0,128])*[44/64,42/128]+[18,190])/256

def rim_patch():
    y,x=np.indices((48,48))
    return atlas()[np.clip(np.rint(128+(y-3)*128/42),0,255).astype(int),
                   np.clip(np.rint((x-2)*64/44),0,255).astype(int)]

def preview(model,rgba):
    # Join both game material pages for the single-texture rotating garage renderer.
    pages=np.ascontiguousarray(np.hstack([rgba,atlas()]))
    img=QImage(pages.data,512,256,2048,QImage.Format_RGBA8888).copy()
    parts={}
    for k,v in model.items():
        a=v.copy()
        a[:,6]=(a[:,6]+int(k.startswith('wheel_')))/2
        a[:,8:11]=1
        parts[k]=a
    return garage7.compile_model(rv.c.glb(parts,img))

def atlas():
    y,x=np.indices((256,256))
    a=np.full((256,256,4),22,np.uint8)
    r=np.hypot(x-32,(y-192)/2)
    spokes=np.cos(6*np.arctan2(y-192,2*(x-32)))
    a[(r<26)&((r>22)|(spokes>.15)|(r<8)),:3]=[174,179,187]
    a[r<4,:3]=[56,56,60]
    a[:,:,3]=255
    return a

def paint(img,color):
    a=img.copy()
    rgb=a[:,:,:3].astype(float)
    l=rgb.mean(2)
    amount=(np.clip((l-18)/42,0,1)*np.clip((248-l)/40,0,1))[:,:,None]
    target=np.array(bytes_to_rgb(color))*np.clip(l/125,.4,1.35)[:,:,None]
    a[:,:,:3]=np.clip(rgb*(1-.83*amount)+target*.83*amount,0,255)
    return a

def bytes_to_rgb(hexcolor):
    return list(bytes.fromhex(hexcolor))

def textures(files,key,a):
    assert a.shape==(256,256,4)
    fsp=base.M.encode_fsp(256,256,7,1,a.tobytes())
    tga=struct.pack('<BBBHHBHHHHBB',0,0,2,0,0,0,0,0,256,256,24,0)+a[::-1,:,2::-1].tobytes()
    for level in ['high','low']:files[f'Data/Maps_{level}/{key}.fsp']=fsp
    for level in ['cars','wheels']:files[f'Data/Maps_{level}/{key}.tga']=tga

def build():
    files={}
    manifest=json.loads((game/'Garage7B/manifest8c.json').read_bytes())
    for k,h in manifest.items():assert hashlib.sha256((game/k).read_bytes()).hexdigest()==h
    for i in range(6):
        if i:
            name,raw,d,img,m,s=source(i)
            if i>=4:
                out=rv.ROOT/name
                out.mkdir(exist_ok=True)
                glb=rv.c.glb(m,img)
                garage7.compile_model(glb)
                for k,v in [('parameters.txt',raw),('physics.json',json.dumps(d,indent=2).encode()),(name+'.glb',glb)]:
                    f=out/k
                    if not f.exists():f.write_bytes(v)
                    assert f.read_bytes()==v
            model,hubs=geometry(i,d,m,s)
            data=base.template(game,model,hubs=hubs)
            img=img.scaled(256,256,Qt.IgnoreAspectRatio,Qt.SmoothTransformation)
            rgba=np.frombuffer(img.bits(),np.uint8).reshape(256,256,4).copy()
            rgba[:,:,3]=255
            if i==1:rgba[187:235,16:64]=rim_patch()
            files[f'Garage7B/race{i}.mesh']=preview(model,rgba)
            data=data.replace(b'7c_bandit_w',f'd8wheel00{i}w'.encode()).replace(b'B7whls',f'D8wh0{i}'.encode())
            textures(files,f'D8wh0{i}',atlas())
        else:
            data=(game/'Data/Cars/car_8c_bandit.fso').read_bytes()
            rgba=np.frombuffer(base.F.decode_fsp_to_rgba(game/'Data/Maps_high/B7body001.fsp')[3],np.uint8).reshape(256,256,4)
        for t,color in enumerate([None,'1ef54c','fa2838','389eff','ffd619','e040ff','30e0e0','ff9a2e','f4f7ff']):
            if not t and not i:continue
            key=f'D8body0{i}{t}'
            model=data.replace(b'B7body001',key.encode()).replace(b'7c_bandit1',f'd8paint0{i}{t}'.encode())
            assert len(model)==len(data) and key.encode() in model and b'7c_bandit1' in data
            files[f'Data/Cars/car_d8x{i}{t}.fso']=model
            skin=paint(rgba,color) if color else rgba
            if i==1:skin[187:235,16:64]=rim_patch()
            textures(files,key,skin)
    for i in range(6):
        src=files[f'Data/Cars/car_d8x{i}0.fso'] if i else (game/'Data/Cars/car_8c_bandit.fso').read_bytes()
        files[f'Data/Cars/menucar_p8d{i}.fso']=src
    previous=json.loads((game/'Garage7B/manifest8da.json').read_bytes())
    for k,v in files.items():
        f=game/k
        if f.exists() and f.read_bytes()!=v:
            assert hashlib.sha256(f.read_bytes()).hexdigest()==previous.get(k),k
    for k,v in files.items():
        f=game/k
        if not f.exists() or f.read_bytes()!=v:
            tmp=f.with_suffix(f.suffix+'.8d1a.tmp')
            with tmp.open('xb') as out:out.write(v)
            tmp.replace(f)
        assert f.read_bytes()==v,k
        manifest[k]=hashlib.sha256(v).hexdigest()
    raw=json.dumps(manifest,indent=2).encode()
    (game/'Garage7B/manifest8db.json').write_bytes(raw)
    print(len(files),sum(map(len,files.values())),hashlib.sha256(raw).hexdigest())
if __name__=='__main__':build()
