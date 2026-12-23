"""5T4 keeps the E4 native menu contract. Only the private compiler changes."""
import sys,hashlib,os
from pathlib import Path
HERE=Path(__file__).resolve().parent

import start as T
import layers
from watch import Watch
S=T.S
installed=False
def install():
    global installed
    if installed:return
    installed=True
    T.configure(T.LAB)
    original=S.map_builder.build
    dependencies=S.dependencies
    fingerprint=None
    observer=None
    def signature(root):
        nonlocal fingerprint,observer
        code=tuple(S.digest(f) for f in (HERE/'layers.py',HERE/'loader.py',HERE/'codec.rs',HERE/'watch.py',
             HERE/'prepare.py',*(HERE/n for n in ('start.py','store.py','fast_fsp.py'))))
        if observer is not None:
            if fingerprint and fingerprint[:2]==(root,code) and observer.clean():
                return fingerprint[2]
            observer.close()
        observer=Watch([root/'Data',root/'BSR_ModTools',root/'!Backup_oem/Data'])
        version=dependencies(root)
        # Donor meshes and scenery are also read from the protected OEM tree.
        original=root/'!Backup_oem'/'Data'
        h=hashlib.sha256()
        for sub in ('Tracks','Maps_high','Maps_low'):
            for directory,dirs,files in os.walk(original/sub):
                dirs.sort()
                for name in sorted(files):
                    if not name.lower().endswith(('.fsp','.fso','.fst','.bin')):continue
                    p=Path(directory)/name
                    h.update(p.relative_to(original).as_posix().encode()+b'\0')
                    with p.open('rb') as f:h.update(hashlib.file_digest(f,'sha256').digest())
        version=layers.key(version,h.hexdigest())
        for p in (HERE/'layers.py',HERE/'loader.py',HERE/'codec.rs',root/'Data/weather.bin'):
            if p.exists():version=layers.key(version,S.digest(p))
        if observer.handles and not observer.clean():
            raise RuntimeError('Zmiana zasobów podczas odczytu. Ponów import.')
        fingerprint=(root,code,version)
        return version
    S.dependencies=signature
    def build(package,target,label,key,conditions=None):
        version=getattr(S,'snapshot',None) or signature(T.P.ROOT)
        with layers.active(T,package,version):
            return original(package,target,label,key,conditions)
    S.map_builder.build=build
    identity=S.identity
    def remember(entry,deps):
        S.snapshot=deps
        return identity(entry,deps)
    S.identity=remember

def main():
    install()
    if '--file' in sys.argv:
        i=sys.argv.index('--file')
        path=Path(sys.argv[i+1]).resolve()
        if path.parent not in (T.L.MAPS,T.L.MAPS/'Library'):raise ValueError(path)
        entry=T.L.inspect_map(path)
        catalog=T.P.visible_entries(T.L.catalog()[0])
        if [e.file.resolve() for e in catalog if e.project==entry.project]!=[path]:
            raise ValueError('Powtórzona nazwa projektu lub kopia trasy')
        sys.argv[i:i+2]=['--map',entry.project]
    T.main()
