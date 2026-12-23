"""Exercise Qt + actual GL without showing a window, grabbing the desktop or sending input."""
import json
import time
from pathlib import Path
from tempfile import TemporaryDirectory
import numpy as np
from PySide6.QtGui import QOffscreenSurface,QOpenGLContext,QImage,QSurfaceFormat
from PySide6.QtWidgets import QApplication
import moderngl as gl
import preview
import scene
import scenery
import paddock
import placements as P
from PySide6.QtCore import QPointF
from renderer import Camera, Renderer


def run():
    fmt = QSurfaceFormat()
    fmt.setVersion(3,3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication([])
    app.setStyle('Fusion')
    app.setStyleSheet(preview.STYLE)
    surf = QOffscreenSurface()
    surf.setFormat(fmt)
    surf.create()
    qt = QOpenGLContext()
    qt.setFormat(fmt)
    assert qt.create() and qt.makeCurrent(surf)
    ctx = gl.create_context(require=330)
    renderer = Renderer(ctx)
    out = preview.LOG/'5d'
    out.mkdir(parents=True,exist_ok=True)
    size = 1280,800
    fbo = ctx.simple_framebuffer(size,samples=4)
    output = ctx.simple_framebuffer(size)
    count = 0

    def render(cam,filename=None,**layers):
        nonlocal count
        fbo.use()
        renderer.draw(ctx.detect_framebuffer(fbo.glo),size,cam,**layers)
        ctx.copy_framebuffer(output,fbo)
        pixels = output.read()
        assert ctx.error=='GL_NO_ERROR'
        assert np.ptp(np.frombuffer(pixels,dtype=np.uint8)) > 25
        if filename:
            image = QImage(pixels,*size,QImage.Format.Format_RGB888).flipped()
            assert image.save(str(out/filename))
        count += 1
        return pixels

    records = []
    for i,(name,source,radius) in enumerate(scene.catalogue()):
        cam = Camera()
        for version in (2,1):
            t = time.perf_counter()
            w = scene.load(source,version,radius)
            assert np.isfinite(w.data).all()
            assert w.pack.images and not w.pack.missing, (name,w.pack.missing)
            assert all(np.isfinite(data).all() for data in w.pack.groups.values())
            if version==2:
                cam.reset(w,1.6)
                original = cam.eye.copy()
            renderer.upload(w)
            assert np.allclose(cam.eye,original)
            prefix = f'moj_tor_v{version}' if i==0 else None
            initial = render(cam,prefix+'.png' if prefix else None)
            road = render(cam,prefix+'_track.png' if prefix else None,
                          textured=True,layers={'curb','fence'})
            full = render(cam,prefix+'_world.png' if prefix else None,
                          textured=True,layers=scenery.LAYERS)
            assert road!=initial and full!=road
            assert render(cam)==initial
            if i==0:
                expected = {'custom','tree','lamp'} if version==2 else {'custom'}
                assert set(w.pack.counts)==set(scenery.LAYERS)-expected
                assert w.pack.fixes['uv']==0 and (version==2 or len(w.pack.summary()['maps'])==25)
                assert len(w.pack.groups)<sum(w.pack.counts.values())
                for layer in w.pack.counts:
                    assert render(cam,textured=True,layers=set(scenery.LAYERS)-{layer})!=full,layer
                assert render(cam,textured=True,layers=scenery.LAYERS)==full
            assert render(cam,wire=True,contours=True)!=initial
            if w.warnings:
                assert render(cam,issues=False)!=initial
            cam.top = True
            assert render(cam)!=initial
            cam.top = False
            for j,c in enumerate(w.axis.crossings):
                cam.focus(w.targets[j][1])
                if i==0:
                    cam.yaw,cam.pitch,cam.distance=1.2,-.37,37
                    render(cam,prefix+'_decorated.png',textured=True,layers=scenery.LAYERS)
                    render(cam,prefix+'_bare.png',textured=True,layers={'curb','fence'})
                render(cam,prefix+'_bridge.png' if prefix else None)
                if c.mode=='most':
                    cam.approach(w.axis,c.s2 if c.upper==0 else c.s1)
                    render(cam,textured=True,layers=scenery.LAYERS)
                    render(cam,prefix+'_below.png' if prefix else None)
            cam.reset(w,1.6)
            cam.fly = True
            start = cam.eye.copy()
            cam.rotate(30,40)
            assert np.allclose(start,cam.eye)
            cam.advance(0,1,1,.05,True)
            assert np.isclose(np.linalg.norm(cam.eye-start),2)
            cam.zoom(.5)
            cam.pan(5,1,800)
            assert np.isfinite(cam.matrix(1.6)).all()
            if version==2:
                cam.reset(w,1.6)
            records.append(dict(name=name,version=version,triangles=len(w.data),
                assets=w.pack.summary(),
                warnings=[a[0] for a in w.warnings],ms=round(1000*(time.perf_counter()-t))))
    assert len(records)==18
    out = preview.LOG/'5e'
    out.mkdir(parents=True,exist_ok=True)
    for version in (1,2):
        w = scene.load(paddock.layout,version,10.)
        assert not w.warnings and w.pack.counts['custom']==5
        assert not w.pack.missing and np.isfinite(w.pack.groups['custom',paddock.MATERIAL]).all()
        renderer.upload(w)
        cam.reset(w,1.6)
        for m in (None,*paddock.models()):
            paddock.aim(cam,m)
            name = m.slug if m else 'gallery'
            shot = render(cam,name+'.png' if version==2 else None,
                          textured=True,layers=scenery.LAYERS)
            assert shot!=render(cam,textured=True,layers=set(scenery.LAYERS)-{'custom'})
        records.append(dict(name=paddock.TITLE,version=version,assets=w.pack.summary()))
    # Render library icons directly at 2x UI resolution.
    icons = Path(__file__).parent/'icons'
    icons.mkdir(exist_ok=True)
    thumb = ctx.simple_framebuffer((128,80))
    for model in paddock.models():
        paddock.aim(cam,model)
        renderer.draw(thumb,thumb.size,cam,textured=True,layers=scenery.LAYERS)
        image = QImage(thumb.read(),128,80,QImage.Format.Format_RGB888).flipped()
        assert image.save(str(icons/(model.slug+'.png')))
    import landscape
    import placements
    for key,prop in (landscape.PROPS|landscape.ARCHES).items():
        renderer.set_objects((placements.Item(key,0.,0.,15.),))
        cam.target = np.array([0.,0.,15.+prop.bounds[2]*.48])
        cam.distance = max(prop.bounds)*1.3
        cam.yaw = .25
        cam.pitch = -.23
        renderer.draw(thumb,thumb.size,cam,textured=True,layers={'custom'})
        image = QImage(thumb.read(),128,80,QImage.Format.Format_RGB888).flipped()
        assert image.save(str(icons/(key+'.png')))
    renderer.set_objects(())
    thumb.release()
    # A rejected bend still has to support the untextured inspection mode.
    _,source,_ = next(scene.catalogue())
    adapted = scene.load(source,2,5.)
    assert adapted.pack.groups and adapted.axis.corridor.warnings
    conflict = scene.load(source,2,3.)
    assert conflict.warnings and not conflict.pack.groups
    renderer.upload(conflict)
    cam.reset(conflict,1.6)
    assert render(cam,textured=True,layers=scenery.LAYERS)==render(cam)
    # Construct the interface without showing it. Exercise the background loader
    # and UI data binding without invoking any dialog or interacting with the OS.
    with TemporaryDirectory() as temp:
        log = preview.LOG
        preview.LOG = Path(temp)
        window = preview.Preview()
        failures = []
        window.error = failures.append
        window.check_gl = lambda: None
        deadline = time.monotonic()+10
        while not window.active and not failures and time.monotonic()<deadline:
            app.processEvents()
            time.sleep(.005)
        assert not window.isVisible() and window.active and not failures, failures
        ed = window.editor
        ed.doc = P.Document(Path(temp)/'sample.objects.json')
        window.tabs.setCurrentIndex(1)
        assert all(not b.icon().isNull() for b in ed.library.values())
        canvas = window.canvas
        cam = canvas.camera
        world = canvas.world
        # Both levels share XY. Persist the height hint and pick the closer
        # visible road when the camera is below the upper deck.
        _,p = world.targets[0]
        x,y = map(float,p[:2])
        surface = ed.surface
        down = np.array([0.,0.,-1.])
        upper,_ = surface.pick((np.array([x,y,p[2]+10]),down))
        lower,_ = surface.pick((upper+down*.25,down))
        assert upper[2]-lower[2]>.5
        bridge = P.Document(Path(temp)/'bridge.objects.json')
        bridge.edit(tuple(P.Item('tyres',*map(float,pt)) for pt in (upper,lower)),0)
        bridge.save()
        reopened = P.Document(bridge.path)
        assert np.allclose([surface.ground(m).z for m in reopened.items],[upper[2],lower[2]])
        assert surface.ground(P.Item('tyres',1e5,1e5,0),strict=True) is None
        bridge.edit((),-1)
        bridge.save()
        try:
            reopened.save()
        except ValueError:
            assert not P.Document(bridge.path).items
        else:
            raise AssertionError('Stale save accepted')
        for model in P.MODELS:
            item = P.Item(model,x,y,float(upper[2]),90,2)
            assert np.isfinite(item.mesh()).all()
        cam.focus(upper)
        _,(point,_) = ed.locate(QPointF(canvas.width()/2,canvas.height()/2))
        assert np.allclose(point,upper,atol=.01)
        cam.top = True
        cam.target = np.array([*world.axis.pos(5.),world.axis.z(5.)])
        cam.distance = 12.
        center = QPointF(canvas.width()/2,canvas.height()/2)
        ed.library['barrier'].click()
        assert ed.press(center) and len(ed.doc.items)==1
        assert np.allclose([ed.views[0].x,ed.views[0].y],cam.target[:2])
        ed.angle.setValue(45)
        ed.scale.setValue(1.5)
        assert ed.doc.items[0].angle==45 and ed.doc.items[0].scale==1.5
        ed.press(center,True)
        ed.move(center+QPointF(90,0))
        assert ed.render[0][0].angle==90 and ed.doc.items[0].angle==45
        ed.release(center+QPointF(90,0))
        assert ed.doc.items[0].angle==90
        ed.back.click()
        assert ed.doc.items[0].angle==45
        ed.remember()
        other = center+QPointF(0,canvas.height()/4)
        for i in range(2):
            ed.paste()
            ed.press(other)
            assert ed.views[1].angle==45 and ed.views[1].scale==1.5
            ed.back.click()
        ed.copy()
        ed.press(other)
        assert len(ed.views)==2 and ed.views[1].scale==1.5
        ed.press(center)
        assert ed.doc.index==0
        dest = center+QPointF(canvas.height()/6,0)
        old = ed.doc.items
        ed.move(dest)
        assert ed.doc.items==old and ed.render[0]!=ed.views
        ed.release(dest)
        assert abs(ed.views[0].x-old[0].x-2)<.001
        ed.back.click()
        assert ed.doc.items==old
        ed.next.click()
        assert ed.doc.items!=old
        ed.delete()
        assert len(ed.views)==1 and ed.save()
        ed.back.click()
        assert len(ed.views)==2 and ed.save()
        assert P.Document(ed.doc.path).items==ed.doc.items
        assert len(P.Document(ed.doc.path.with_suffix('.json.bak')).items)==1
        renderer.upload(world)
        window.editor.focus()
        out = log/'5f'
        out.mkdir(exist_ok=True)
        base = render(cam,textured=True,layers=scenery.LAYERS)
        renderer.set_objects(*ed.render)
        marked = render(cam,'selected.png',textured=True,layers=scenery.LAYERS)
        renderer.set_objects(ed.views)
        assert marked!=base and marked!=render(cam,textured=True,layers=scenery.LAYERS)
        renderer.set_objects(())
        assert render(cam,textured=True,layers=scenery.LAYERS)==base
        window.tabs.setCurrentIndex(0)
        for mode,expected in [(0,set()),(1,{'curb','fence'}),(2,set(scenery.LAYERS)),(3,set())]:
            window.preset(mode)
            assert window.canvas.layers==expected
            assert window.styles.currentIndex()==mode
            assert window.canvas.textured==(mode in (1,2))
        window.preset(2)
        window.toggle_decor(False)
        assert window.styles.currentIndex()==1
        window.toggle_decor(True)
        assert window.styles.currentIndex()==2
        window.open_gallery()
        deadline = time.monotonic()+10
        while window.worker and time.monotonic()<deadline:
            app.processEvents()
            time.sleep(.005)
        assert not failures and window.active[0]==window.showcase
        assert window.canvas.world.pack.counts['custom']==5
        for i in range(1,6):
            window.focus_model(i)
            assert window.model_list.currentIndex()==i
        window.toggle_decor(False)
        assert 'custom' not in window.canvas.layers
        window.focus_model(0)
        assert 'custom' in window.canvas.layers
        window.close()
        from texture_browser import Browser
        import texture_index as ti
        if not ti.INDEX.exists():
            ti.build()
        browser = Browser(storage=Path(temp)/'favorites.json')
        assert not browser.isVisible()
        assert all(not icon.isNull() for icon in browser.icons.values())
        browser.category.setCurrentText('Postacie')
        browser.folder.setCurrentText('real80')
        browser.linked.setChecked(True)
        browser.search.setText('arthur')
        assert len(browser.results)==1 and not browser.picture.pixmap().isNull()
        browser.flip.click()
        browser.star.click()
        browser.starred.click()
        assert browser.current in json.loads(browser.storage.read_text())
        browser.star.click()
        assert not browser.results
        browser.close()
        preview.LOG = log
    result = dict(time=scene.diag.now(),gpu=ctx.info['GL_RENDERER'],version=ctx.info['GL_VERSION'],
                  frames=count,checks=records)
    result['objects'] = dict(models=list(P.MODELS),bridge_levels=[upper[2],lower[2]],
                             save_reload=True,conflict_blocked=True,undo_redo=True)
    scene.diag.atomic(out/'results.json',json.dumps(result,ensure_ascii=False,indent=2))
    print(result['gpu'],len(records),'scenes',count,'frames')
    renderer.release()
    fbo.release()
    output.release()
    qt.doneCurrent()


if __name__=='__main__':
    run()
