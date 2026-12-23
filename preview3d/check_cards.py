"""5H.1 integration checks on a private surface and temporary project only."""
import json
from pathlib import Path
import tempfile
import time
import numpy as np
from PySide6.QtCore import QPointF
from PySide6.QtGui import QOffscreenSurface,QOpenGLContext,QImage,QSurfaceFormat
from PySide6.QtWidgets import QApplication
import moderngl as gl
import preview
import scene
import scenery
import paddock
import placements as P
from renderer import Camera,Renderer


def run():
    fmt = QSurfaceFormat()
    fmt.setVersion(3,3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication([])
    app.setStyleSheet(preview.STYLE)
    surf = QOffscreenSurface()
    surf.setFormat(fmt)
    surf.create()
    qt = QOpenGLContext()
    qt.setFormat(fmt)
    assert qt.create() and qt.makeCurrent(surf)
    ctx = gl.create_context(require=330)
    renderer = Renderer(ctx)
    out = preview.LOG/'5h1'
    out.mkdir(exist_ok=True,parents=True)
    size = 1056,594
    target = ctx.simple_framebuffer(size,samples=4)
    output = ctx.simple_framebuffer(size)
    w = scene.load(paddock.layout,2,10.)
    cam = Camera()
    cam.reset(w,size[0]/size[1])
    renderer.upload(w)
    frames = []
    def render(name,layers=scenery.LAYERS):
        renderer.draw(target,size,cam,textured=True,issues=False,layers=layers)
        ctx.copy_framebuffer(output,target)
        pixels = output.read()
        assert ctx.error=='GL_NO_ERROR'
        if name:
            img = QImage(pixels,*size,QImage.Format.Format_RGB888).flipped()
            assert img.save(str(out/(name+'.png')))
        frames.append(name)
        return pixels

    cam.target = np.array([0.,26.,2.])
    cam.yaw,cam.pitch,cam.distance = -.14,-.38,17.
    base = render(None)
    rows = [P.Item(key,(i%3-1)*4.6,22. if i<3 else 26.,0.,facing=True)
            for i,key in enumerate(P.CARDS) if key.startswith('tent_')]
    for i,x in enumerate((-11,-8,-5,0,4,8,11)):
        rows.append(P.Item('tree_oak' if i%2 else 'tree_mbc',x,30.+i%3,0.,facing=True))
    rows = tuple(rows)
    renderer.set_objects(rows)
    assert render('camp')!=base
    hidden = render(None,set(scenery.LAYERS)-{'custom'})
    renderer.set_objects(())
    assert render(None,set(scenery.LAYERS)-{'custom'})==hidden
    for top in (True,False):
        cam.top = top
        for facing in (True,False):
            item = P.Item('tent_adelaar',0.,20.,0.,25.,1.,facing)
            mesh = item.mesh(cam)
            u = mesh[1,:3]-mesh[0,:3]
            v = mesh[5,:3]-mesh[0,:3]
            for a,b,expected in [(.5,.52,0),(.01,.99,-1)]:
                p = mesh[0,:3]+u*a+v*b
                ray = (p-cam.forward*10,cam.forward)
                assert P.select((item,),ray,100.,cam)==expected
            renderer.set_objects((item,))
            assert render(None)!=render(None,set(scenery.LAYERS)-{'custom'})
    paddock.aim(cam)
    for enhanced in (False,True):
        w.pack.images[paddock.MATERIAL] = paddock.atlas(enhanced)
        renderer.upload(w)
        renderer.set_objects(())
        paddock.aim(cam)
        render('paddock_'+str(int(enhanced)))
        paddock.aim(cam,paddock.models()[2])
        render('container_'+str(int(enhanced)))
    with tempfile.TemporaryDirectory() as temp:
        old = preview.LOG
        preview.LOG = Path(temp)
        window = preview.Preview()
        errors = []
        window.error = errors.append
        window.check_gl = lambda:None
        deadline = time.monotonic()+15
        while not window.active and not errors and time.monotonic()<deadline:
            app.processEvents()
            time.sleep(.005)
        assert not errors and window.active and not window.isVisible()
        window.tabs.setCurrentIndex(1)
        ed = window.editor
        path = Path(temp)/'cards.objects.json'
        ed.doc = P.Document(path)
        ed.doc.edit((P.Item('garage',0,0,0),),-1)
        ed.doc.save()
        assert json.loads(path.read_text())['format']=='BSR.objects/1'
        c = window.canvas
        c.camera.top = True
        c.camera.distance = 30
        c.camera.target = np.array([*c.world.axis.pos(5.),c.world.axis.z(5.)])
        center = QPointF(c.width()/2,c.height()/2)
        ed.category.setCurrentIndex(1)
        ed.number.setValue(5)
        ed.library['tree_oak'].click()
        ed.press(center-QPointF(120,0))
        ed.preview_row(center+QPointF(120,0))
        assert len(ed.render[0])==6
        assert len(ed.doc.items)==1
        ed.press(center+QPointF(120,0))
        assert len(ed.doc.items)==6 and ed.views[-1].facing
        assert np.allclose(np.diff([i.x for i in ed.views[1:]]),60*30/c.height())
        ed.back.click()
        assert len(ed.doc.items)==1
        ed.next.click()
        ed.face.click()
        assert not ed.views[-1].facing
        ed.angle.setValue(30)
        ed.scale.setValue(1.5)
        ed.remember()
        ed.paste()
        ed.press(center+QPointF(0,100))
        assert len(ed.views)==7 and ed.views[-1].angle==30
        assert ed.save() and P.Document(path).items==ed.doc.items
        assert json.loads(path.read_text())['format']=='BSR.objects/2'
        assert len(P.Document(path.with_suffix('.json.bak')).items)==1
        window.close()
        preview.LOG = old
    result = dict(gpu=ctx.info['GL_RENDERER'],cards=list(P.CARDS),frames=frames,
                  row=5,undo=True,alpha_pick=True,save_reload=True)
    scene.diag.atomic(out/'results.json',json.dumps(result,indent=2))
    print(result)
    renderer.release()
    target.release()
    output.release()
    qt.doneCurrent()


if __name__=='__main__':
    run()
