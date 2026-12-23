"""Private Qt tests for the 9A.2 shell. No visible window, input events or project writes."""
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
        win=preview.Preview()
        i=next(i for i,(_,src,_) in enumerate(win.options) if src==path)
        win.tracks.blockSignals(True)
        win.tracks.setCurrentIndex(i)
        win.tracks.blockSignals(False)
        win.show_world((i,2,10.),world)
        assert not win.isVisible() and win.profile.axis is world.axis
        for size in [(1280,720),(1366,768),(1920,1080)]:
            host=win.centralWidget()
            host.resize(*size)
            host.ensurePolished()
            host.layout().activate()
            print(size,host.minimumSizeHint().toTuple())
            assert host.minimumSizeHint().width()<=size[0]
            assert host.minimumSizeHint().height()<=size[1]
        buttons=win.shell.rail.findChildren(QToolButton)
        assert len(buttons)==9 and all(not b.icon().isNull() for b in buttons)
        for page,b in win.shell.tools.items():
            b.click()
            assert win.tabs.currentIndex()==page and b.isChecked()
        win.hide_tools.click()
        assert win.profile.isHidden() and win.shell.rail.isHidden()
        win.hide_tools.click()
        assert not win.profile.isHidden() and not win.shell.rail.isHidden()
        assert win.tabs.currentIndex()==Page.REVIEW
        win.profile.resize(720,104)
        class Click:
            def position(self):return QPointF(360,40)
            def button(self):return Qt.LeftButton
        win.profile.mousePressEvent(Click())
        assert abs(win.profile.station-world.axis.length/2)<.01
        pix=QPixmap(win.profile.size())
        win.profile.render(pix)
        with patch.object(win,'route_dialog') as show:
            for b in buttons[1:5]:b.click()
            assert [c.kwargs['section'] for c in show.call_args_list]==['Trasa','Jezdnia','Pobocza','Przecięcia']
        dlg=preview.RouteEditor(win,project,preview.Loader,preview.log)
        for section in ['Jezdnia','Pobocza','Przecięcia','Trasa']:
            dlg.open_section(section)
            assert dlg.sections.tabText(dlg.sections.currentIndex())==section
        dlg.select(2)
        dlg.verges[0].setValue(2.4)
        dlg.verges[1].setValue(3.2)
        assert dlg.state.layout.verges[2][:2]==(2.4,3.2)
        assert dlg.state.layout.verges[1]==project.initial.layout.verges[1]
        assert dlg.state.layout.width==project.initial.layout.width
        assert win.share_map.isEnabled()
        win.shell.export.menu().aboutToShow.emit()
        assert win.shell.export.menu().actions()[0].isEnabled()
        win.busy(True)
        assert not win.shell.rail.isEnabled() and not win.shell.export.isEnabled()
        win.busy(False)
        win.close()
        print('9A.2 OK')


if __name__=='__main__':
    run()
