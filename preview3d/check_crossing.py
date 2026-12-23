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

    import route,sys
    path = route.ROOT/'Countryside_01'/'layout.json'
    w = scene.load(path,2,8.)
    # Patch corners share lateral distance and exact UV with the ordinary strip.
    data = w.data
    patch = data[data[:,0,14]<0]
    assert len(patch)==12
    strip = data[(data[:,0,3]<.5)&(data[:,0,14]>=0)]
    for face in patch[::3]:
        for v in face[1:]:
            shared = strip[(strip[:,:,:3]==v[:3]).all(axis=2)]
            assert len(shared) and np.allclose(shared[:,8:11],v[8:11],atol=1e-4)
            assert v[12]==shared[0,3]
    assert np.all(abs(patch[:,1:,8])==1)
    renderer.upload(w)
    cam = Camera()
    cam.reset(w,1.)
    cr = next(c for c in w.axis.crossings if c.mode=='poziom')
    cam.target = np.array([cr.x,cr.y,w.axis.z(cr.s1)])
    cam.top = True
    cam.distance = 25.
    size = 640,640
    target = ctx.simple_framebuffer(size)
    renderer.draw(target,size,cam,textured=True,issues=False)
    pixels = target.read()
    assert ctx.error=='GL_NO_ERROR'
    image = QImage(pixels,*size,QImage.Format.Format_RGB888).flipped()
    assert image.save(sys.argv[1])
    renderer.release()

if __name__=='__main__':
    run()
