"""Invisible Qt and GL tests for the five parametric buildings."""
from pathlib import Path
import tempfile
import time
import json
import numpy as np
from PySide6.QtGui import QOffscreenSurface,QOpenGLContext,QImage,QSurfaceFormat
from PySide6.QtCore import QPointF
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
    out = preview.LOG/'5h2'
    out.mkdir(exist_ok=True,parents=True)
    size = 1056,594
    target = ctx.simple_framebuffer(size,samples=4)
    output = ctx.simple_framebuffer(size)
    w = scene.load(paddock.layout,2,10.)
    cam = Camera()
    cam.reset(w,size[0]/size[1])
    renderer.upload(w)
    frames = []
    def render(name,items,sel=-1):
        renderer.set_objects(tuple(items),sel)
        renderer.draw(target,size,cam,textured=True,issues=False,layers=scenery.LAYERS)
        ctx.copy_framebuffer(output,target)
        pixels = output.read()
        assert ctx.error=='GL_NO_ERROR'
        if name:
            img = QImage(pixels,*size,QImage.Format.Format_RGB888).flipped()
            assert img.save(str(out/(name+'.png')))
        frames.append(name)
        return pixels

    rows = []
    for model,x in zip(P.BUILDINGS,(-30,-16,-2,12,28)):
        item = P.Item(model,x,28.,0.)
        rows.append(item)
        cam.target = np.array([x,28.,item.height*.46])
        cam.yaw,cam.pitch,cam.distance = -.53,-.30,max(item.height,10)*1.95
        original = render(model,[item])
        assert original!=render(None,[item],0)
        assert P.select((item,),(cam.eye,cam.forward),100,cam)==0
        alt = P.replace(item,width=18.,depth=11.,height=16.,floors=5)
        cam.target[2] = 7.5
        cam.distance = 30.
        assert render(model+'_5', [alt])!=original
        for n in (item,alt,P.replace(item,width=5,depth=4,height=2.4,floors=1),
                  P.replace(item,width=60,depth=40,height=72,floors=12)):
            mesh = n.mesh()
            assert np.isfinite(mesh).all()
            assert np.all((mesh[:,3:5]>=0)&(mesh[:,3:5]<=1))
            assert abs(mesh[:,2].max()-n.height)<1
            tri = mesh[:,:3].reshape(-1,3,3)
            assert np.all(np.linalg.norm(np.cross(tri[:,1]-tri[:,0],tri[:,2]-tri[:,0]),axis=1)>1e-7)
    for i,x in enumerate((-39,-23,-9,5,20,39)):
        rows.append(P.Item('tree_oak' if i%2 else 'tree_mbc',x,22.,0.,scale=.93,facing=True))
    cam.target = np.array([0.,21.,5.])
    cam.yaw,cam.pitch,cam.distance = -.22,-.38,49.
    render('district',rows)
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
        path = Path(temp)/'test.objects.json'
        ed.doc = P.Document(path)
        ed.doc.edit((P.Item('garage',0,0,0),P.Item('tree_oak',1,1,0,facing=True)),-1)
        ed.doc.save()
        ed.category.setCurrentIndex(3)
        c = window.canvas
        c.camera.top = True
        c.camera.distance = 60
        c.camera.target = np.array([*c.world.axis.pos(5.),c.world.axis.z(5.)])
        center = QPointF(c.width()/2,c.height()/2)
        for key in P.BUILDINGS:
            assert not ed.library[key].icon().isNull()
        ed.library['school'].click()
        ed.fields['width'].setValue(17)
        ed.fields['depth'].setValue(9)
        ed.fields['floors'].setValue(6)
        ed.fields['height'].setValue(21)
        ed.preview_row(center)
        assert len(ed.render[0])==3 and len(ed.doc.items)==2
        ed.press(center)
        assert ed.views[2].height==21 and ed.views[2].width==17 and ed.views[2].floors==6
        ed.fields['floors'].setValue(3)
        assert ed.views[2].height==10.5
        ed.back.click()
        assert ed.views[2].height==21
        ed.angle.setValue(30)
        ed.remember()
        ed.paste()
        ed.press(center+QPointF(120,0))
        assert ed.views[-1].floors==6 and ed.views[-1].angle==30
        assert ed.save() and P.Document(path).items==ed.doc.items
        assert json.loads(path.read_text())['format']=='BSR.objects/3'
        assert len(P.Document(path.with_suffix('.json.bak')).items)==2
        window.sync_style()
        window.close()
        preview.LOG = old
    result = dict(gpu=ctx.info['GL_RENDERER'],triangles={i.model:len(i.mesh())//3 for i in rows[:5]},
                  frames=len(frames),save_reload=True,dimensions=True,undo=True,copy=True)
    scene.diag.atomic(out/'results.json',json.dumps(result,indent=2))
    print(result)
    renderer.release()
    target.release()
    output.release()
    qt.doneCurrent()


if __name__=='__main__':
    run()
