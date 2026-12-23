"""5P · temporary mixed road, collision indices, paint and report. No installation."""
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
import scene
import route
import sculpt
import export_collision
import world_quality
import bsr_fst as F


def check():
    name,path,r = next(scene.catalogue())
    project = route.Project(path,name,r)
    materials = list(project.initial.layout.surfaces)
    materials[:3] = ['grass','gravel','sand']
    dst = project.save('Mixed5P',project.initial.update(surfaces=tuple(materials)))
    world = scene.load(dst,2,r)
    assert len(world.transitions)==4
    raw,stats = export_collision.build(world,[])
    kinds = world.data[:,0,3]
    aux = np.array([t.aux for t in F.Fst.parse(raw).tris[:len(kinds)]])
    for code,expected in [(0,3),(.125,3),(.25,3),(.375,18),(1,18),(2,18)]:
        assert set(aux[kinds==code])=={expected}
    terrain = route.paths(dst,'Mixed5P')[2]
    doc = sculpt.Terrain(world,terrain)
    for i,mode in enumerate(('both_loam','scree')):
        doc.dab(world.axis.pos(10+i*20),mode,7.,1.)
        doc.finish()
    doc.save()
    other = sculpt.Terrain(world,terrain)
    for field in ('mask','verge'):
        mask = getattr(doc.paint,field)
        assert mask.any() and np.array_equal(mask,getattr(other.paint,field))
    q = world_quality.review('Mixed5P')
    assert q['ai_width']<=q['width'] and q['collision']['sand_as_road']>0
    assert stats['grass_road'] and stats['gravel_as_road']
    print('5P OK · mixed road, terrain, FST, AI and mask',q['n'])


if __name__=='__main__':
    with TemporaryDirectory() as tmp:
        route.ROOT = Path(tmp)/'Trasy'
        check()
