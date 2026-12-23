"""5L mixed terrain and scenery. No visible window, no project writes."""
from pathlib import Path
import tempfile
import numpy as np
import moderngl as gl
from PySide6.QtGui import QOffscreenSurface,QOpenGLContext,QImage,QSurfaceFormat
from PySide6.QtWidgets import QApplication
import scene
import preview
import placements as P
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
    out = preview.LOG/'5l'
    out.mkdir(exist_ok=True,parents=True)
    name,path,radius = next(scene.catalogue())
    source = scene.load(path,2,radius)
    with tempfile.TemporaryDirectory() as temp:
        dst = Path(temp)/'test.terrain.json'
        doc = Terrain(source,dst)
        surface = P.Surface(doc.world)
        group = []
        def place(key,x,y,angle=0,scale=1.,**kw):
            item = surface.ground(P.Item(key,x,y,0.,angle,scale,**kw),strict=True)
            assert item is not None
            group.append(item)
        place('bsr_pit',-15,4)
        place('bsr_snacks',-30,4,-12)
        place('bsr_podium',-27,-3,75)
        place('bsr_arcade',-24.8,1,-18)
        place('evmc_office',-10,15,-8,floors=4,height=12)
        place('evmc_light',-28,19,4)
        for i in range(3):
            place('bsr_drum',-9+i*.72,.8)
            place('bsr_car',-20+i*1.6,-.6,20+i*10)
        for tree,points in [
                ('poplar3d',[(-36,8),(-34,10),(-23,10),(-19,10),(-3,9)]),
                ('orchard3d',[(-35,0),(-5,3),(-1,5)]),
                ('spruce3d',[(-38,6),(-39,12),(-17,11),(0,10),(4,7),(3,3)])]:
            for x,y in points:
                place(tree,x,y)
                place('bush',x-1,y-1)
        objects = P.Document(Path(temp)/'test.objects.json')
        objects.edit(tuple(group),0)
        objects.save()
        assert P.Document(objects.path).items==tuple(group)
        surf = QOffscreenSurface()
        surf.setFormat(fmt)
        surf.create()
        qt = QOpenGLContext()
        qt.setFormat(fmt)
        assert qt.create() and qt.makeCurrent(surf)
        ctx = gl.create_context(require=330)
        renderer = Renderer(ctx)
        renderer.upload(doc.world)
        renderer.set_objects(tuple(group))
        target = ctx.simple_framebuffer((1200,675),samples=4)
        output = ctx.simple_framebuffer(target.size)
        cam = Camera()
        cam.reset(doc.world,16/9)
        cam.target = np.array([-19.,2.,3.])
        cam.distance,cam.pitch,cam.yaw = 37.,-.41,.33
        def render(label,season='Pogórze'):
            renderer.draw(target,target.size,cam,textured=True,issues=False,layers=preview.LAYERS,environment=preset(season))
            ctx.copy_framebuffer(output,target)
            raw = output.read()
            assert QImage(raw,*target.size,QImage.Format.Format_RGB888).flipped().save(str(out/(label+'.png')))
            assert ctx.error=='GL_NO_ERROR'
            return raw
        original = render('before')
        for mode,a,b,r in [('earth',(-37,6),(-32,-5),2.7),('sand',(-35,-3),(-27,-3),3.7),
                           ('gravel',(-30,4),(-3,4),4.6),('gravel',(-5,4),(-1,13),2.1),
                           ('concrete',(-23,3),(-7,3),3.2),('concrete',(-23,-.5),(-8,-.5),3.4)]:
            for point in np.linspace(a,b,24):
                doc.dab(point,mode,r,1.)
        doc.finish()
        painted = render('paddock')
        assert painted!=original
        doc.dab((-16.,-.7),'earth',2.,1.)
        doc.finish()
        assert render('patch')!=painted
        doc.history(False)
        assert render('undo_patch')==painted
        doc.history(False)
        assert render('restored')==original
        doc.history(True)
        doc.save()
        copy = Terrain(source,dst)
        assert np.array_equal(copy.paint.mask,doc.paint.mask)
        renderer.upload(copy.world)
        assert render('reloaded')==painted
        render('winter','Zima')
        render('autumn','Jesień')
        print('5L OK',len(group),'objects',len(doc.paint.saved),'samples',dst.stat().st_size,'bytes')
        renderer.release()
        target.release()
        output.release()
        qt.doneCurrent()


if __name__=='__main__':
    run()
