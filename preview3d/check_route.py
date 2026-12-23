"""Private Qt controls and temporary layouts. No window, OS input or game writes."""
from dataclasses import replace
from pathlib import Path
import tempfile
import time
import numpy as np
from PySide6.QtCore import Qt,QPointF
from PySide6.QtGui import QPixmap,QOffscreenSurface,QOpenGLContext,QImage,QSurfaceFormat
from PySide6.QtWidgets import QApplication
import preview
import route
import scene
from route_editor import RouteEditor
from renderer import Camera,Renderer
from environment import Environment
import moderngl as gl


def render_world(world,path):
    fmt = QSurfaceFormat()
    fmt.setVersion(3,3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    surface = QOffscreenSurface()
    surface.setFormat(fmt)
    surface.create()
    qt = QOpenGLContext()
    qt.setFormat(fmt)
    assert qt.create() and qt.makeCurrent(surface)
    ctx = gl.create_context(require=330)
    r = Renderer(ctx)
    size = 1056,594
    target = ctx.simple_framebuffer(size,samples=4)
    output = ctx.simple_framebuffer(size)
    cam = Camera()
    cam.reset(world,size[0]/size[1])
    cam.distance = 100
    cam.pitch = -.82
    cam.yaw = .1
    cam.target[:2] = (0,-8)
    r.upload(world)
    r.draw(target,size,cam,textured=True,issues=False,layers=preview.LAYERS,environment=Environment())
    ctx.copy_framebuffer(output,target)
    img = QImage(output.read(),*size,QImage.Format.Format_RGB888).flipped()
    assert img.save(str(path)) and ctx.error=='GL_NO_ERROR'
    r.release()
    output.release()
    target.release()
    qt.doneCurrent()


class Pointer:
    def __init__(self,pos,button=Qt.MouseButton.LeftButton):
        self.pos,self.key = pos,button

    def position(self):
        return self.pos

    def button(self):
        return self.key

    def modifiers(self):
        return Qt.KeyboardModifier.NoModifier


def run():
    app = QApplication([])
    app.setStyle('Fusion')
    app.setStyleSheet(preview.STYLE)
    output = preview.LOG/'5i6'
    output.mkdir(exist_ok=True,parents=True)
    name,path,r = next(scene.catalogue())
    original = {p:p.read_bytes() for p in (path,*route.paths(path,name)) if p.is_file()}
    with tempfile.TemporaryDirectory() as temp:
        route.ROOT = Path(temp)/'Trasy'
        preview.LOG = Path(temp)
        def wait(parent):
            deadline = time.monotonic()+15
            while parent.worker and time.monotonic()<deadline:
                app.processEvents()
                time.sleep(.005)
            assert not parent.worker

        win = preview.Preview()
        win.check_gl = lambda:None
        win.error = lambda message:print(message)
        app.processEvents()
        wait(win)
        assert not win.isVisible() and win.active
        project = route.Project(path,name,r)
        draft = project.initial
        inserted = draft.insert(2,tuple((a+b)/2 for a,b in zip(*draft.points[1:3])))
        assert inserted.layout.crossings[0]['a']==draft.layout.crossings[0]['a']+1
        assert inserted.layout.heights[2]==round(sum(draft.layout.heights[1:3])/2,6)
        assert inserted.remove(2)==draft
        copy = project.save('Test_copy',draft)
        assert route.paths(copy,'Test_copy')[0].read_bytes()==route.paths(path,name)[0].read_bytes()
        assert scene.v1.Layout.from_json(copy).ctrl==draft.points
        for invalid in ['../bad','CON','name.txt','Test_copy']:
            try:
                project.check(invalid)
            except ValueError:
                pass
            else:
                raise AssertionError(invalid)
        dlg = RouteEditor(win,route.Project(None,'Tor',8.),preview.Loader,preview.log)
        app.processEvents()
        board = dlg.board
        def render(name):
            pix = QPixmap(dlg.size())
            dlg.render(pix)
            assert pix.save(str(output/(name+'.png')))
        render('blank')
        board.fit()
        assert not dlg.isVisible()
        dlg.snap.setChecked(True)
        for j,cm in enumerate((100,50,25,10,5)):
            dlg.spacing.setCurrentIndex(j)
            assert board.snap(board.screen((1.17,-1.17)))==(round(117/cm)*cm/100,-round(117/cm)*cm/100)
        dlg.snap.setChecked(False)
        assert board.snap(board.screen((1.17,-1.17)))==(1.17,-1.17)
        dlg.snap.setChecked(True)
        dlg.spacing.setCurrentIndex(0)
        def click(point):
            event = Pointer(board.screen(point))
            board.mousePressEvent(event)
            board.mouseReleaseEvent(event)
        points = [(-45,-28),(45,-28),(45,6),(26,26),(5,26),(-8,6),(-45,6)]
        for p in points:
            click(p)
        assert dlg.state.points==points and not dlg.axis
        click(points[0])
        assert dlg.axis
        click((0,-28))
        assert len(dlg.state.points)==8
        dlg.remove()
        assert dlg.state.points==points
        dlg.history(False)
        assert len(dlg.state.points)==8
        dlg.history(True)
        old = dlg.state
        board.mousePressEvent(Pointer(board.screen(points[2])))
        for y in range(7,11):
            board.mouseMoveEvent(Pointer(board.screen((45,y))))
        board.mouseReleaseEvent(Pointer(board.screen((45,10))))
        assert dlg.state.points[2]==(45,10)
        dlg.back.click()
        assert dlg.state==old
        dlg.coords[0].setValue(43.)
        assert dlg.state.points[2][0]==43.
        dlg.back.click()
        dlg.coords[2].setValue(90)
        assert not dlg.axis and not dlg.save.isEnabled()
        render('conflict')
        dlg.back.click()
        assert dlg.axis and dlg.save.isEnabled()
        dlg.name.setText('Test_loop')
        dlg.select(2)
        dlg.profile['width'].setValue(7.)
        dlg.profile['left'].setValue(2.)
        dlg.profile['right'].setValue(4.)
        dlg.override.click()
        dlg.corner.setValue(11.)
        assert dlg.axis and dlg.state.layout.radii[2]==11
        edited = dlg.state
        dlg.insert(1,(0,-28))
        assert dlg.state.layout.radii[3]==11 and dlg.state.layout.radii[1] is None
        dlg.remove()
        assert dlg.state==edited
        dlg.select(2)
        dlg.override.click()
        assert dlg.state.layout.radii[2] is None
        dlg.back.click()
        assert dlg.state==edited
        dlg.corner.setValue(3.5)
        assert dlg.axis is None and not dlg.save.isEnabled()
        dlg.back.click()
        assert dlg.state==edited
        dlg.coords[2].setValue(9)
        assert dlg.state.layout.effective(9)[2]==11 and dlg.state.layout.effective(9)[0]==9
        dlg.back.click()
        assert dlg.state==edited
        dlg.select(2)
        dlg.altitude.setValue(6.)
        assert dlg.chart.peak>.1
        render('steep')
        dlg.smooth.click()
        assert dlg.chart.peak<=.10001
        dlg.back.click()
        dlg.back.click()
        assert dlg.state==edited
        chart = dlg.chart
        pos = dict(chart.handles())[2]
        chart.mousePressEvent(Pointer(pos))
        chart.mouseMoveEvent(Pointer(pos-QPointF(0,20)))
        chart.mouseReleaseEvent(Pointer(pos-QPointF(0,20)))
        assert dlg.state.layout.heights[2]>0
        dlg.back.click()
        assert dlg.state==edited
        raised = edited.update(heights=[0.,.22,.9,1.15,.7,.08,-.25])
        dlg.commit(raised,2)
        assert chart.peak<.1
        dlg.flatten.click()
        assert not dlg.state.layout.heights
        dlg.back.click()
        assert dlg.state==raised
        dlg.gaps[0].setValue(.3)
        dlg.gaps[1].setValue(2.5)
        dlg.gaps[2].setValue(1.2)
        dlg.spans[1].click()
        dlg.verges[0].setValue(2.6)
        dlg.verges[2].setValue(1.4)
        assert not dlg.gaps[2].isEnabled()
        dlg.verges[2].setValue(0)
        assert dlg.gaps[2].isEnabled()
        dlg.back.click()
        dlg.verges[1].setValue(3.1)
        configured = dlg.state
        assert configured.layout.fences[2]==(1.2,None,True,False)
        split = configured.insert(3,(36,16))
        assert not split.layout.fences[3][3] and split.remove(3)==configured
        dlg.walls.click()
        assert not any(dlg.corridor.edges.values())
        dlg.back.click()
        assert dlg.state==configured
        c = dlg.corridor
        start,end = c.axis.knot_s[2:4]
        assert abs(c.offset(start,1)-4.7)<.005
        assert abs(c.offset((start+end)/2,1)-4.1)<.005
        assert not c.enabled((start+end)/2,-1)
        assert not c.conflicts
        dlg.spacing.setCurrentIndex(4)
        dlg.sections.setCurrentIndex(1)
        dlg.scroll.ensureWidgetVisible(dlg.verges[2],0,85)
        render('drawing')
        dlg.save.click()
        wait(dlg)
        assert dlg.result,dlg.note.text()
        p,radius,world = dlg.result
        win.show_route(*dlg.result)
        assert win.canvas.world is world and not world.warnings,world.warnings
        assert world.cross_section==(7.,2.,4.) and world.custom_count==1
        edges = world.data[:6:2,0,:2].tolist()+[world.data[5,2,:2].tolist()]
        assert np.allclose(edges,[world.axis.offset(0,d) for d in (-7.5,-3.5,3.5,5.5)],atol=.00001)
        sides = edited.layout.side_layouts()
        seen = set()
        for quad,(s,t) in scene.v1.fence_quads(edited.layout,world.axis,0.,sides=sides):
            sign = 1 if s>t else -1
            seen.add(sign)
            assert np.allclose(quad[0][:2],c.point(s,sign))
            assert c.enabled((s+t)/2,sign)
        assert seen=={-1,1}
        render_world(world,output/'world.png')
        assert list(route.catalogue()) and len(world.data)>0
        a = route.Project(p,p.parent.name,radius)
        assert a.initial.points==points
        assert a.initial.layout.heights==raised.layout.heights
        assert a.initial.layout.gaps==(.3,2.5) and a.initial.layout.fences==configured.layout.fences
        assert a.initial.layout.verges==configured.layout.verges
        assert a.initial.layout.radii==edited.layout.radii
        reopened = scene.load(p,2,radius)
        assert np.array_equal(reopened.data,world.data) and reopened.cross_section==world.cross_section
        stale = route.Project(p,p.parent.name,radius)
        a.save(p.parent.name,a.initial.move(1,(46,-28)))
        assert scene.v1.Layout.from_json(p.with_suffix('.json.bak')).ctrl==points
        try:
            stale.save('Test_loop',stale.initial)
        except ValueError:
            pass
        else:
            raise AssertionError('stale layout accepted')
        dlg.reset(project)
        ref = scene.load(path,2,r).axis
        assert all(abs(ref.z(s)-z)<1e-5 for s,z,_ in chart.samples)
        board.fit()
        render('existing')
        multi = route.Project(None,'Tor',8.).initial
        for point in [(-80,0),(80,0),(80,50),(35,50),(35,-50),(-35,-50),(-35,50),(-80,50)]:
            multi = multi.insert(len(multi.points),point)
        dlg.commit(replace(multi,closed=True),0)
        board.fit()
        panel = dlg.cross
        assert len(panel.items)==2
        def choose(combo,i):
            combo.setCurrentIndex(i)
            combo.activated.emit(i)
        choose(panel.pick,0)
        choose(panel.upper,0)
        assert panel.items[0].upper==0
        dlg.back.click()
        assert panel.items[0].upper==1
        panel.clear.setValue(1.2)
        panel.ramp.setValue(30)
        choose(panel.pick,1)
        choose(panel.mode,1)
        assert panel.items[1].mode=='poziom' and not panel.ramp.isEnabled()
        choose(panel.pick,0)
        assert panel.ramp.value()==30 and panel.clear.value()==1.2
        dlg.sections.setCurrentIndex(2)
        dlg.scroll.ensureWidgetVisible(panel)
        render('crossings')
        saved = project.save('Mixed',dlg.state)
        mixed = scene.load(saved,2,8.)
        assert not mixed.warnings and abs(mixed.gap-1.5)<.002
        assert [c.mode for c in mixed.axis.crossings]==['most','poziom']
        assert mixed.axis.corridor.edges==dlg.corridor.edges
        render_world(mixed,output/'mixed.png')
        choose(panel.mode,1)
        flat = scene.load(dlg.state.layout,2,8.)
        assert not flat.warnings and flat.gap is None and len(flat.axis.level_zones)==2
        render_world(flat,output/'flat.png')
        hair = route.Project(None,'Tor',4.).initial
        for point in [(0,0),(60,0),(60,8.2),(0,8.2)]:
            hair = hair.insert(len(hair.points),point)
        hair = replace(hair.update(width=6.,left=3.,right=2.),closed=True)
        dlg.commit(hair,1)
        board.fit()
        assert dlg.save.isEnabled() and dlg.corridor.warnings
        render('hairpin')
        tight = scene.load(hair.layout,2,4.)
        assert not tight.warnings and tight.axis.corridor.rows==dlg.corridor.rows
        assert all(r[2]-r[1]==6 and 3<r[3]<4.2 for r in dlg.corridor.rows)
        assert tight.axis.corridor.edges==dlg.corridor.edges
        render_world(tight,output/'tight.png')
        folded = route.Project(None,'Tor',4.).initial
        for point in [(0,0),(60,0),(60,40),(35,40),(35,5),(15,5),(15,40),(0,40)]:
            folded = folded.insert(len(folded.points),point)
        folded = replace(folded.update(width=6.,left=3.,right=2.),closed=True)
        dlg.commit(folded,4)
        board.fit()
        assert not dlg.save.isEnabled() and 'Kolizja jezdni' in dlg.corridor.warnings
        render('overlap')
        dlg.commit(folded.move(4,(35,6.1)).move(5,(15,6.1)),4)
        assert not dlg.save.isEnabled() and 'Kolizja płotu' in dlg.corridor.warnings
        dlg.commit(folded.move(4,(35,7)).move(5,(15,7)),4)
        assert dlg.save.isEnabled() and not scene.load(dlg.state.layout,2,4.).warnings
        assert all(p.read_bytes()==raw for p,raw in original.items())
        win.close()
        second = preview.Preview()
        second.check_gl = lambda:None
        second.error = lambda message:print(message)
        app.processEvents()
        wait(second)
        entry = next(i for i,(_,src,_) in enumerate(second.options) if src==p)
        second.tracks.setCurrentIndex(entry)
        wait(second)
        assert second.active==(entry,2,radius) and second.canvas.world.length!=world.length
        assert second.canvas.world.cross_section==world.cross_section and second.canvas.world.custom_count==1
        assert second.editor.doc.path==p.with_suffix('.objects.json')
        second.close()
        result = dict(points=len(points),length=world.length,triangles=len(world.data),
                      edit=True,history=True,copy=True,backup=True,stale_rejected=True,reopen=True,
                      snap=True,hairpin=True,local_fences=True,opening=True,matching_2d_3d=True,
                      road_collision=True,fence_collision=True,
                      verges=True,insets=True,bridge=True,mixed=True,two_junctions=True,
                      section=world.cross_section,radii=edited.layout.radii,mesh_identical=True,fences=True)
        scene.diag.atomic(output/'results.json',route.json.dumps(result,indent=2))
        print(result)


if __name__=='__main__':
    run()
