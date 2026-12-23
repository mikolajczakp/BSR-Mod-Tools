import tempfile
from pathlib import Path
import scene,route,export_collision,cards

def run():
    old = route.ROOT
    with tempfile.TemporaryDirectory() as tmp:
        name,path,r = next(scene.catalogue())
        route.ROOT = Path(tmp)/'Trasy'
        project = route.Project(path,name,r)
        draft = project.initial
        pairs = list(draft.layout.fence_styles)
        pairs[0] = ('rail','timber')
        draft = draft.update(fence_styles=tuple(pairs),walls=True,fence_style='classic')
        dst = project.save('Mixed',draft)
        world = scene.load(dst,2,r)
        assert world.axis.corridor.layout.fence_styles==tuple(pairs)
        groups = world.pack.groups
        assert ('fence','barrier/rail') in groups and ('fence','barrier/timber') in groups
        print('posts',len(groups['fence','post'])//30)
        assert len(groups['fence','post'])==120
        off = scene.load(project.save('Plain',draft.update(fence_posts=False)),2,r)
        assert ('fence','post') not in off.pack.groups
        assert export_collision.build(world)[0]==export_collision.build(off)[0]
        route.ROOT = old
    for card in cards.CARDS.values():
        assert (card.base()>0)==card.slug.startswith('tent_')

if __name__=='__main__':
    run()
