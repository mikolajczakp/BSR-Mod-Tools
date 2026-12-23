"""5I.6 and editable greenery. Hidden Qt tools and private GPU renders only."""
import json
from pathlib import Path
import tempfile
import time
import numpy as np
from PySide6.QtGui import QPixmap,QSurfaceFormat,QImage,QOpenGLContext,QOffscreenSurface
from PySide6.QtWidgets import QApplication,QWidget
import moderngl as gl
import scene
import preview
import route
import road_marks
import placements as P
from renderer import Camera,Renderer
from environment import preset
from route_editor import RouteEditor


def run():
    fmt = QSurfaceFormat()
    fmt.setVersion(3,3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication([])
    app.setStyle('Fusion')
    app.setStyleSheet(preview.STYLE)
    out = preview.LOG/'5i6'
    out.mkdir(exist_ok=True,parents=True)
    name,source,radius = next(scene.catalogue())
    originals = {p:p.read_bytes() for p in (source,*route.paths(source,name)) if p.is_file()}
    with tempfile.TemporaryDirectory() as temp:
        route.ROOT = Path(temp)/'Trasy'
        preview.LOG = Path(temp)
        win = preview.Preview()
        errors = []
        win.error = errors.append
        win.check_gl = lambda:None
        app.processEvents()
        deadline = time.monotonic()+30
        while win.worker and time.monotonic()<deadline:
            app.processEvents()
            time.sleep(.005)
        assert not errors and win.active and not win.isVisible()
        base = win.canvas.world
        assert 'tree' not in base.pack.counts and 'lamp' not in base.pack.counts
        assert not (base.data[:,0,3]==.25).any()
        proj = route.Project(source,name,radius)
        dlg = RouteEditor(win,proj,preview.Loader,preview.log)
        def snap(widget,title):
            app.processEvents()
            pix = QPixmap(widget.size())
            pix.fill(preview.Qt.GlobalColor.black)
            QWidget.render(widget,pix)
            assert pix.save(str(out/(title+'.png')))
        dlg.surface.activated.emit(1)
        assert dlg.state.layout.surface=='gravel'
        dlg.back.click()
        for i in [2,3,4,5,6,7,8,9,10,11]:
            dlg.select(i)
            dlg.segment_surface.activated.emit(2)
        dlg.select(2)
        line = dlg.state
        extra = line.insert(3,(22.,-9.))
        assert extra.layout.material(3)=='gravel' and extra.remove(3)==line
        dlg.name.setText('Mixed_road')
        dlg.sections.setCurrentIndex(3)
        snap(dlg,'route')
        path = route.Project(None,'Tor',radius).save('Mixed_road',line)
        world = scene.load(path,2,radius)
        axis = world.axis
        gates = road_marks.checkpoints(line.layout,axis)
        assert len(gates)==line.layout.gates-1
        changes = road_marks.boundaries(axis.corridor)
        assert len(changes)==2 and not road_marks.boundaries(base.axis.corridor)
        assert all(abs(s-axis.knot_s[k])<=axis.corridor.step/2 for s,k in zip(changes,(2,12)))
        road = world.data[world.data[:,0,3]<.5]
        for channel,positions in [(11,gates),(12,changes)]:
            for s in positions:
                marker = road[:,:,14]-road[:,:,channel]
                assert np.any(np.all(abs(marker-s)<.001,axis=1))
        old = axis.corridor.gravel
        axis.corridor.gravel = [True]+[False]*(len(old)-1)
        assert road_marks.boundaries(axis.corridor)==[0.,axis.corridor.step]
        axis.corridor.gravel = old
        assert np.array_equal(world.data[:,:,:3],base.data[:,:,:3])
        assert all((world.data[:,0,3]==k).any() for k in (0.,.25))
        assert route.Project(path,'Mixed_road',radius).initial.layout.surfaces==line.layout.surfaces
        win.show_route(path,radius,world)
        assert win.jump.count()==2+len(gates)+len(changes)
        for k in range(1,win.jump.count()):
            win.jump.activated.emit(k)
            assert win.canvas.camera.fly and np.allclose(win.canvas.camera.target[:2],axis.pos(win.jump.itemData(k)))
        win.canvas.home()
        win.jump.setCurrentIndex(0)
        win.mode(2)
        target = win.canvas.camera.target.copy()
        win.shot_buttons[0].click()
        win.canvas.camera.target[0] += 12
        win.mode(1)
        win.shot_buttons[0].click()
        assert win.canvas.camera.top and np.array_equal(win.canvas.camera.target,target)
        win.mode(0)
        win.tabs.resize(356,660)
        snap(win.tabs,'tools')
        assert not win.jump.isHidden() and win.jump.height()>20,win.jump.geometry()
        win.toolbar.setFixedSize(996,36)
        win.toolbar.layout().activate()
        snap(win.toolbar,'toolbar')
        assert win.hide_tools.geometry().right()<win.toolbar.width()
        assert win.tabs.tabBar().sizeHint().width()<=win.tabs.minimumWidth()
        win.tabs.setCurrentIndex(1)
        ed = win.editor
        win.hide_tools.click()
        assert win.tabs.isHidden() and not ed.editing
        win.hide_tools.click()
        assert not win.tabs.isHidden() and ed.editing
        ed.search.setText('krzew')
        assert ed.library['oak3d'].isHidden() and not ed.library['bush'].isHidden()
        ed.search.clear()
        counts = {}
        for slug,spacing in [('oak3d',15),('lamp3d',22),('bush',9)]:
            previous = ed.doc.items
            ed.library[slug].click()
            ed.spacing.setValue(spacing)
            assert ed.scatter_button.isEnabled()
            ed.scatter_button.click()
            added = ed.doc.items[len(previous):]
            assert added and all(i.model==slug for i in added)
            counts[slug] = len(added)
            ed.back.click()
            assert ed.doc.items==previous
            ed.next.click()
            assert ed.doc.items==previous+added
        assert ed in win.changed_layers()
        win.save_layers.click()
        assert not win.changed_layers() and P.Document(ed.doc.path).items==ed.doc.items
        ed.library['oak3d'].click()
        ed.number.setValue(3)
        ed.row_start = np.array([0.,0.,0.])
        assert len(ed.row_items(np.array([10.,0.,0.])))==3
        ed.setFixedSize(313,822)
        snap(ed,'library')
        ed.choose(-1)
        assert not win.isVisible() and all(p.read_bytes()==raw for p,raw in originals.items())
        surf = QOffscreenSurface()
        surf.setFormat(fmt)
        surf.create()
        qt = QOpenGLContext()
        qt.setFormat(fmt)
        assert qt.create() and qt.makeCurrent(surf)
        ctx = gl.create_context(require=330)
        renderer = Renderer(ctx)
        size = 1152,648
        target = ctx.simple_framebuffer(size,samples=4)
        output = ctx.simple_framebuffer(size)
        cam = Camera()
        cam.reset(world,size[0]/size[1])
        renderer.upload(world)
        renderer.set_objects(ed.views)
        def render(title,theme):
            renderer.draw(target,size,cam,textured=True,issues=False,layers=preview.LAYERS,environment=preset(theme),
                          marks=tuple(win.canvas.markings))
            ctx.copy_framebuffer(output,target)
            img = QImage(output.read(),*size,QImage.Format.Format_RGB888).flipped()
            assert img.save(str(out/(title+'.png'))) and ctx.error=='GL_NO_ERROR'
            return output.read()
        cam.distance,cam.pitch,cam.yaw = 87.,-.46,.25
        marked = render('mixed','Jesień')
        for i,box in enumerate(win.mark_boxes):
            box.click()
            assert render(f'marks_{i}','Jesień')!=marked
            box.click()
        cam.target = np.array([11.,-16.,1.])
        cam.distance,cam.pitch,cam.yaw = 29.,-.52,.4
        render('change','Pogórze')
        render('winter','Zima')
        cam.approach(world.axis,world.axis.knot_s[2]+10)
        render('road','Pogórze')
        renderer.release()
        output.release()
        target.release()
        qt.doneCurrent()
        win.close()
        result = dict(added=counts,frames=7,undo=True,copy=True,identical_geometry=True,save_reload=True,
                      checkpoints=len(gates),changes=len(changes),toggles=True,seam=True,
                      views=1+len(gates)+len(changes),shots=True,focus_view=True,save_all=True)
        scene.diag.atomic(out/'landscape.json',json.dumps(result,indent=2))
        print(result)


if __name__=='__main__':
    run()
