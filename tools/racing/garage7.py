"""7B: compile local 7A GLBs for the menu only, never touch Data/Cars."""
import hashlib
import json
import logging
from pathlib import Path
import re
import struct
import numpy as np
from PySide6.QtGui import QImage

SOURCE=Path(__file__).resolve().parents[3]/'BSR_AI_WORKSPACE/CAR_PROJECTS'
KEY=re.compile('[A-Za-z0-9_-]{1,32}')
VERSION=b'BSG1'

def check(ok):
    if not ok:
        raise ValueError('unsupported 7A model')

def compile_model(raw):
    magic,v,size,n,kind=struct.unpack_from('<4sIIII',raw)
    check((magic,v,size,kind)==(b'glTF',2,len(raw),0x4e4f534a) and n<=2000000)
    doc=json.loads(raw[20:20+n])
    length,sig=struct.unpack_from('<I4s',raw,20+n)
    check(sig==b'BIN ' and length==len(raw)-28-n and len(doc['images'])==1)
    data=memoryview(raw)[28+n:]
    def view(i):
        d=doc['bufferViews'][i]
        a=d.get('byteOffset',0)
        b=a+d['byteLength']
        check(0<=a<b<=length and not d.get('byteStride') and d['buffer']==0)
        return data[a:b]
    def attr(i,width):
        a=doc['accessors'][i]
        check(a['componentType']==5126 and a['type']=='VEC'+str(width)
              and not a.get('byteOffset') and 'sparse' not in a)
        return np.frombuffer(view(a['bufferView']),'<f4').reshape(a['count'],width)
    png=bytes(view(doc['images'][0]['bufferView']))
    check(png[:8]==b'\x89PNG\r\n\x1a\n' and max(struct.unpack_from('>2I',png,16))<=1024)
    image=QImage.fromData(png,'PNG').convertToFormat(QImage.Format_RGBA8888)
    w,h=image.width(),image.height()
    check(0<w<=1024 and 0<h<=1024)
    parts=[]
    total=0
    for node in doc['nodes']:
        check(not set(node).intersection(('rotation','scale','matrix','children')))
        prim,=doc['meshes'][node['mesh']]['primitives']
        check('indices' not in prim and prim.get('mode',4)==4)
        ids=prim['attributes']
        p=attr(ids['POSITION'],3)+np.array(node.get('translation',[0,0,0]))
        total+=len(p)
        check(len(p)%3==0 and 0<total<=30000)
        norm=attr(ids['NORMAL'],3)
        color=attr(ids['COLOR_0'],3)
        # GLB Y-up to BSR Z-up. Bake soft workshop light, keep UVs.
        light=.72+.38*np.maximum(0,norm@[.26,.87,-.42])
        parts.append(np.column_stack([p[:,0],-p[:,2],p[:,1],attr(ids['TEXCOORD_0'],2),
                                      np.maximum(0,color)**(1/2.2)*light[:,None]]))
    a=np.concatenate(parts)
    check(np.isfinite(a).all() and np.abs(a).max()<100)
    xyz=a[:,:3]
    xyz-=(xyz.min(0)+xyz.max(0))/2
    radius=np.linalg.norm(xyz,axis=1).max()
    check(radius>.001)
    xyz/=radius
    return VERSION+struct.pack('<HHI',w,h,total)+a.astype('<f4').tobytes()+bytes(image.bits())

def prepare(P,source=SOURCE):
    cache=P.GAME/'Garage7B'
    cache.mkdir(exist_ok=True)
    entries=[]
    for f in sorted(source.glob('*/*.glb'),key=lambda p:(p.stem!='RC_Bandit',p.stem)):
        if f.stem!=f.parent.name or not KEY.fullmatch(f.stem):
            continue
        try:
            check(f.stat().st_size<=12000000)
            raw=f.read_bytes()
            key=hashlib.sha256(VERSION+raw).hexdigest()
            dst=cache/(key+'.mesh')
            blob=compile_model(raw)
            if not dst.exists() or dst.read_bytes()!=blob:
                P.write(dst,blob)
            entries.append(f.stem+' '+key+'\n')
        except (ValueError,TypeError,KeyError,IndexError,struct.error,OSError,OverflowError) as e:
            logging.warning('7B skipped %s %s',f.name,e)
    P.write(cache/'catalog.txt',''.join(entries).encode('ascii'))
    logging.info('7B garage entries=%s',len(entries))
    return len(entries)
