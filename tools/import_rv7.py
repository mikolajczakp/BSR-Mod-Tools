"""Offline local catalog. Keep native Re-Volt inputs separate from BSR geometry."""
from pathlib import Path
import json,re,zipfile,hashlib,sys
import numpy as np
from PySide6.QtGui import QImage
import bsr_car7a as c

ROOT=c.OUT.parent
MODELS={'rc':('RC_Bandit','rc.zip'),'bumblebee':('Bumblebee','bumblebee.zip'),
        'chapman':('Chapman','chapman-v1.1.zip'),'triton':('Triton','triton.zip')}

def parameters(raw):
    lines=[line.split(';')[0].strip() for line in raw.decode('latin1').splitlines()]
    result={}
    block=result
    def number(x):
        if x.lower() in ('true','false'):return x.lower()=='true'
        try:return float(x)
        except ValueError:return x.strip('"')
    for line in lines:
        if not line or line=='{':continue
        if line=='}':
            block=result
            continue
        if line.endswith('{'):
            section=' '.join(line[:-1].split())
            block=result[section]={}
            continue
        k,*v=line.replace(',',' ').split()
        if k.upper()=='MODEL':
            result.setdefault('models',{})[v[0]]=v[1].strip('"').replace('\\','/')
        elif k.lower()=='name':result[k]=line.split('"')[1]
        elif k[0] in '-.0123456789':
            block['Inertia'].extend(map(float,[k,*v]))
        else:
            c.require(k not in block,k)
            block[k]=number(v[0]) if len(v)==1 else list(map(number,v))
    c.require(len(result['BODY']['Inertia'])==9,'Inertia')
    for i in range(4):
        for key in ('Grip','EngineRatio','Radius','Offset1','Offset2','SteerRatio'):
            c.require(key in result[f'WHEEL {i}'],key)
        for key in ('Stiffness','Damping'):
            c.require(key in result[f'SPRING {i}'],key)
    return result

def assemble(data,parts,base):
    wheels=[data[f'WHEEL {i}'] for i in range(4)]
    w=[np.array(d['Offset1']) for d in wheels]
    scale=base/(w[0][2]-w[-1][2])
    ground=max(d['Radius']+d['Offset1'][1] for d in wheels)
    model={}
    def add(name,a):
        q=a.copy()
        q[:,:3]=q[:,[0,2,1]]*[scale,scale,-scale]
        q[:,2]+=ground*scale
        q[:,3:6]=q[:,[3,5,4]]*[1,1,-1]
        nn=q[:,3:6]
        nn/=np.maximum(1e-10,np.linalg.norm(nn,axis=1)[:,None])
        nn[np.linalg.norm(nn,axis=1)<.9]=[0,0,1]
        model[name]=q
    add('body',parts[0])
    if data['Name']=='Chapman':
        add('softtop',parts[3])
    for i,tag in enumerate(['fl','fr','bl','br']):
        a=parts[int(wheels[i]['ModelNum'])].copy()
        a[:,:3]+=w[i]
        add('wheel_'+tag,a)
        if data['Name']=='Chapman':
            a=parts[4].copy()
            start=np.array(data[f'AXLE {i}']['Offset'])
            vec=w[i]-start
            d=vec/np.linalg.norm(vec)
            u=np.cross(d,[0,0,1]);u/=np.linalg.norm(u)
            mat=np.array([u,np.cross(d,u),d])
            a[:,:3]=a[:,:3]@mat+start
            a[:,3:6]=a[:,3:6]@mat
            add('axle_'+tag,a)
    return model,float(scale)

def convert(key,src):
    name,file=MODELS[key]
    out=ROOT/name
    out.mkdir(exist_ok=True)
    with zipfile.ZipFile(src) as z:
        def read(f):
            f='cars/'+key+'/'+f
            c.require(z.namelist().count(f)==1 and z.getinfo(f).file_size<4000000,f)
            return z.read(f)
        raw=read('parameters.txt')
        hull=read('hull.hul')
        data=parameters(raw)
        c.require(data['Name']==name.replace('_',' '),name)
        if key=='rc':
            txt,parts,img=c.read_package(src)
            model,scale=c.assemble(txt,parts,.508)
        else:
            img=QImage.fromData(read('car.bmp')).convertToFormat(QImage.Format_RGBA8888)
            c.require((img.width(),img.height())==(512,512),'texture')
            if key!='chapman':
                pixels=np.frombuffer(img.bits(),np.uint8).reshape(512,512,4)
                pixels[(pixels[:,:,:3]==0).all(2),3]=0
            parts={int(k):next(c.meshes(read(Path(v).name),pages=(0,15,17) if key=='chapman' else (0,)))
                   for k,v in data['models'].items() if v.lower().endswith('.prm')}
            model,scale=assemble(data,parts,.508)
            binary=c.glb(model,img)
            c.verify(binary)
            c.preview(model,img,out/'preview.png')
            (out/(name+'.glb')).write_bytes(binary)
        check=c.dry_run(model)
        (out/'parameters.txt').write_bytes(raw)
        (out/'hull.hul').write_bytes(hull)
        (out/'physics.json').write_text(json.dumps(data,indent=2,allow_nan=False))
        return dict(name=name,source=file,sha256=hashlib.sha256(src.read_bytes()).hexdigest(),
                    url=None if key=='rc' else 'https://www.revoltworld.net/dl/'+key+'/',
                    visual_scale=scale,geometry_test=check,simulation='source-only')

if __name__=='__main__':
    items=[]
    for key,(name,file) in MODELS.items():
        items.append(convert(key,Path(sys.argv[1]) if key=='rc' else ROOT/'Imports'/file))
        print(name,'OK')
    (ROOT/'catalog.json').write_text(json.dumps(items,indent=2))
