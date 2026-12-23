"""V2 verge, grass, advertising gate, fence and lake tests. Private GPU context."""
import json
import tempfile
from pathlib import Path
import numpy as np
import moderngl as gl
from PySide6.QtGui import QOffscreenSurface,QOpenGLContext,QImage,QSurfaceFormat
from PySide6.QtWidgets import QApplication
import scene
import preview
import route
import placements as P
import arches
from sculpt import Terrain
from renderer import Camera,Renderer
from environment import preset


def run():
    fmt = QSurfaceFormat()
    fmt.setVersion(3,3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication([])
    out = preview.LOG/'5m'
    out.mkdir(exist_ok=True,parents=True)
    name,path,radius = next(scene.catalogue())
    surf = QOffscreenSurface()
    surf.setFormat(fmt)
    surf.create()
    qt = QOpenGLContext()
    qt.setFormat(fmt)
    assert qt.create() and qt.makeCurrent(surf)
    ctx = gl.create_context(require=330)
    renderer = Renderer(ctx)
    target = ctx.simple_framebuffer((1200,675),samples=4)
    output = ctx.simple_framebuffer(target.size)
    cam = Camera()
    def render(label):
        renderer.draw(target,target.size,cam,textured=True,issues=False,layers=preview.LAYERS,environment=preset('Pogórze'))
        ctx.copy_framebuffer(output,target)
        raw = output.read()
        assert QImage(raw,*target.size,QImage.Format.Format_RGB888).flipped().save(str(out/(label+'.png')))
        assert ctx.error=='GL_NO_ERROR'
        return raw
    with tempfile.TemporaryDirectory() as temp:
        route.ROOT = Path(temp)/'Trasy'
        project = route.Project(path,name,radius)
        materials = list(project.initial.layout.surfaces)
        materials[0:2] = ['grass','gravel']
        images = set()
        for style in ('classic','rail','stripe','timber'):
            draft = project.initial.update(surfaces=tuple(materials),fence_style=style)
            dst = project.save(style,draft)
            world = scene.load(dst,2,radius)
            assert world.axis.corridor.layout.fence_style==style and not world.pack.missing
            assert len(world.transitions)==3 and np.any(world.data[:,0,3]==.375)
            cam.reset(world,16/9)
            cam.target = np.array([-16.,-11.,1.4])
            cam.distance,cam.pitch,cam.yaw = 16.,-.39,-.9
            renderer.upload(world)
            images.add(hash(render(style)))
        assert len(images)==4
        terrain = route.paths(dst,'timber')[2]
        doc = Terrain(world,terrain)
        axis = world.axis
        s = 14.
        xy = axis.pos(s)
        verge = axis.offset(s,world.cross_section[0]/2+.26)
        ray = (np.array([*verge,50]),np.array([0.,0.,-1.]))
        assert doc.pick(ray) is None and doc.pick(ray,True) is not None
        doc.dab(verge,'both_gravel',9.,1.)
        doc.finish()
        assert doc.paint.verge.any()
        gate = arches.snap(P.Item('arch_red',0,0,0),world,np.array([*xy,axis.z(s)]))
        assert np.allclose([gate.x,gate.y],xy,atol=.02)
        assert gate.scale*6.47>=world.cross_section[0]
        objects = P.Document(route.paths(dst,'timber')[0])
        objects.edit((gate,),0)
        objects.save()
        assert P.Document(objects.path).items==(gate,)
        for x,y,r in [(-23,4,8),(-14,6,9),(-7,4,5),(-15,12,6)]:
            doc.dab((x,y),'down',r,1.)
            doc.dab((x,y),'sand',r+1,.9)
        doc.finish()
        doc.before = doc.snapshot()
        doc.paint.level = 1.15
        for x,y,r in [(-23,4,7),(-14,6,8),(-7,4,4),(-15,12,5)]:
            doc.dab((x,y),'water',r,1.)
        doc.finish()
        wet = doc.paint.water.copy()
        doc.dab((-14,6),'drain',3.,1.)
        doc.finish()
        assert not np.array_equal(doc.paint.water,wet)
        doc.history(False)
        assert np.array_equal(doc.paint.water,wet)
        doc.save()
        restored = Terrain(world,terrain)
        assert restored.paint.level==1.15 and np.array_equal(wet,restored.paint.water)
        assert np.array_equal(doc.paint.verge,restored.paint.verge)
        surface = P.Surface(restored.world)
        group = [gate]
        for key,x,y in [('oak3d',-30,9),('poplar3d',-26,13),('spruce3d',-6,13),
                        ('bush',-25,10),('bush',-28,8),('bush',-5,10),('bush',-11,14),
                        ('spruce3d',-4,10),('orchard3d',-1,5),('bsr_camp',-32,17)]:
            group.append(surface.ground(P.Item(key,x,y,0.)))
        renderer.upload(restored.world)
        renderer.set_objects(tuple(group))
        cam.target = np.array([-17.,-3.,1.45])
        cam.distance,cam.pitch,cam.yaw = 35.,-.54,1.
        wet_view = render('lake')
        restored.paint.level = -50
        assert render('dry')!=wet_view
        restored.paint.level = 1.15
        cam.target = np.array([*xy,axis.z(s)+1.55])
        cam.distance,cam.pitch,cam.yaw = 13.,-.19,1.22
        render('gate')
        import check_nature
        check_nature.verify(restored.world,gate,group,renderer,cam,render,Path(temp))
        print('5M OK',len(images),'fences',len(world.transitions),'transitions',gate)
        scene.diag.atomic(out/'results.json',json.dumps(dict(fences=4,transitions=3,gate=True,water=True,undo=True,save_reload=True)))
    renderer.release()
    target.release()
    output.release()
    qt.doneCurrent()


if __name__=='__main__':
    run()
