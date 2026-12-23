"""Exercise the actual Racing compiler in an empty temporary cache."""
from pathlib import Path
import sys,tempfile,shutil
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'tools/racing'))
import editor_cache as C
import runpy
command = runpy.run_path(str(C.L.ROOT/'BSR_Diagnostics/5T4/editor.py'))['command']
cmd = command(C.L.MAPS/'Oval_01.bsrmap')
assert Path(cmd[-2])==Path(C.__file__) and '--play' not in cmd
assert command(C.L.ROOT/'outside.bsrmap') is None

with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    C.launch.install()
    src = C.L.MAPS/'Oval_01.bsrmap'
    C.T.LAB = root
    C.T.configure(root)
    C.L.MAPS = root/'CustomTracks'
    C.L.MAPS.mkdir()
    target = C.L.MAPS/src.name
    shutil.copyfile(src,target)
    assert C.warm(target)=='BUILD'
    assert C.warm(target)=='RESTORE'
    print('Racing world · BUILD → RESTORE OK')
