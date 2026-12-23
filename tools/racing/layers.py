"""Derived layers in a private bounded store. No pickle or links to installed tracks."""
import ctypes as C
from contextlib import contextmanager, ExitStack, closing
from unittest.mock import patch
from collections import Counter
import json, hashlib, sqlite3, time, zlib, logging
from pathlib import Path
import numpy as np

HERE=Path(__file__).resolve().parent
last={}
def sha(b):return hashlib.sha256(b).hexdigest()
def key(*parts):return sha(json.dumps(parts,sort_keys=True,allow_nan=False).encode())

def native(stack,F):
    path=HERE.parents[1]/'modmenu/target/bsr_codec.dll'
    if not path.exists() or sha(path.read_bytes())!='7318e21722a2bb6bf9e6dc220d3ae0767ef6f17cecc83b524de9099ffe34233d':
        logging.warning('FSP Python fallback')
        return
    dll=C.CDLL(str(path))
    for fn in (dll.pack,dll.unpack):
        fn.argtypes=[C.c_char_p,C.c_size_t,C.c_void_p,C.c_size_t,C.c_size_t]
        fn.restype=C.c_size_t
    old=F._rle_decode
    def unpack(data,bpp,n):
        data=bytes(data)
        if not 0<n*bpp<=64*1024**2:return old(data,bpp,n)
        out=C.create_string_buffer(n*bpp)
        if dll.unpack(data,len(data),out,len(out),bpp)!=len(out):return old(data,bpp,n)
        return out.raw
    def pack(data,bpp):
        if not data:return b''
        data=bytes(data)
        out=C.create_string_buffer(2*len(data))
        n=dll.pack(data,len(data),out,len(out),bpp)
        if not n:raise ValueError('FSP pack')
        return out[:n]
    import fast_fsp
    for module,attr,fn in [(fast_fsp,'rle',pack),(F,'_rle_encode',pack),(F,'_rle_decode',unpack)]:
        stack.enter_context(patch.object(module,attr,fn))

class Layers:
    def __init__(self,db,version):
        self.db=db
        self.version=version
        self.stats=Counter()
        db.executescript('''PRAGMA auto_vacuum=FULL;
          CREATE TABLE IF NOT EXISTS part(id TEXT PRIMARY KEY,checksum TEXT,info TEXT,at INTEGER);
          CREATE TABLE IF NOT EXISTS payload(id TEXT PRIMARY KEY,data BLOB);
          CREATE TABLE IF NOT EXISTS link(owner TEXT,id TEXT,PRIMARY KEY(owner,id));''')

    def get(self,name,k,make):
        ident=key(self.version,name,k)
        row=self.db.execute('SELECT checksum,info FROM part WHERE id=?',(ident,)).fetchone()
        if row:
            try:
                if sha(row[1].encode())!=row[0]:raise ValueError
                info,refs=json.loads(row[1])
                result={}
                for file,h in refs.items():
                    data=self.db.execute('SELECT data FROM payload WHERE id=?',(h,)).fetchone()
                    if not data:raise ValueError
                    raw=zlib.decompress(data[0])
                    if sha(raw)!=h:raise ValueError
                    result[file]=raw
                self.db.execute('UPDATE part SET at=? WHERE id=?',(time.time_ns(),ident))
                self.stats[name+'_hit']+=1
                return info,result
            except (ValueError,zlib.error,TypeError,KeyError):
                logging.warning('Invalid layer %s',name)
                self.db.execute('DELETE FROM payload WHERE id IN (SELECT id FROM link WHERE owner=?)',(ident,))
        self.stats[name+'_build']+=1
        info,result=make()
        refs={file:sha(raw) for file,raw in result.items()}
        text=json.dumps([info,refs],allow_nan=False)
        self.db.execute('REPLACE INTO part VALUES (?,?,?,?)',(ident,sha(text.encode()),text,time.time_ns()))
        self.db.execute('DELETE FROM link WHERE owner=?',(ident,))
        for file,h in refs.items():
            self.db.execute('INSERT OR IGNORE INTO link VALUES(?,?)',(ident,h))
            if not self.db.execute('SELECT 1 FROM payload WHERE id=?',(h,)).fetchone():
                self.db.execute('INSERT INTO payload VALUES(?,?)',(h,zlib.compress(result[file],1)))
        return info,result

    def trim(self,limit=512*1024**2):
        while True:
            self.db.execute('DELETE FROM payload WHERE id NOT IN (SELECT id FROM link)')
            if self.db.execute('SELECT coalesce(sum(length(data)),0) FROM payload').fetchone()[0]<=limit:break
            old=self.db.execute('SELECT id FROM part ORDER BY at LIMIT 1').fetchone()
            if not old:break
            self.db.execute('DELETE FROM link WHERE owner=?',old)
            self.db.execute('DELETE FROM part WHERE id=?',old)

    def files(self,name,k,out,fn):
        # Record only writes made by this pass, including nested texture hits.
        write=Path.write_bytes
        captured={}
        def save(p,data):
            if p.is_relative_to(out):captured[p.relative_to(out).as_posix()]=bytes(data)
            return write(p,data)
        def make():
            with patch.object(Path,'write_bytes',save):
                return fn(),captured
        info,blobs=self.get(name,k,make)
        if blobs is not captured:
            for rel,raw in blobs.items():
                p=out/rel
                if Path(rel).drive or Path(rel).root or '..' in Path(rel).parts or ':' in rel:
                    raise ValueError(rel)
                p.parent.mkdir(parents=True,exist_ok=True)
                p.write_bytes(raw)
        return info

@contextmanager
def active(T,package,version):
    global last
    d1=T.S.map_builder.d1
    E=d1.E
    with closing(sqlite3.connect(T.P.LAB/'layers.sqlite')) as db,db,ExitStack() as stack:
        cache=Layers(db,version)
        native(stack,E.FSP)
        def bind(obj,attr,fn):stack.enter_context(patch.object(obj,attr,fn))
        parts=package[1]
        layout,objects,environment,terrain=[sha(parts.get(n,b'')) for n in T.L.bsrmap.LAYERS]
        orig=E.sculpt.Paint.restore
        def paint(self,samples):
            if self.version or not samples:return orig(self,samples)
            buffers=(self.mask,self.water,self.verge)
            def make():
                orig(self,samples)
                return self.region,{str(i):a.tobytes() for i,a in enumerate(buffers)}
            region,data=cache.get('paint',key(self.origin.tolist(),self.step,self.mask.shape,samples),make)
            if not self.version:
                for i,a in enumerate(buffers):a[:]=np.frombuffer(data[str(i)],'u1').reshape(a.shape)
                self.samples=list(samples)
                self.region=region
                self.version=1
        bind(E.sculpt.Paint,'restore',paint)
        # One validated source throughout map_builder.build, including its private rename.
        load=E.scene.load
        worlds={}
        def scene(path,v,r):
            if not isinstance(path,Path) or sha(path.read_bytes())!=layout:return load(path,v,r)
            if (v,r) not in worlds:worlds[v,r]=load(path,v,r)
            return worlds[v,r]
        bind(E.scene,'load',scene)
        sculpt=E.sculpt.Terrain
        terrains={}
        def surface(source,path):
            token=(id(source),sha(path.read_bytes()) if path.exists() else None)
            if token not in terrains:terrains[token]=sculpt(source,path)
            return terrains[token]
        bind(E.sculpt,'Terrain',surface)
        collision=E.export_collision.build
        def obstacles(world,items=None,physics=False):
            def make():
                raw,stats=collision(world,items,physics)
                return stats,{'fst':raw}
            stats,data=cache.get('collision',key(layout,objects,terrain,physics),make)
            return data['fst'],stats
        bind(E.export_collision,'build',obstacles)
        mesh=E.assets.mesh
        def instance(item):
            def make():
                a=mesh(item)
                return (a.shape,str(a.dtype)),{'mesh':a.tobytes()}
            (shape,dtype),data=cache.get('object',key(E.asdict(item)),make)
            if dtype not in ('float32','float64'):raise ValueError(dtype)
            return np.frombuffer(data['mesh'],dtype=dtype).reshape(shape)
        bind(E.assets,'mesh',instance)
        mini=E.T.write_minimap
        def minimap(root,l,a,data,out):
            return cache.files('mini',layout,out,lambda:mini(root,l,a,data,out))
        bind(E.T,'write_minimap',minimap)
        wet=E.wet.maps
        def maps(folder,roads,frame,files,*,snow_kinds=None):
            k=key(sha(roads.tobytes()),list(map(float,frame)),files,
                  None if snow_kinds is None else sha(snow_kinds.tobytes()))
            return cache.files('wet',k,folder,lambda:wet(folder,roads,frame,files,snow_kinds=snow_kinds))
        bind(E.wet,'maps',maps)
        def image_pass(obj,attr):
            fn=getattr(obj,attr)
            def images(out,stem,image,*args):
                k=key(stem,args,image.shape,str(image.dtype),sha(image.tobytes()))
                return cache.files(attr,k,out,lambda:fn(out,stem,image,*args))
            bind(obj,attr,images)
        image_pass(E,'texture')
        image_pass(d1,'write_pair')
        geometry=E.geometry
        def build_geometry(world,items,out,env,terrain_pass):
            params=E.asdict(env)
            # The car shadow gain is applied after geometry, to the raw mask.
            params.pop('car_shadow',None)
            k=key(layout,objects,terrain,params,terrain_pass.conditions)
            def make():
                visual,car=geometry(world,items,out,env,terrain_pass)
                return [visual,car.hex(),terrain_pass.origin.tolist(),terrain_pass.scale.tolist()]
            visual,mask,origin,scale=cache.files('geometry',k,out,make)
            terrain_pass.origin=np.array(origin)
            terrain_pass.scale=np.array(scale)
            return visual,bytes.fromhex(mask)
        bind(E,'geometry',build_geometry)
        check=d1.check_game_package.check
        def validate(folder,*args,**kwargs):
            # Byte-identical pairs carry precisely the same meshes and collisions.
            unique={}
            for lod in E.T.LODS:
                pair=tuple(T.L.digest(folder/f'real80_{lod}.{ext}') for ext in ('fst','fso'))
                unique.setdefault(pair,lod)
            with patch.object(E.T,'LODS',tuple(unique.values())),patch.object(E.export_collision,'build',collision):
                return check(folder,*args,**kwargs)
        bind(d1.check_game_package,'check',validate)
        yield
        cache.trim()
        last=dict(cache.stats)
        logging.info('LAYERS %s',last)
