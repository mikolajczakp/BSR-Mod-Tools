"""Private document and GPU harness. Never show a window, control input or touch live projects."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import time,shutil
import moderngl as gl
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QSurfaceFormat,QOffscreenSurface,QOpenGLContext,QShortcut
import preview,scene,route
from renderer import Renderer


def wait(app,done):
    until=time.monotonic()+25
    while not done():
        app.processEvents()
        if time.monotonic()>until:
            raise TimeoutError('draft')
        time.sleep(.005)


def render(c,lines):
    fmt=QSurfaceFormat()
    fmt.setVersion(3,3)
    fmt.setProfile(QSurfaceFormat.CoreProfile)
    surface=QOffscreenSurface()
    surface.setFormat(fmt)
    surface.create()
    qt=QOpenGLContext()
    qt.setFormat(fmt)
    assert qt.create() and qt.makeCurrent(surface)
    ctx=gl.create_context(require=330)
    renderer=Renderer(ctx)
    size=640,400
    target=ctx.simple_framebuffer(size)
    renderer.upload(c.world)
    renderer.set_objects(*c.draft_objects)
    renderer.draw(target,size,c.camera,textured=True,layers=c.layers,environment=c.environment)
    before=target.read()
    renderer.draw_guides(lines,c.camera,size)
    assert target.read()!=before and ctx.error=='GL_NO_ERROR'
    renderer.draw_guides(c.guides,c.camera,size)
    renderer.draw(target,size,c.camera,textured=True,layers=c.layers)
    assert ctx.error=='GL_NO_ERROR'
    renderer.release()
    target.release()
    qt.doneCurrent()


def run():
    app=QApplication([])
    app.setStyle('Fusion')
    app.setStyleSheet(preview.STYLE)
    src=route.ROOT/'Oval_01'
    with TemporaryDirectory() as tmp, patch.object(preview,'LOG',Path(tmp)), patch.object(route,'ROOT',Path(tmp)/'Trasy'):
        folder=route.ROOT/'Private'
        folder.mkdir(parents=True)
        for f in src.glob('layout*.json'):
            shutil.copyfile(f,folder/f.name)
        path=folder/'layout.json'
        original={f:f.read_bytes() for f in folder.iterdir()}
        with patch.object(preview.QTimer,'singleShot',lambda *args:None):
            win=preview.Preview()
        errors=[]
        win.error=errors.append
        win.show_route(path,10.,scene.load(path,2,10.))
        c=win.canvas
        saved=c.world,c.camera,c.editor,c.terrain
        try:
            win.route_dialog(section='Pobocza')
            live=win.live
            e=live.ed
            assert not e.isWindow() and not win.isVisible() and e.sections.currentIndex()==1
            assert win.pages.currentWidget()==e
            assert all(not a.isEnabled() for a in live.shortcuts)
            print('size',e.minimumSizeHint().toTuple(),flush=True)
            idle=lambda:live.job is None and not live.timer.isActive()
            wait(app,idle)
            assert c.world is not None,live.status.text()
            assert len(c.draft_objects[0])==147
            for i in [0,2,1]:
                live.mode(i)
                assert c.isHidden()==(i==0)
            e.select(2)
            e.verges[0].setValue(2.4)
            first=c.guides.copy()
            e.verges[1].setValue(3.2)
            lines=c.guides
            # Bridge ramps may change Z when the envelope grows. The two road
            # edges keep their XY while the right shoulder moves independently.
            before=first[:-6].reshape(-1,4,2,6)
            after=lines[:-6].reshape(-1,4,2,6)
            assert (before[:,0,:,:2]!=after[:,0,:,:2]).any()
            assert (before[:,1:3,:,:2]==after[:,1:3,:,:2]).all()
            assert len(lines)>6
            wait(app,lambda:live.job is not None)
            old=c.world
            e.altitude.setValue(.1)
            e.altitude.setValue(.2)
            wait(app,idle)
            assert c.world is not old and len(c.guides)==6,live.status.text()
            assert abs(c.world.axis.knot_z[2]-.2)<1e-6
            render(c,lines)
            live.follow.click()
            assert c.camera.distance<=23
            old=c.world
            e.profile['width'].setValue(5.)
            assert not e.save.isEnabled() and idle() and c.world is old
            assert not live.problem.isHidden()
            live.problem.click()
            assert e.index==8,e.note.text()
            e.back.click()
            assert e.save.isEnabled()
            wait(app,lambda:live.job is not None)
            with patch.object(e,'discard',return_value=True):
                e.reject()
            assert win.live is None and all(x is y for x,y in zip((c.world,c.camera,c.editor,c.terrain),saved))
            assert all(a.isEnabled() for a in live.shortcuts)
            assert all(f.read_bytes()==b for f,b in original.items())
            win.route_dialog(True)
            assert c.world is None and not win.live.timer.isActive()
            win.live.ed.reject()
            assert win.live is None
            win.route_dialog()
            e=win.live.ed
            e.select(2)
            e.verges[0].setValue(2.4)
            e.verges[1].setValue(3.2)
            wait(app,lambda:win.live.job is not None)
            e.build()
            wait(app,lambda:win.live is None or not e.worker)
            assert win.live is None and not errors,errors
            layout=route.Project(path,'Private',10.).initial.layout
            assert layout.verges[2][:2]==(2.4,3.2)
            assert all(f.read_bytes()==b for f,b in original.items() if f!=path)
            assert win.pages.currentWidget()==win.workspace
            print('live draft, stale job, GL, cancel, blank, save, reload OK')
        finally:
            if win.live:
                win.live.pause()
            if win.worker:
                win.worker.wait()
            if win.live and win.live.ed.worker:
                win.live.ed.worker.wait()


if __name__=='__main__':
    run()

