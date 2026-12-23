"""9A.4 · test without window or writes to project data."""
import object_panel,json,numpy as np
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from PySide6.QtWidgets import QApplication,QToolButton
from PySide6.QtGui import QPixmap
from PySide6.QtCore import QPointF,Qt
import preview,route,scene
from editor_shell import Page


def run():
    app=QApplication([])
    app.setStyle('Fusion')
    app.setStyleSheet(preview.STYLE)
    path=route.ROOT/'Oval_01'/'layout.json'
    project=route.Project(path,'Oval_01',10.)
    world=scene.load(path,2,10.)
    with TemporaryDirectory() as tmp, patch.object(preview,'LOG',Path(tmp)), \
         patch.object(preview.QTimer,'singleShot',lambda *args:None):
        fav=Path(tmp)/'stars.json'
        with patch.object(object_panel,'FAVORITES',fav):
            win=preview.Preview()
        i=next(i for i,(_,src,_) in enumerate(win.options) if src==path)
        win.tracks.blockSignals(True)
        win.tracks.setCurrentIndex(i)
        win.tracks.blockSignals(False)
        win.show_world((i,2,10.),world)
        assert not win.isVisible() and win.profile.axis is world.axis
        win.shell.visit(Page.OBJECTS)
        ed=win.editor
        key=ed.doc.items[-1].model
        ed.stars[key].click()
        assert json.loads(fav.read_text())==[key]
        ed.scope.setCurrentIndex(1)
        assert [k for k,b in ed.library.items() if not b.isHidden()]==[key]
        ed.library[key].click()
        ed.scope.setCurrentIndex(2)
        assert ed.recent==[key] and not ed.library[key].isHidden()
        ed.scope.setCurrentIndex(3)
        assert {k for k,b in ed.library.items() if not b.isHidden()}=={m.model for m in ed.doc.items}
        ed.find.setText('03')
        assert ed.list.count()==2 and ed.list.itemData(1)==2
        ed.find.setText(key)
        ed.choose(-1)
        ed.visit(-1)
        assert ed.doc.index==len(ed.doc.items)-1
        ed.visit(1)
        assert ed.doc.index==next(i for i,m in enumerate(ed.doc.items) if m.model==key)
        ed.find.setText('zzz_not_present')
        assert ed.list.count()==1 and not ed.next_hit.isEnabled()
        win.shell.visit(Page.TERRAIN)
        t=win.terrain
        d=t.doc
        d.pinned=False  # pick normally sets this flag
        start=d.delta.copy()
        j=np.flatnonzero(d.free)[0]
        xy=d.xy[j]
        z=float(d.base[j]+start[j])
        t.group.button(11).click()
        t.power.setValue(1.)
        assert not t.painting and not t.target.isEnabled()
        with patch.object(d,'pick',return_value=np.array([*xy,z+1.])):
            t.point(QPointF(1,1),paint=True)
            assert abs(t.target.value()-z-1)<.001
            assert abs(d.delta[j]-start[j]-1)<.001
            assert np.array_equal(start[~d.free],d.delta[~d.free])
            win.shell.visit(Page.OBJECTS)
            assert win.shell.issues.count()==len(d.world.warnings)
            assert d.before is None and d.undo and 'Obiekty' in win.shell.history.text()
            win.shell.visit(Page.TERRAIN)
            assert 'Teren' in win.shell.history.text()
            t.history(False)
            assert np.array_equal(start,d.delta)
            t.sample_height.setChecked(False)
            t.target.setValue(z-.5)
            t.point(QPointF(1,1),paint=True)
            assert abs(d.delta[j]-start[j]+.5)<.001
            t.end(True)
            assert np.array_equal(start,d.delta)
        strengths=[]
        for exp in (3.,2.,.5):
            d.dab(xy+[1,0],'up',2.,1.,exponent=exp)
            strengths.append(d.delta[j]-start[j])
            d.finish()
            d.history(False)
        assert np.allclose(strengths,[.75**3,.75**2,.75**.5])
        print('9A.4 OK',len(ed.library),len(ed.doc.items),len(d.free))
        assert not win.isVisible()

if __name__=='__main__':
    run()
