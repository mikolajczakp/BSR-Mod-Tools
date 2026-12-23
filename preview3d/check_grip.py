"""5Q lab checks for the installed A/B pair. Read only."""
import numpy as np
import scene
import bsr_fst as F
import check_game_package
import surface_grip as S
import environment
import route
import sculpt


def check():
    a,b = [scene.ROOT/'CustomTracks'/name for name in ('Grip_5Q','Grip_100')]
    def files(path):
        return {p.relative_to(path) for p in path.rglob('*') if p.is_file()}
    assert files(a)==files(b)
    assert {str(p) for p in files(a) if (a/p).read_bytes()!=(b/p).read_bytes()}=={S.FILE,'world.json'}
    m,n = [(d/S.FILE).read_bytes() for d in (a,b)]
    assert m[:8]==n[:8]==b'BSRGRIP1' and m[13:]==n[13:]
    assert list(m[8:13])==[100,82,66,72,100] and n[8:13]==b'ddddd'
    for folder in (a,b):
        check_game_package.check(folder)
    name,path,r = next(row for row in route.catalogue() if row[0]==a.name)
    world = sculpt.Terrain(scene.load(path,2,r),route.paths(path,name)[2]).world
    assert S.encode(world,environment.Environment()) is None
    paint = (a/S.DUST).read_bytes()
    import struct
    magic,w,h,x0,y0,step,nfaces = struct.unpack_from('<8sIIfffI',paint)
    assert magic==b'BSRDUST1' and nfaces==len(world.data)
    cells = np.frombuffer(paint,'u1',offset=32+nfaces).reshape(h,w)
    for y in (-41.5,-34.5):
        assert cells[int((y-y0)/step),int(-x0/step)]==10
    assert not cells[int((-38-y0)/step),int(-x0/step)]
    fst = F.Fst.parse((a/'real80_high.fst').read_bytes())
    kinds = world.data[:,0,3]
    aux = np.array([t.aux for t in fst.tris[:len(kinds)]])
    for key,code in [(0,3),(.25,3),(.375,3),(.125,3),(1,15),(2,14)]:
        assert set(aux[kinds==key])=={code}
    print('A/B OK · identical packets except grip percentages and report')


if __name__=='__main__':
    check()
