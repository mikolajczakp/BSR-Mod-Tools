"""Private Qt controls and GPU surface. All project writes go to a temporary directory."""
from pathlib import Path
import tempfile
import time
import json
import numpy as np
from PySide6.QtCore import QPointF
from PySide6.QtGui import QPixmap,QOffscreenSurface,QOpenGLContext,QImage,QSurfaceFormat
from PySide6.QtWidgets import QApplication
import moderngl as gl
import preview
import scene
import route
from sculpt import Terrain
from check_route import Pointer
from renderer import Renderer
from environment import Environment


def run():
    fmt = QSurfaceFormat()
    fmt.setVersion(3,3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication([])
    app.setStyle('Fusion')
    app.setStyleSheet(preview.STYLE)
    out = preview.LOG/'5i5'
    out.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory() as temp:
        route.ROOT = Path(temp)/'Trasy'
        preview.LOG = Path(temp)
        win = preview.Preview()
        win.check_gl = lambda:None
        errors = []
        win.error = errors.append
        app.processEvents()
        deadline = time.monotonic()+30
        while win.worker and time.monotonic()<deadline:
            app.processEvents()
            time.sleep(.005)
        assert not errors and not win.isVisible() and win.active
        name,p,r = next(scene.catalogue())
        project = route.Project(p,name,r)
        path = project.save('Sculpt',project.initial)
        source = scene.load(path,2,r)
        original = source.data.copy()
        win.show_route(path,r,source)
        win.tabs.setCurrentIndex(3)
        panel,canvas = win.terrain,win.canvas
        doc = panel.doc
        assert doc and doc.world is canvas.world and not doc.dirty
        cam = canvas.camera
        cam.top = True
        cam.distance = 55
        xy = doc.xy[np.argmin(np.where(doc.free,np.linalg.norm(doc.xy,axis=1),np.inf))]
        cam.target = np.array([*xy,0.])
        panel.radius.setValue(15)
        panel.power.setValue(.65)
        centre = QPointF(canvas.width()/2,canvas.height()/2)
        panel.point(centre)
        assert panel.cursor is not None
        before = doc.delta.copy()
        canvas.mousePressEvent(Pointer(centre))
        canvas.mouseMoveEvent(Pointer(centre+QPointF(90,0)))
        canvas.mouseReleaseEvent(Pointer(centre))
        assert doc.dirty and len(doc.undo)==1
        raised = doc.delta.copy()
        panel.back.click()
        assert np.array_equal(doc.delta,before) and not doc.dirty
        panel.next.click()
        assert np.array_equal(doc.delta,raised)
        panel.point(centre,True,True)
        panel.end(True)
        assert np.array_equal(doc.delta,raised)
        for i in [1,2,3]:
            panel.group.button(i).click()
            panel.point(centre,False,True)
            panel.end()
            assert not np.array_equal(raised,doc.delta)
            panel.back.click()
        panel.group.button(0).click()
        for _ in range(5):
            panel.point(centre,False,True)
            panel.end()
        assert not doc.delta[~doc.free].any()
        locked = ~doc.free[doc.faces].any(axis=1)
        assert locked.any()
        for tri in doc.layer[locked,:,:3]:
            origin = tri.mean(axis=0)+[0,0,100]
            if doc.pick((origin,np.array([0.,0.,-1.]))) is not None and doc.pinned:
                break
        else:
            raise AssertionError('No protected edge under cursor')
        assert np.array_equal(original,source.data)
        fixed = original[original[:,0,3]!=2]
        assert np.array_equal(fixed,doc.world.data[:len(fixed)])
        assert not any(k in ('tree','lamp') for k,_ in doc.world.pack.groups)
        import placements as P
        for key in ('oak3d','lamp3d','bush'):
            item = win.editor.surface.ground(P.Item(key,*xy.tolist(),0.),strict=True)
            assert item is not None and item.z>3
            mesh = item.mesh()
            if key!='bush':
                assert not mesh[:36,5:9].any() and abs(mesh[:,2].min()-item.z+.09)<.01
        assert np.array_equal(win.editor.surface.tri,doc.world.data[:,:,:3])
        assert panel.save() and not panel.dirty
        stored = panel.path.read_bytes()
        restored = Terrain(source,panel.path)
        assert np.array_equal(restored.world.data,doc.world.data)
        height_only = doc.world.data.copy()
        for i in range(4,8):
            panel.group.button(i).click()
            panel.point(centre,False,True)
            panel.end()
            assert doc.paint.mask[:,:,i-4].max()==255
        colours = doc.paint.mask.copy()
        panel.point(centre,True,True)
        assert not np.array_equal(doc.paint.mask,colours)
        panel.end(True)
        assert np.array_equal(doc.paint.mask,colours)
        assert np.array_equal(height_only,doc.world.data)
        assert panel.save()
        assert np.array_equal(Terrain(source,panel.path).paint.mask,colours)
        for _ in range(4):
            panel.history(False)
        assert not doc.paint.mask.any()
        panel.history(True)
        assert doc.paint.mask.any()
        panel.history(False)
        panel.group.button(0).click()
        assert panel.save() and panel.path.read_bytes()==stored
        panel.history(False)
        assert panel.save() and panel.path.with_suffix('.json.bak').read_bytes()==stored
        try:
            restored.save()
        except ValueError:
            pass
        else:
            raise AssertionError('stale terrain accepted')
        duplicate = route.Project(path,'Sculpt',r).save('Clone',project.initial)
        assert route.paths(duplicate,'Clone')[2].read_bytes()==panel.path.read_bytes()
        win.request(2)
        assert np.array_equal(doc.world.data,canvas.world.data)
        panel.setFixedSize(330,720)
        for k,title in enumerate(('sculpt','paint','water')):
            panel.categories.button(k).click()
            app.processEvents()
            img = QPixmap(panel.size())
            panel.render(img)
            assert img.save(str(out/(title+'_controls.png')))
            assert not panel.group.checkedButton().isHidden()
        panel.categories.button(0).click()
        app.processEvents()
        pix = QPixmap(panel.size())
        pix.fill(preview.Qt.GlobalColor.black)
        panel.render(pix)
        assert pix.save(str(out/'panel.png'))
        surf = QOffscreenSurface()
        surf.setFormat(fmt)
        surf.create()
        qt = QOpenGLContext()
        qt.setFormat(fmt)
        assert qt.create() and qt.makeCurrent(surf)
        ctx = gl.create_context(require=330)
        renderer = Renderer(ctx)
        size = 1056,594
        target = ctx.simple_framebuffer(size,samples=4)
        output = ctx.simple_framebuffer(size)
        cam.top = False
        cam.pitch = -.65
        cam.distance = 53
        cam.target[2] = 1.5
        def render(w,label,brush=(0.,0.,0.,0.)):
            renderer.upload(w)
            renderer.update_ground(w)
            renderer.draw(target,size,cam,textured=True,issues=False,contours=bool(brush[2]),
                          layers=preview.LAYERS,environment=Environment(),brush=brush)
            ctx.copy_framebuffer(output,target)
            img = QImage(output.read(),*size,QImage.Format.Format_RGB888).flipped()
            assert img.save(str(out/(label+'.png'))) and ctx.error=='GL_NO_ERROR'
        render(source,'base')
        render(canvas.world,'hill')
        render(canvas.world,'brush',(*xy,15.,1.))
        props = tuple(win.editor.surface.ground(P.Item(key,float(xy[0]+x),float(xy[1]+y),0.),strict=True)
                      for key,x,y in [('oak3d',0.,0.),('lamp3d',4.,-1.),('bush',-3.,-2.)])
        assert all(m and m.z>1.5 for m in props)
        renderer.set_objects(props)
        cam.target[2] = 6.
        cam.pitch,cam.distance = -.23,21.
        render(canvas.world,'hill_props')
        win.tabs.setCurrentIndex(0)
        assert not panel.active
        win.tabs.setCurrentIndex(3)
        assert panel.active and panel.doc
        win.request(1)
        while win.worker and time.monotonic()<deadline:
            app.processEvents()
            time.sleep(.005)
        assert not panel.doc and win.active[1]==1
        win.request(2)
        assert panel.doc and np.array_equal(doc.world.data,canvas.world.data)
        renderer.release()
        output.release()
        target.release()
        qt.doneCurrent()
        win.close()
        result = dict(brushes=4,materials=4,erase_cancel=True,paint_reload=True,editable=int(doc.free.sum()),changed=int(np.count_nonzero(doc.delta)),
                      undo=True,protected=True,reopened=True,conflict=True,backup=True,copy=True,gpu=True)
        scene.diag.atomic(out/'terrain.json',json.dumps(result,indent=2))
        print(result)


if __name__=='__main__':
    run()
