"""Verify local track props, produce a contact sheet and library thumbnails offscreen."""
from pathlib import Path
import json
import tempfile
import numpy as np
import moderngl as gl
from PySide6.QtCore import Qt,QPointF
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QImage,QPainter,QColor,QFont,QOpenGLContext,QOffscreenSurface,QSurfaceFormat
import scene
import preview
import placements as P
import track_props as T
from environment import preset
from renderer import Renderer,Camera


def run():
    fmt = QSurfaceFormat()
    fmt.setVersion(3,3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication([])
    out = preview.LOG/'5k'
    out.mkdir(exist_ok=True,parents=True)
    icons = out/'icons'
    icons.mkdir(exist_ok=True)
    window = preview.Preview()
    panel = window.editor
    panel.search.setText('de sluis')
    assert {k for k in T.ASSETS if not panel.library[k].isHidden()}=={k for k,a in T.ASSETS.items() if a.track=='de_sluis'}
    panel.search.clear()
    name,path,radius = next(scene.catalogue())
    world = scene.load(path,2,radius)
    items = tuple(P.Item(k,0.,0.,240.) for k in T.ASSETS)
    with tempfile.TemporaryDirectory() as tmp:
        dst = Path(tmp)/'layout.objects.json'
        doc = P.Document(dst)
        doc.edit(items,0)
        doc.history(False)
        assert not doc.items
        doc.history(True)
        doc.save()
        assert P.Document(dst).items==items
        panel.log = lambda *args,**kwargs:None
        panel.bind(Path(tmp)/'trial.json','Trial',world)
        canvas = window.canvas
        canvas.world = world
        canvas.camera.reset(world,1.6)
        canvas.camera.top = True
        window.tabs.setCurrentIndex(1)
        center = QPointF(canvas.width()/2,canvas.height()/2)
        panel.category.setCurrentIndex(5)
        panel.library['bsr_pit'].click()
        panel.preview_row(center)
        assert len(panel.render[0])==1 and not panel.doc.items
        panel.press(center)
        assert panel.views[0].model=='bsr_pit'
        panel.number.setValue(3)
        panel.library['bsr_drum'].click()
        panel.press(center)
        panel.press(center+QPointF(15,0))
        assert len(panel.views)==4
        panel.back.click()
        assert len(panel.views)==1
        panel.next.click()
        assert panel.save() and P.Document(panel.doc.path).items==panel.doc.items
    surf = QOffscreenSurface()
    surf.setFormat(fmt)
    surf.create()
    qt = QOpenGLContext()
    qt.setFormat(fmt)
    assert qt.create() and qt.makeCurrent(surf)
    ctx = gl.create_context(require=330)
    renderer = Renderer(ctx)
    renderer.upload(world)
    cam = Camera()
    cam.reset(world,1.6)
    target = ctx.simple_framebuffer((512,320),samples=4)
    buf = ctx.simple_framebuffer(target.size)
    sheet = QImage(1000,((len(items)+3)//4)*200,QImage.Format.Format_RGB32)
    sheet.fill(QColor('#121c27'))
    report = {}
    for i,item in enumerate(items):
        a = T.ASSETS[item.model]
        panel.category.setCurrentIndex(5+a.group)
        assert not panel.library[item.model].isHidden()
        data = item.mesh()
        assert np.isfinite(data).all() and np.isclose(data[:,2].min(),item.z)
        assert np.allclose(np.ptp(data[:,:3],axis=0),a.bounds,atol=.00006)
        renderer.set_objects((item,))
        w,d,h = a.bounds
        cam.target = np.array([item.x,item.y,item.z+h*.48])
        cam.distance = max(h*1.65,max(w,d)*1.12)+min(w,d)*.4
        cam.pitch = -.29
        cam.yaw = (.51 if w>d else 1.05)
        if item.model in ('bsr_club','bsr_hut','bsr_container'):
            cam.yaw += np.pi
        renderer.draw(target,target.size,cam,textured=True,issues=False,layers={'custom'})
        ctx.copy_framebuffer(buf,target)
        raw = buf.read()
        img = QImage(raw,*buf.size,QImage.Format.Format_RGB888).flipped()
        assert ctx.error=='GL_NO_ERROR'
        assert img.scaled(128,80,Qt.AspectRatioMode.IgnoreAspectRatio,Qt.TransformationMode.SmoothTransformation).save(str(icons/(item.model+'.png')))
        painter = QPainter(sheet)
        x,y = i%4*250+5,i//4*200+5
        painter.drawImage(x,y,img.scaledToWidth(240,Qt.TransformationMode.SmoothTransformation))
        painter.setFont(QFont('Segoe UI',10))
        painter.setPen(QColor('#eaf1fa'))
        painter.drawText(x+3,y+168,a.label)
        painter.setFont(QFont('Segoe UI',9))
        painter.setPen(QColor('#7ae2c1'))
        painter.drawText(x+3,y+185,a.track+'   /   '+str(len(data)//3)+' trójk.')
        painter.end()
        report[item.model]=dict(track=a.track,nodes=a.nodes,triangles=len(data)//3,maps=[k for k,_ in T.load(item.model)[0]])
    assert sheet.save(str(out/'library.png'))
    # Assemble an in-memory example with mixed materials and repeated models.
    surface = P.Surface(world)
    group = []
    def place(key,x,y,angle=0,scale=1.):
        item = surface.ground(P.Item(key,x,y,0.,angle,scale),strict=True)
        assert item is not None
        group.append(item)
    place('bsr_pit',-15,4)
    place('bsr_snacks',-30,4,-12)
    place('bsr_podium',-27,-3,75)
    place('bsr_arcade',-24.8,1,-18)
    place('bsr_cabin',-4,9,-18)
    place('bsr_camp',-24,15,85)
    for i in range(3):
        place('bsr_drum',-9+i*.72,.8)
        place('bsr_car',-20+i*1.6,-.6,20+i*10)
    for x,y in [(-35,6),(-31,11),(-18,10),(-13,10),(-6,15),(1,7),(-1,1)]:
        place('oak3d',x,y,0,1.3)
        place('bush',x-1,y-1)
    renderer.set_objects(tuple(group))
    big = ctx.simple_framebuffer((1200,675),samples=4)
    output = ctx.simple_framebuffer(big.size)
    cam.target = np.array([-19.,0.,1.9])
    cam.distance,cam.pitch,cam.yaw = 30.,-.41,.39
    renderer.draw(big,big.size,cam,textured=True,issues=False,layers=preview.LAYERS,environment=preset('Pogórze'))
    ctx.copy_framebuffer(output,big)
    raw = output.read()
    assert QImage(raw,*big.size,QImage.Format.Format_RGB888).flipped().save(str(out/'paddock.png'))
    assert ctx.error=='GL_NO_ERROR'
    big.release()
    output.release()
    scene.diag.atomic(out/'assets.json',json.dumps(report,indent=2))
    print(len(report),'models',sum(m['triangles'] for m in report.values()),'triangles')
    renderer.release()
    buf.release()
    target.release()
    qt.doneCurrent()


if __name__=='__main__':
    run()
