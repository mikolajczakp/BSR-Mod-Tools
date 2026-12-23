"""Bit-exact E4 FSP acceleration, scoped to a single offline compiler."""
import struct
from contextlib import contextmanager, ExitStack
from unittest.mock import patch
from functools import lru_cache
import numpy as np
import bsr_fsp as F
import bsr_minimap as MM
from bsr_crypto import BSR_XOR_KEY

def xor(data, offset=0):
    a=np.frombuffer(data,dtype='u1').copy()
    tail=a[offset:]
    n=len(tail)//16*16
    key=np.frombuffer(BSR_XOR_KEY,dtype='u1')
    tail[:n].reshape(-1,16)[:] ^= key
    tail[n:] ^= key[:len(tail)-n]
    return a.tobytes()

def rle(data,bpp):
    # Repeats split at 128. A remaining singleton starts a literal packet.
    p=np.frombuffer(data,dtype='V'+str(bpp))
    if not len(p): return b''
    bounds=np.r_[0,np.flatnonzero(p[:-1]!=p[1:])+1,len(p)]
    starts=np.flatnonzero(np.diff(bounds)>1)
    out=bytearray()
    def literal(i,j):
        for k in range(i,j,128):
            end=min(j,k+128)
            out.append(end-k-1)
            out.extend(data[k*bpp:end*bpp])
    last=0
    for i,j in zip(bounds[starts].tolist(),bounds[starts+1].tolist()):
        literal(last,i)
        px=data[i*bpp:(i+1)*bpp]
        n,rest=divmod(j-i,128)
        if n: out.extend((b'\xff'+px)*n)
        if rest>1:
            out.append(127+rest)
            out.extend(px)
        last=j-int(rest==1)
    literal(last,len(p))
    return bytes(out)

def encode(w,h,fmt,flags,rgba):
    a=np.frombuffer(rgba,'u1').reshape(w*h,4)
    if fmt in (7,11):
        px=a[:,[2,1,0,3][:F.FMT_BPP[fmt]]].tobytes()
    else:
        r,g,b,alpha=a.T.astype('<u2')
        if fmt==5: v=((alpha>>4)<<12)|((r>>4)<<8)|((g>>4)<<4)|(b>>4)
        elif fmt==4: v=((alpha>>7)<<15)|((r>>3)<<10)|((g>>3)<<5)|(b>>3)
        elif fmt==2: v=((r>>3)<<11)|((g>>2)<<5)|(b>>3)
        else: raise ValueError(fmt)
        px=v.tobytes()
    payload=xor(rle(px,F.FMT_BPP[fmt]))
    return struct.pack('<5I',w,h,fmt,flags,len(payload))+payload

def decode(path):
    raw=path.read_bytes()
    w,h,fmt,_,_=struct.unpack_from('<5I',raw)
    bpp=F.FMT_BPP[fmt]
    px=F._rle_decode(xor(raw[20:]),bpp,w*h)
    a=np.empty((w*h,4),'u1')
    a[:,3]=255
    if fmt in (7,11):
        a[:,[2,1,0,3][:bpp]]=np.frombuffer(px,'u1').reshape(-1,bpp)
    else:
        v=np.frombuffer(px,'<u2')
        bits={5:(4,4,4,4),2:(5,6,5),4:(5,5,5,1)}[fmt]
        shift=0
        for c,n in zip((2,1,0,3),bits):
            mask=(1<<n)-1
            a[:,c]=((v>>shift)&mask)*255//mask
            shift+=n
    return w,h,fmt,a.tobytes()

def headers(layout,ring,masks,data,out_dir):
    # wet.maps consumes only format and flags before replacing every lightmap.
    import bsr_track_gen as T
    for lod in ('Maps_high','Maps_low'):
        dest=out_dir/lod/layout.donor
        dest.mkdir(parents=True,exist_ok=True)
        for name in T.LIGHTMAP_FILES.values():
            with (data/lod/layout.donor/name).open('rb') as f:
                (dest/name).write_bytes(f.read(20))
    return ['5T3: deferred lightmaps']

@contextmanager
def compiler(E):
    with ExitStack() as stack:
        for obj,name,fn in [(F,'xor_transform',xor),(F,'_rle_encode',rle),
                (F,'decode_fsp_to_rgba',decode),(MM,'encode_fsp',encode),
                (E.wet,'encode_fsp',lru_cache(6)(encode)),
                (E.T,'write_lightmaps',headers)]:
            stack.enter_context(patch.object(obj,name,fn))
        yield
