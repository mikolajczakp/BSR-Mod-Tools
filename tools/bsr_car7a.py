"""7A. Offline RC Bandit importer. Never install assets in the game."""
import json, math, re, struct, sys, zipfile
from pathlib import Path
import numpy as np
from PySide6.QtCore import Qt,QBuffer,QByteArray,QIODevice
from PySide6.QtGui import QImage
import bsr_fso_geom as G

ROOT=Path(__file__).resolve().parents[2]
CARS=ROOT/'Data/Cars'
OUT=ROOT/'BSR_AI_WORKSPACE/CAR_PROJECTS/RC_Bandit'
POLY=struct.Struct('<Hh4H4I8f')

def require(cond,why):
    if not cond: raise ValueError(why)

def inspect_car(p):
    data=p.read_bytes()
    nodes,size,materials,footer=struct.unpack('<4I',data[-16:])
    start=13+nodes
    require(data.startswith(G.PREFIX) and start+size+materials+footer+16==len(data),p)
    pos=start
    groups=[]
    while pos<start+size:
        require(data[pos:pos+8]==G.SIG[:8],p)
        count=struct.unpack_from('<H',data,pos+8)[0]
        require(count in (1,4),p)
        lod=[]
        for i in range(count):
            shared=96 if i else 0
            h=bytes(shared)+data[pos:pos+156-shared]
            length=G.mesh_size_from_header(h)-shared
            require(pos+length<=start+size,p)
            d=G.decode_mesh(h[:shared]+data[pos:pos+length])
            require(all(max(f)<len(d['pos']) for f in d['tris']),p)
            lod.append(len(d['tris']))
            pos+=length
        groups.append(lod)
    require(pos==start+size,p)
    return groups

def meshes(data,pages=(0,)):
    off=0
    while off<len(data):
        f,n=struct.unpack_from('<HH',data,off)
        off+=4
        require(f and n and off+60*f+24*n<=len(data),'PRM size')
        faces=list(POLY.iter_unpack(data[off:off+60*f]))
        off+=60*f
        v=np.frombuffer(data,'<f4',count=6*n,offset=off).reshape(-1,6).astype(float)
        off+=24*n
        require(np.isfinite(v).all(),'PRM vertex')
        rows=[]
        for r in faces:
            require(r[1] in pages,'Unexpected texture page')
            for tri in ([(0,2,1),(0,3,2)] if r[0]&1 else [(0,2,1)]):
                for i in tri:
                    idx=r[2+i]
                    require(idx<n,'PRM index')
                    col=r[6+i]
                    rows.append([*v[idx],*r[10+i*2:12+i*2],*((col>>k&255)/255 for k in (16,8,0))])
        a=np.array(rows)
        require(np.isfinite(a).all(),'PRM UV')
        yield a

def read_package(src):
    with zipfile.ZipFile(src) as z:
        def read(name):
            path='cars/rc/'+name
            info=z.getinfo(path)
            require(info.file_size<=2000000 and z.namelist().count(path)==1,path)
            return z.read(info)
        txt=read('parameters.txt').decode('latin1')
        require(re.search(r'Name\s+"RC Bandit"',txt),'Expected RC Bandit')
        parts={n:list(meshes(read(n+'.prm'))) for n in
               ['body','wheelfl','wheelfr','wheelbl','wheelbr','axle','spring','pin']}
        bmp=read('car.bmp')
        require(bmp[:2]==b'BM' and struct.unpack_from('<ii',bmp,18)==(256,256),'texture')
        img=QImage.fromData(bmp,'BMP').convertToFormat(QImage.Format_RGBA8888)
        require(not img.isNull(),'BMP')
        pixels=np.frombuffer(img.bits(),np.uint8).reshape(256,256,4)
        pixels[(pixels[:,:,:3]==0).all(2),3]=0
        return txt,parts,img

def assemble(txt,parts,base):
    def offset(kind,i,field='Offset'):
        block=re.search(r'(?im)^\s*'+kind+r'\s+'+str(i)+r'\s*\{([^}]+)',txt)[1]
        return np.fromstring(re.search(r'(?im)^\s*'+field+r'\s+([^;\r\n]+)',block)[1],sep=' ')
    # Match the BSR wheelbase. Keep the donor's visual proportions and separate pivots.
    wheels=[offset('WHEEL',i,'Offset1') for i in range(4)]
    scale=base/(wheels[0][2]-wheels[2][2])
    model={}
    def add(name,a):
        q=a.copy()
        q[:,:3]=q[:,[0,2,1]]*[scale,scale,-scale]
        q[:,2]+=19*scale
        q[:,3:6]=q[:,[3,5,4]]*[1,1,-1]
        nn=q[:,3:6]
        nn/=np.maximum(1e-10,np.linalg.norm(nn,axis=1)[:,None])
        nn[np.linalg.norm(nn,axis=1)<.9]=[0,0,1]
        model[name]=q
    add('body',parts['body'][0])
    for i,tag in enumerate(['fl','fr','bl','br']):
        w=wheels[i]
        a=parts['wheel'+tag][0].copy()
        a[:,:3]+=w
        add('wheel_'+tag,a)
        for part,axis in [('spring',1),('axle',2)]:
            start=offset(part,i)
            vec=w-start
            length=np.linalg.norm(vec)
            d=vec/length
            u=np.cross(d,[0,0,1])
            u/=np.linalg.norm(u)
            v=np.cross(d,u)
            mat=np.array([u,d,-v] if axis==1 else [u,v,d])
            a=parts[part][0].copy()
            a[:,axis]=(a[:,axis]-a[:,axis].min())*length/np.ptp(a[:,axis])
            a[:,:3]=a[:,:3]@mat+start
            a[:,3:6]=a[:,3:6]@mat
            add(part+'_'+tag,a)
    return model,scale

def glb(model,img):
    buf=bytearray()
    views=[];access=[];nodes=[];items=[]
    def block(b):
        views.append(dict(buffer=0,byteOffset=len(buf),byteLength=len(b)))
        buf.extend(b)
        buf.extend(bytes(-len(buf)%4))
        return len(views)-1
    def attr(a):
        v=np.ascontiguousarray(a,dtype='<f4')
        access.append(dict(bufferView=block(v.tobytes()),componentType=5126,count=len(v),
                           type='VEC'+str(v.shape[1]),min=v.min(0).tolist(),max=v.max(0).tolist()))
        return len(access)-1
    for name,q in model.items():
        p=q[:,[0,2,1]]*[1,1,-1]
        n=q[:,[3,5,4]]*[1,1,-1]
        pivot=np.median(p,axis=0) if name.startswith('wheel') else np.zeros(3)
        if name.startswith('wheel'):pivot[1:]=(p[:,1:].min(0)+p[:,1:].max(0))/2
        nodes.append(dict(name=name,mesh=len(items),translation=pivot.tolist()))
        attrs=dict(POSITION=attr(p-pivot),NORMAL=attr(n),TEXCOORD_0=attr(q[:,6:8]),COLOR_0=attr(q[:,8:11]**2.2))
        items.append(dict(name=name,primitives=[dict(attributes=attrs,material=0)]))
    ba=QByteArray();stream=QBuffer(ba);stream.open(QIODevice.WriteOnly)
    require(img.save(stream,'PNG'),'PNG')
    doc=dict(asset=dict(version='2.0',generator='BSR 7A'),scene=0,scenes=[dict(nodes=list(range(len(nodes))))],
             nodes=nodes,meshes=items,bufferViews=views,accessors=access,
             images=[dict(bufferView=block(bytes(ba)),mimeType='image/png')],
             textures=[dict(source=0)],buffers=[dict(byteLength=len(buf))],
             materials=[dict(name='Bandit',doubleSided=True,alphaMode='MASK',pbrMetallicRoughness=dict(
                 metallicFactor=0,roughnessFactor=.65,baseColorTexture=dict(index=0)))])
    j=json.dumps(doc,separators=(',',':')).encode()
    j+=b' '*(-len(j)%4)
    return struct.pack('<4sIIII',b'glTF',2,28+len(j)+len(buf),len(j),0x4e4f534a)+j+struct.pack('<I4s',len(buf),b'BIN ')+buf

def preview(model,img,out):
    # Orthographic software render, no window or GPU required.
    tex=np.frombuffer(img.bits(),np.uint8).reshape(img.height(),img.width(),4)
    h,w=960,1560
    a=np.concatenate(list(model.values()))
    eye=np.array([.78,.53,.36]); eye/=np.linalg.norm(eye)
    right=np.cross([0,0,1],eye);right/=np.linalg.norm(right)
    cam=np.array([right,np.cross(right,eye),eye])
    p=a[:,:3]@cam.T
    scale=min(w*.85/np.ptp(p[:,0]),h*.75/np.ptp(p[:,1]))
    p[:,:2]=(p[:,:2]-(p[:,:2].max(0)+p[:,:2].min(0))/2)*scale+[w/2,h/2]
    depth=np.full((h,w),-np.inf)
    y,x=np.ogrid[:h,:w]
    rgb=np.zeros((h,w,3),np.uint8)
    rgb[:]=np.clip(1-0.18*y[:,:,None]/h-.45*np.exp(-((x-w/2)/(w*.32))**2-((y-h*.73)/(h*.14))**2)[:,:,None],0,1)*[225,233,240]
    for tri,q in zip(p.reshape(-1,3,3),a.reshape(-1,3,11)):
        x0,y0=tri[:,:2].min(0).astype(int)
        x1,y1=tri[:,:2].max(0).astype(int)+1
        Y,X=np.mgrid[y0:y1,x0:x1]
        m=np.stack([X.ravel(),Y.ravel(),np.ones(X.size)],1)
        basis=np.column_stack([tri[:,:2],np.ones(3)])
        if abs(np.linalg.det(basis))<.0001:continue
        bc=m@np.linalg.inv(basis)
        take=(bc>=-1e-6).all(1)
        xx=X.ravel()[take];yy=Y.ravel()[take];bc=bc[take]
        z=bc@tri[:,2]
        pt=bc@q
        uv=np.clip(pt[:,6:8]*img.width(),0,img.width()-1).astype(int)
        color=tex[uv[:,1],uv[:,0]]
        vis=(color[:,3]>0)&(z>depth[yy,xx])
        light=.72+.38*np.maximum(0,pt[:,3:6]@[.26,.42,.87])
        col=color[:,:3]*pt[:,8:11]*light[:,None]
        rgb[yy[vis],xx[vis]]=np.clip(col[vis],0,255)
        depth[yy[vis],xx[vis]]=z[vis]
    require(QImage(rgb.data,w,h,3*w,QImage.Format_RGB888).scaledToWidth(780,Qt.SmoothTransformation).save(str(out)),'preview')

def dry_run(model):
    """Test five replacement mesh groups in memory. No material binding or installation."""
    results={}
    for prefix in ('car','menucar'):
        p=CARS/(prefix+'_expert_std.fso')
        b=p.read_bytes()
        s,m,c,d=struct.unpack('<4I',b[-16:])
        at=13+s
        records=[]
        for tag in ('body','wheel_fl','wheel_fr','wheel_bl','wheel_br'):
            a=model[tag]
            if tag=='body':
                a=np.concatenate([q for k,q in model.items() if not k.startswith('wheel')])
            count=struct.unpack_from('<H',b,at+8)[0]
            for i in range(count):
                shared=96 if i else 0
                hdr=bytes(shared)+b[at:at+156-shared]
                at+=G.mesh_size_from_header(hdr)-shared
                tris=np.arange(len(a)).reshape(-1,3).tolist()
                rec=G.build_mesh(hdr,a[:,:3],a[:,3:6],a[:,6:8],None,tris)
                decoded=G.decode_mesh(rec)
                require(np.allclose(decoded['pos'],a[:,:3]) and np.allclose(decoded['uv1'],a[:,6:8]),tag)
                records.append(rec[shared:])
        mesh=b''.join(records)+b[at:13+s+m]
        draft=b[:13+s]+mesh+b[13+s+m:-16]+struct.pack('<4I',s,len(mesh),c,d)
        class Memory:
            def read_bytes(self):return draft
        check=inspect_car(Memory())
        require(check[5:]==inspect_car(p)[5:],'auxiliary mesh mismatch')
        results[p.name]=check[:5]
    return results

def verify(data):
    magic,v,size,n,kind=struct.unpack_from('<4sIIII',data)
    require((magic,v,size,kind)==(b'glTF',2,len(data),0x4e4f534a),'GLB header')
    doc=json.loads(data[20:20+n])
    length,sig=struct.unpack_from('<I4s',data,20+n)
    require(sig==b'BIN ' and length==len(data)-28-n,'GLB binary')
    raw=data[28+n:]
    for view in doc['bufferViews']:
        require(view['byteOffset']%4==0 and view['byteOffset']+view['byteLength']<=length,'GLB bounds')
    for mesh in doc['meshes']:
        attrs=mesh['primitives'][0]['attributes']
        require(len({doc['accessors'][i]['count'] for i in attrs.values()})==1,'attribute length')
    view=doc['bufferViews'][doc['images'][0]['bufferView']]
    require(not QImage.fromData(raw[view['byteOffset']:view['byteOffset']+view['byteLength']],'PNG').isNull(),'PNG data')

def main(src):
    OUT.mkdir(exist_ok=True,parents=True)
    stats={p.name:inspect_car(p) for p in CARS.glob('*car_*.fso')}
    g=G.GeomFso.load(CARS/'menucar_expert_std.fso')
    def mid(name):
        pts=np.array(G.decode_mesh(g.meshes[g.mesh_of(g.find(name))])['pos'])
        return (pts.max(0)+pts.min(0))/2
    base=float(mid('m_whl_lf')[1]-mid('m_whl_lr')[1])
    txt,parts,img=read_package(src)
    model,scale=assemble(txt,parts,base)
    preview(model,img,OUT/'preview.png')
    binary=glb(model,img)
    verify(binary)
    (OUT/'RC_Bandit.glb').write_bytes(binary)
    info=dict(bsr=stats,dry_run=dry_run(model),prm={k:[len(l)//3 for l in v] for k,v in parts.items()},
              scale=scale,wheelbase=base,triangles=sum(len(a)//3 for a in model.values()))
    (OUT/'audit.json').write_text(json.dumps(info,indent=2))
    print(len(stats),info['triangles'],base)
if __name__=='__main__':
    main(Path(sys.argv[1]))
