"""V2 height, sponsor fit, styles and isolated FST export on temporary projects."""
from pathlib import Path
import json
import tempfile
import numpy as np
import moderngl as gl
from PySide6.QtGui import QOffscreenSurface,QOpenGLContext,QImage,QSurfaceFormat
from PySide6.QtWidgets import QApplication
import scene
import preview
import route
import export_collision
from route_editor import RouteEditor
from renderer import Camera,Renderer
from environment import preset
from sculpt import Terrain


def run():
    fmt = QSurfaceFormat()
    fmt.setVersion(3,3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication([])
    out = preview.LOG/'5o1'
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
    target = ctx.simple_framebuffer((960,540),samples=4)
    output = ctx.simple_framebuffer(target.size)
    cam = Camera()
    results = []
    with tempfile.TemporaryDirectory() as temp:
        route.ROOT = Path(temp)/'Trasy'
        project = route.Project(path,name,radius)
        win = preview.Preview()
        dlg = RouteEditor(win,project,preview.Loader,lambda *a,**kw:None)
        for i,(style,height) in enumerate([('ranch',.3),('mesh',4.),('ranch',.9),('mesh',1.65)]):
            dlg.fence_style.activated.emit(dlg.styles.index(style))
            dlg.fence_height.setValue(height)
            dst = project.save('Trial'+str(i),dlg.state)
            world = scene.load(dst,2,radius)
            assert not world.pack.missing and world.axis.corridor.layout.fence_height==height
            fences = world.pack.groups['fence','barrier/'+style].reshape(-1,6,9)
            heights = fences[:,0,2]-fences[:,5,2]+scene.v1.GROUND_Z
            assert abs(heights.max()-height)<.0001
            assert world.pack.counts['ad']>0
            for (layer,material),values in world.pack.groups.items():
                if layer=='ad':
                    boards = values.reshape(-1,6,9)
                    assert np.allclose(boards[:,5,2]-boards[:,0,2],min(1.28,.64*(height+.015)/1.215))
            doc = Terrain(world,dst.with_suffix('.terrain.json'))
            doc.dab((-16.,8.),'up',6.,.4)
            doc.finish()
            raw,stats = export_collision.build(doc.world)
            parsed = export_collision.F.Fst.parse(raw)
            assert stats['fence_triangles']==2*len(fences)
            tris = [t for t in parsed.tris if t.aux==scene.v1.FENCE_INDEX]
            assert np.array_equal(np.array([parsed.tri_points(t)[:2] for t in tris[::2]]),fences[:,:2,:3])
            results.append(dict(style=style,height=height,ads=world.pack.counts['ad'],queries=stats['queries']))
            cam.reset(world,16/9)
            cam.target = np.array([-16.,-11.,1.4])
            cam.distance,cam.pitch,cam.yaw = 16.,-.39,-.9
            renderer.upload(doc.world)
            renderer.draw(target,target.size,cam,textured=True,issues=False,layers=preview.LAYERS,environment=preset('Pogórze'))
            ctx.copy_framebuffer(output,target)
            rgb = output.read()
            assert QImage(rgb,*target.size,QImage.Format.Format_RGB888).flipped().save(str(out/(style+str(i)+'.png')))
            assert ctx.error=='GL_NO_ERROR'
    renderer.release()
    target.release()
    output.release()
    qt.doneCurrent()
    scene.diag.atomic(out/'fences.json',json.dumps(results,indent=2))
    print(results)


if __name__=='__main__':
    run()
