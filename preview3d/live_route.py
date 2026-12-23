"""Live V2 route editing. One existing Qt GL canvas, one CPU job and one pending draft."""
from copy import deepcopy
import numpy as np
import re
from PySide6.QtCore import QPointF
from PySide6.QtCore import Qt, QObject, QThread, QTimer, Slot
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel,
                               QPushButton, QSplitter, QSizePolicy)
import placements
import scene
import sculpt


class Rebuild(QThread):
    """No GL, editor state, project writes or widget calls in this thread."""
    def __init__(self, revision, draft, terrain, items):
        super().__init__()
        self.revision = revision
        self.draft = deepcopy(draft)
        self.terrain = terrain
        self.items = items
        self.result = None
        self.error = ''

    def run(self):
        try:
            w = scene.load(self.draft.layout, 2, self.draft.radius)
            if any(msg=='Niepełna geometria V2' for msg,_ in w.warnings):
                raise ValueError('Niepełna geometria V2. Sprawdź przecięcia i prześwit.')
            if self.isInterruptionRequested():
                return
            if self.terrain and self.terrain.exists() and w.cross_section:
                w = sculpt.Terrain(w,self.terrain).world
            if self.items:
                surface = placements.Surface(w)
                self.items = tuple(surface.ground(m) for m in self.items)
            self.result = w
        except Exception as exc:
            self.error = str(exc) or type(exc).__name__


def guides(ed, pending):
    """Instant preview during a drag, before the textured mesh is ready."""
    axis = ed.chart.axis
    if axis is None:
        return None
    vertices = []
    half = ed.state.layout.width/2
    if pending:
        # Sample the same cross-sections as the 2D plan, including local L/R overrides.
        corridor = ed.corridor
        n = len(corridor.rows)
        previous = None
        for j in [*range(0,n,max(1,(n+799)//800)),0]:
            s = corridor.stations[j]
            x,y,dx,dy = axis.at(s)
            z = axis.z(s)+.05
            row = []
            for k,d in enumerate(corridor.rows[j]):
                color = (.4,.98,.79) if k in (1,2) else (.45,.72,1.)
                row.append((x-dy*d,y+dx*d,z,*color))
            if previous:
                for a,b in zip(previous,row):
                    vertices.extend((a,b))
            previous = row
    if 0<=ed.index<len(axis.knot_s):
        s = axis.knot_s[ed.index]
        x,y,dx,dy = axis.at(s)
        z = axis.z(s)+.08
        for offset in (-.08,.08):
            for d in (-half-.6,half+.6):
                vertices.append((x-dy*d+dx*offset,y+dx*d+dy*offset,z,1.,.51,.19))
        vertices.extend([(x,y,z,1.,.51,.19),(x,y,z+1.6,1.,.51,.19)])
    return np.asarray(vertices,dtype='f4') if vertices else None


class LiveRoute(QObject):
    def __init__(self, host, ed):
        super().__init__(ed)
        self.host,self.ed,self.canvas = host,ed,host.canvas
        self.job = self.draft = None
        self.revision = 0
        self.paused = self.ready = self.closed = False
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.launch)
        self.terrain = host.terrain.path if ed.project.source is not None else None
        self.items = tuple(host.editor.doc.items) if ed.project.source is not None and host.editor.doc else ()

    def enter(self):
        h,e,c = self.host,self.ed,self.canvas
        self.saved = (c.world,c.camera,c.editor,c.terrain,c.environment,c.layers,c.textured,
                      c.issues,c.contours,c.wire,c.markings,c.terrain_changed)
        self.shortcuts = [a for a in h.findChildren(QShortcut,options=Qt.FindDirectChildrenOnly) if a.isEnabled()]
        for a in self.shortcuts:
            a.setEnabled(False)
        h.shell.timer.stop()
        c.camera = deepcopy(c.camera)
        c.keys.clear()
        c.terrain = c.editor = None
        c.object_press = c.terrain_press = c.terrain_changed = False
        c.wire = c.contours = c.issues = False
        c.textured = True
        from scenery import LAYERS
        c.layers = set(LAYERS)
        c.markings = [True,True,False]
        c.world = None
        if e.project.source is None:
            c.environment = None
        self.minimum = c.minimumSize()
        c.setMinimumSize(250,180)
        e.setWindowFlags(Qt.Widget)
        h.pages.addWidget(e)
        e.views.removeWidget(e.board)
        e.board.setMinimumSize(260,230)
        self.split = QSplitter(Qt.Horizontal)
        self.split.setChildrenCollapsible(False)
        self.split.addWidget(e.board)
        self.split.addWidget(c)
        self.split.setSizes([410,480])
        e.views.insertWidget(0,self.split,4)
        e.chart.setMinimumHeight(116)
        e.chart.setMaximumHeight(185)
        self.toolbar = QHBoxLayout()
        e.views.insertLayout(0,self.toolbar)
        def button(label,fn,check=False):
            b = QPushButton(label)
            b.setAutoDefault(False)
            b.setCheckable(check)
            b.clicked.connect(fn)
            self.toolbar.addWidget(b)
            return b
        self.back = button('← Świat',e.reject)
        self.back.setToolTip('Wróć bez zapisu · Esc')
        self.plan = button('Plan',lambda:self.mode(0),True)
        self.both = button('Plan + 3D',lambda:self.mode(1),True)
        self.three = button('3D',lambda:self.mode(2),True)
        self.problem = button('Pokaż błąd',self.locate)
        self.toolbar.addStretch()
        self.follow = button('Śledź punkt',self.track,True)
        self.follow.setToolTip('Utrzymuj kamerę przy zaznaczonym punkcie osi')
        button('Cały tor',self.home)
        self.status = QLabel()
        self.status.setSizePolicy(QSizePolicy.Ignored,QSizePolicy.Fixed)
        e.views.insertWidget(2,self.status)
        e.save.setText('Zapisz projekt i wróć do świata 3D')
        e.live = self
        e.finished.connect(self.finish)
        h.pages.setCurrentWidget(e)
        QShortcut(QKeySequence('Esc'),e).activated.connect(e.reject)
        self.mode(1)
        self.refresh()

    def mode(self,index):
        for i,b in enumerate((self.plan,self.both,self.three)):
            b.setChecked(i==index)
        self.ed.board.setVisible(index!=2)
        self.canvas.setVisible(index!=0)
        QTimer.singleShot(0,self.ed,self.ed.board.fit)

    def message(self,msg,error=False):
        self.status.setTextFormat(Qt.PlainText)
        self.status.setText(msg)
        self.status.setToolTip(msg)
        self.status.setStyleSheet('color:'+('#ffad75' if error else '#81e0bd'))

    def home(self):
        self.follow.setChecked(False)
        self.canvas.home()
        self.ed.board.fit()

    def track(self):
        e,c = self.ed,self.canvas
        axis = e.chart.axis
        if self.follow.isChecked() and c.world and axis and 0<=e.index<len(axis.knot_s):
            s = axis.knot_s[e.index]
            cam = c.camera
            cam.fly = cam.top = False
            cam.target = np.array([*axis.pos(s),axis.z(s)])
            cam.distance = min(cam.distance,23.)
            c.update()

    def clear_project(self):
        self.terrain = None
        self.items = ()
        self.canvas.world = self.canvas.environment = None
        self.canvas.guides = None
        self.draft = None

    def locate(self):
        e = self.ed
        if not e.state.points:
            return
        if e.corridor and e.corridor.conflicts:
            xy = np.mean(e.corridor.conflicts[0],axis=0)[:2]
            index = int(np.argmin(np.linalg.norm(np.asarray(e.state.points)-xy,axis=1)))
        else:
            match = re.search(r'(?:Punkt|Łuki) (\d+)',e.note.text())
            pts = np.asarray(e.state.points)
            index = int(match[1])-1 if match else int(np.argmin(np.linalg.norm(pts-np.roll(pts,1,axis=0),axis=1)))
            xy = pts[index]
        e.select(index)
        if e.board.isHidden():
            self.mode(1)
        def center():
            e.board.center = QPointF(*xy)
            e.board.scale = max(e.board.scale,12.)
            e.board.update()
        QTimer.singleShot(0,e,center)

    def refresh(self):
        if self.paused or self.closed:
            return
        e,c = self.ed,self.canvas
        self.track()
        if self.draft is e.state:
            c.guides = guides(e,self.ready or self.job is not None or self.timer.isActive())
            return
        self.draft = e.state
        self.revision += 1
        self.timer.stop()
        self.ready = False
        valid = e.axis is not None and not e.corridor.conflicts
        self.problem.setVisible(not valid and bool(e.state.points) and e.state.closed)
        self.problem.setToolTip(e.note.text())
        c.guides = guides(e,valid)
        if not valid:
            self.message('Zamknij poprawną pętlę, aby zobaczyć 3D.' if not c.world else
                         'Ostatni poprawny widok 3D • popraw szkic lub cofnij zmianę.',True)
            c.update()
            return
        self.message('Przeliczam 3D…   •   turkusowa jezdnia   /   niebieskie pobocza')
        self.timer.start(145)

    def launch(self):
        if self.closed or self.paused:
            return
        if self.job:
            self.ready = True
            return
        self.ready = False
        self.job = Rebuild(self.revision,self.draft,self.terrain,self.items)
        self.job.finished.connect(self.complete)
        self.job.start()

    @Slot()
    def complete(self):
        job = self.sender()
        if job is None or self.job is not job:
            return
        self.job = None
        job.deleteLater()
        if self.closed or self.paused:
            return
        if self.revision==job.revision:
            c = self.canvas
            w = job.result
            if w is None:
                self.message('3D bez aktualizacji • '+job.error,True)
            else:
                first = c.world is None
                c.world = w
                c.draft_objects = (job.items,-1)
                c.guides = guides(self.ed,False)
                if first:
                    c.camera.reset(w,c.width()/max(1,c.height()))
                else:
                    c.camera.span = w.radius_world
                self.track()
                c.update()
                self.message(f'3D   •   {w.length:.1f} m   /   {len(w.warnings)} ostrz.   ·   LPM obrót   PPM przesuń   Kółko zoom')
        if self.ready:
            self.launch()

    def pause(self):
        self.paused = True
        self.timer.stop()
        self.ready = False
        if self.job:
            job,self.job = self.job,None
            job.requestInterruption()
            job.wait()
            job.deleteLater()

    def resume(self):
        self.paused = False
        self.draft = None
        self.refresh()

    @Slot(int)
    def finish(self,result):
        if self.closed:
            return
        self.closed = True
        self.pause()
        h,e,c = self.host,self.ed,self.canvas
        c.keys.clear()
        c.guides = c.draft_objects = None
        c.setMinimumSize(self.minimum)
        h.center_view.insertWidget(0,c,1)
        (c.world,c.camera,c.editor,c.terrain,c.environment,c.layers,c.textured,
         c.issues,c.contours,c.wire,c.markings,c.terrain_changed) = self.saved
        c.show()
        h.pages.setCurrentWidget(h.workspace)
        h.pages.removeWidget(e)
        e.live = h.live = None
        for a in self.shortcuts:
            a.setEnabled(True)
        h.shell.timer.start()
        h.sync()
        if result and e.result:
            h.show_route(*e.result)
        c.setFocus()
        c.update()
        e.deleteLater()

