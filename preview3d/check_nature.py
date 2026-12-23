"""5N checks used by check_water with its temporary V2 lake and GPU context."""
from dataclasses import replace
import json
import numpy as np
from PySide6.QtGui import QImage,QPainter
from PySide6.QtCore import Qt
import preview
import scene
import placements as P
import landscape
import arches
import nature


def verify(world,gate,group,renderer,cam,render,dst):
    out = preview.LOG/'5n'
    out.mkdir(exist_ok=True,parents=True)
    window = preview.Preview()
    panel = window.editor
    panel.log = lambda *a,**kw:None
    panel.bind(dst/'nature.json','Nature',world)
    window.canvas.world = world
    window.tabs.setCurrentIndex(1)
    gates = tuple(replace(gate,model=key) for key in landscape.ARCHES)
    panel.doc.edit(gates,0)
    panel.choose(0)
    panel.sign_fields['span'].setValue(8.7)
    panel.sign_fields['rise'].setValue(4.4)
    panel.sponsors.activated.emit(panel.sponsors.findData('coffee'))
    edited = panel.doc.items[0]
    assert edited.sponsor=='coffee' and abs(edited.span*edited.scale-8.7)<.001
    assert abs(edited.rise*edited.scale-4.4)<.001
    panel.back.click()
    assert panel.doc.items[0].sponsor is None
    panel.next.click()
    assert panel.save() and P.Document(panel.doc.path).items==panel.doc.items
    panel.category.setCurrentIndex(panel.category.count()-1)
    panel.shore.click()
    shore = panel.doc.items[len(gates):]
    assert shore and all(i.model in nature.MODELS for i in shore)
    panel.back.click()
    assert len(panel.doc.items)==len(gates)
    for ad in arches.ADS:
        renderer.set_objects((replace(gate,sponsor=ad),))
    sheet = QImage(1000,3*235,QImage.Format.Format_RGB32)
    sheet.fill(Qt.GlobalColor.black)
    for i,item in enumerate((*gates,edited)):
        renderer.set_objects((item,))
        raw = render('../5n/'+item.model+str(i))
        photo = QImage(raw,1200,675,QImage.Format.Format_RGB888)
        painter = QPainter(sheet)
        painter.drawImage(i%2*500,i//2*235,photo.flipped().copy(170,55,860,400).scaled(
            498,233,Qt.AspectRatioMode.IgnoreAspectRatio,Qt.TransformationMode.SmoothTransformation))
        painter.end()
    assert sheet.save(str(out/'gates.png'))
    # Check every rendered board vertex against the actual fence in plan.
    pack = world.pack
    fence = np.concatenate([a for (k,_),a in pack.groups.items() if k=='fence']).reshape(-1,6,9)
    starts = fence[:,0,:2]
    vec = fence[:,1,:2]-starts
    squares = (vec*vec).sum(1).clip(1e-10)
    points = np.unique(np.concatenate([a[:,:2] for (k,_),a in pack.groups.items() if k=='ad']),axis=0)
    maximum = 0.
    for xy in points:
        delta = xy-starts
        t = ((delta*vec).sum(1)/squares).clip(0,1)
        maximum = max(maximum,float(np.linalg.norm(delta-t[:,None]*vec,axis=1).min()))
    assert maximum<.018
    surface = P.Surface(world)
    items = list(group)
    def add(key,x,y,a=0.,scale=1.):
        items.append(surface.ground(P.Item(key,x,y,0.,a,scale),strict=True))
    add('outcrop',-25,10,12,.84)
    add('granite',-20,13)
    add('log',-18,15,12)
    add('stump',-13,15)
    for i,(x,y) in enumerate([(-26,8),(-24,9),(-21,10),(-19,12),(-16,15),(-12,14),(-8,11),(-5,9)]):
        add('mossrock',x,y,i*32,.74)
        add('pebbles',x,y-.85,i*21,.76)
        for j in range(3):
            add('meadow',x-1+j,y+.62,i*23,1.3)
            add('flowers',x-1+j,y+1.54,i*48,1.25)
            add('reeds',x-1+j,y-1.42,i*37,1.1)
    assert all(items)
    assert nature.MODELS.keys()<=set(m.model for m in items)
    panel.doc.edit(tuple(items),0)
    panel.doc.save()
    assert P.Document(panel.doc.path).items==tuple(items)
    renderer.set_objects(tuple(items))
    cam.target = np.array([-19.,11.,1.8])
    cam.distance,cam.pitch,cam.yaw = 17.,-.29,.46
    render('../5n/nature')
    renderer.set_objects(tuple(group)+shore)
    cam.target = np.array([-16.,6.,1.4])
    cam.distance,cam.pitch,cam.yaw = 32.,-.66,.42
    render('../5n/shore')
    result = dict(arches=len(gates),ads=len(arches.ADS),nature=len(nature.MODELS),shore=len(shore),
                  fence_ads=pack.counts['ad'],max_offset_m=maximum,undo=True,reopen=True)
    scene.diag.atomic(out/'results.json',json.dumps(result,indent=2))
    print(result)
