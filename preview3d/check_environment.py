"""5H.3 / 5R.B, local GPU renders and EnvironmentPanel checks. Do not write to world projects."""
import json
from pathlib import Path
import tempfile
import time
from dataclasses import replace
import numpy as np
from PySide6.QtGui import QOffscreenSurface,QOpenGLContext,QImage,QSurfaceFormat
from PySide6.QtWidgets import QApplication
import moderngl as gl
import preview
import scene
import scenery
import placements as P
from environment import (Environment,Settings,SEASONS,LANDSCAPES,DAYTIMES,
                         THEMES,WEATHER,SKIES,preset,weathers_for,apply_structured)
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
    out = preview.LOG/'5h3'
    out.mkdir(exist_ok=True,parents=True)
    size = 1056,594
    target = ctx.simple_framebuffer(size,samples=4)
    output = ctx.simple_framebuffer(size)
    name,source,radius = next(scene.catalogue())
    w = scene.load(source,2,radius)
    cam = Camera()
    cam.reset(w,size[0]/size[1])
    renderer.upload(w)
    doc = P.Document(P.project_path(source,name))
    renderer.set_objects(doc.items)
    frames = []
    def render(env,name=None):
        renderer.draw(target,size,cam,textured=True,issues=False,layers=scenery.LAYERS,environment=env)
        ctx.copy_framebuffer(output,target)
        pixels = output.read()
        assert ctx.error=='GL_NO_ERROR' and not renderer.background_error,renderer.background_error
        if name:
            img = QImage(pixels,*size,QImage.Format.Format_RGB888).flipped()
            assert img.save(str(out/(name+'.png')))
        frames.append(name)
        return pixels

    cam.distance = 63.
    cam.pitch = -.23
    cam.target = w.center+np.array([0.,0.,3.])
    cam.yaw = .25
    original = render(None)
    # 4 seasons + 4 landscapes + 2 daytimes render distinctly
    season_shots = [render(apply_structured(Environment(),season=s),f'season_{i}') for i,s in enumerate(SEASONS)]
    assert len(set(season_shots+[original]))==len(SEASONS)+1
    land_shots = [render(apply_structured(Environment(),landscape=l),f'land_{i}') for i,l in enumerate(LANDSCAPES)]
    assert len(set(land_shots))==len(LANDSCAPES)
    day_shots = [render(apply_structured(Environment(),daytime=d),f'day_{i}') for i,d in enumerate(DAYTIMES)]
    assert len(set(day_shots))==len(DAYTIMES)

    assert render(Environment(enabled=False))==original
    assert len({render(replace(preset('Jesień'),**changes),f'weather{i}')
                for i,changes in enumerate(WEATHER.values())})==len(WEATHER)
    for sky in SKIES:
        render(Environment(sky=sky))
    for env in (Environment(rotation=90),Environment(clouds=65)):
        assert render(env)!=season_shots[1]
    cam.top = True
    assert render(Environment())==render(None)
    cam.reset(w,size[0]/size[1])
    render(Environment(),'overview')
    cam.approach(w.axis,30.)
    day = render(Environment(),'road')
    assert day!=render(preset('Zima'),'winter_road')
    assert day!=render(apply_structured(Environment(),season='Wiosna'),'spring_road')
    assert day==render(Environment())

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
        panel = window.surroundings
        window.tabs.setCurrentIndex(2)
        source = Path(temp)/'test.json'
        panel.bind(source,'test')

        # No manual sun sliders in panel
        for removed in ('azimuth','elevation','power'):
            assert removed not in panel.sliders

        # Season -> Landscape -> Daytime -> Weather -> Sky flow
        panel.season.activated.emit(list(SEASONS).index('Jesień'))
        assert panel.doc.value.season=='Jesień'
        panel.landscape.activated.emit(list(LANDSCAPES).index('Park klubowy'))
        assert panel.doc.value.landscape=='Park klubowy' and not panel.doc.value.mountains
        panel.daytime.activated.emit(list(DAYTIMES).index('Wieczór'))
        assert panel.doc.value.daytime=='Wieczór'
        panel.sliders['fog'][0].setValue(36)
        panel.sky.activated.emit(panel.sky.findData('B'))
        assert window.canvas.environment.sky=='B' and window.canvas.environment.fog==36

        panel.view(True)
        assert window.canvas.camera.fly
        panel.view(False)
        assert not window.canvas.camera.top and not window.canvas.camera.fly
        assert panel.save()
        path = panel.doc.path
        assert path==Path(temp)/'test.environment.json'
        stale = Settings(path)
        panel.season.activated.emit(list(SEASONS).index('Lato'))
        assert panel.save()
        assert Settings(path.with_suffix('.json.bak')).value==stale.value
        try:
            stale.save()
        except ValueError:
            pass
        else:
            raise AssertionError('Stale settings overwritten')

        # Winter switches weather combo to winter-only presets
        panel.season.activated.emit(list(SEASONS).index('Zima'))
        assert panel.weather.count()==1+len(weathers_for('Zima'))
        panel.weather.activated.emit(2)
        assert panel.doc.value.season=='Zima' and panel.save()

        # Legacy JSON migration (pre-5R.B file without season/landscape/daytime)
        legacy_raw = dict(format='BSR.environment/1',settings=dict(theme='Zima',sky='D',distance=24,height=4,
                          fog=32,power=106,azimuth=310,elevation=30,forest=True,mountains=True,enabled=True,
                          physics=False,asphalt_grip=100,gravel_grip=82,grass_grip=66,sand_grip=72,outside_grip=100,
                          dust_pct=100,ai_dust_pct=70,wheels='auto'))
        legacy = Path(temp)/'legacy.json'
        legacy.write_text(json.dumps(legacy_raw),encoding='utf8')
        assert Settings(legacy).value.is_winter and Settings(legacy).value.season=='Zima'

        # Spring/Summer/Autumn shared weather presets
        panel.season.activated.emit(list(SEASONS).index('Wiosna'))
        assert panel.weather.count()==1+len(weathers_for('Wiosna'))
        for i in range(1,panel.weather.count()):
            panel.weather.activated.emit(i)
        panel.sliders['clouds'][0].setValue(59)
        assert panel.weather.currentIndex()==0

        # Grip & seasonal wheel effects
        panel.conditions.activated.emit(4)
        assert panel.doc.value.physics and panel.doc.value.asphalt_grip==30
        panel.sliders['gravel_grip'][0].setValue(79)
        assert not {'dust_pct','ai_dust_pct'}.intersection(panel.sliders)
        panel.wheels.activated.emit(panel.wheels.findData('wet'))
        assert panel.save() and Settings(path).value.gravel_grip==79
        import surface_grip
        assert surface_grip.wheel_effects(Settings(path).value)==b'wet\n'
        assert surface_grip.wheel_effects(replace(panel.doc.value,wheels='auto',season='Zima'))==b'snow\n'
        assert surface_grip.wheel_effects(replace(panel.doc.value,wheels='auto',season='Jesień',theme='Jesień',
                                                  weather_name='Słonecznie (Sunny)'))==b'autumn\n'
        assert surface_grip.wheel_effects(replace(panel.doc.value,wheels='auto',season='Wiosna',theme='Pogórze',
                                                  weather_name='Słonecznie (Sunny)'))==b'spring\n'
        assert surface_grip.wheel_effects(replace(panel.doc.value,wheels='auto',season='Lato',theme='Pogórze',
                                                  weather_name='Deszcz (Rain)'))==b'wet\n'
        assert surface_grip.wheel_effects(replace(panel.doc.value,wheels='dry',season='Zima')) is None
        from environment import GRIP,GRIP_PRESETS
        assert surface_grip.wheel_effects(Environment(physics=True,**dict(zip(GRIP,GRIP_PRESETS['Mokro']))))==b'wet\n'
        panel.boxes['physics'].setChecked(False)
        assert not panel.doc.value.physics and panel.save()
        assert panel.wheels.isEnabled()
        assert surface_grip.wheel_effects(panel.doc.value)==b'wet\n'
        window.close()
        preview.LOG = old
    result = dict(gpu=ctx.info['GL_RENDERER'],frames=len(frames),project=name,items=len(doc.items),
                  saved=True,conflict_blocked=True,backup=True)
    scene.diag.atomic(out/'results.json',json.dumps(result,indent=2))
    print(result)
    renderer.release()
    target.release()
    output.release()
    qt.doneCurrent()


if __name__=='__main__':
    run()
