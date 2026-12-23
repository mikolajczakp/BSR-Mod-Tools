"""Height handles and actual V2 longitudinal profile, including bridge ramps."""
from copy import copy
from dataclasses import replace
import math
from PySide6.QtCore import Qt,QPointF,QRectF
from PySide6.QtGui import QPainter,QPen,QColor,QPolygonF
from PySide6.QtWidgets import QWidget
import scene


class Elevation(QWidget):
    def __init__(self,editor):
        super().__init__()
        self.ed = editor
        self.setMouseTracking(True)
        self.setMinimumHeight(155)
        self.setMaximumHeight(220)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.drag = self.hover = self.key = None
        self.axis = None
        self.samples = []
        self.lo,self.hi = -1.,1.

    def refresh(self):
        ed = self.ed
        self.axis = ed.axis
        self.samples = []
        self.peak = 0.
        if self.axis is None:
            self.update()
            return
        base = self.axis
        s = ed.state
        # While moving a point in plan, only draw the base heights. Computing
        # crossings on every horizontal mouse sample is expensive on long laps.
        if not ed.board.drag:
            key = (tuple(map(tuple,s.points)),s.layout.width,s.radius,s.layout.radii)
            if self.key!=key:
                self.crossings = scene.v1.find_crossings(base,s.layout.width)
                self.key = key
            if self.crossings:
                layout = s.layout
                if layout.walls:
                    layout = replace(layout,fence_gap=max(layout.max_verges())-scene.v1.SHOULDER_EXTRA)
                self.axis = copy(base)
                scene.v1.apply_crossings(layout,self.axis,crossings=[copy(c) for c in self.crossings])
        axis = self.axis
        count = max(350,math.ceil(axis.length/.5))
        stations = set(axis.length*i/count for i in range(count+1))
        for a,b in zip(axis.knot_s,axis.knot_s[1:]+[axis.length]):
            stations.update((a,(a+b)*.5))
        for d in sorted(stations):
            z,grade = axis._height(d)
            self.samples.append((d,z,grade))
            self.peak = max(self.peak,abs(grade))
        if not self.drag:
            z = axis.knot_z+[pt[1] for pt in self.samples]
            middle = (max(z)+min(z))*.5
            span = max(1.5,(max(z)-min(z))*.72)
            self.lo,self.hi = middle-span,middle+span
        self.update()

    def at(self,s,z):
        return QPointF(57+(self.width()-85)*s/self.axis.length,
                       35+(self.height()-65)*(self.hi-z)/(self.hi-self.lo))

    def handles(self):
        for i,s in enumerate(self.axis.knot_s):
            yield i,self.at(s,self.axis.knot_z[i])
        yield 0,self.at(self.axis.length,self.axis.knot_z[0])

    def mousePressEvent(self,e):
        if not self.axis or e.button()!=Qt.MouseButton.LeftButton:
            return
        self.setFocus()
        pos = e.position()
        i,q = min(self.handles(),key=lambda entry:(entry[1]-pos).manhattanLength())
        if (q-pos).manhattanLength()<=16:
            self.drag = (self.ed.state,i,pos.y(),self.axis.knot_z[i])
            self.ed.select(i)

    def mouseMoveEvent(self,e):
        if not self.axis:
            return
        self.hover = e.position().x()
        if self.drag:
            old,i,y,z = self.drag
            delta = (y-e.position().y())*(self.hi-self.lo)/(self.height()-65)
            height = min(9999,max(-9999,z+delta))
            self.ed.select(i,old.elevate(i,height) if abs(delta)>.001 else old)
        self.update()

    def mouseReleaseEvent(self,e):
        if self.drag and e.button()==Qt.MouseButton.LeftButton:
            old,i,_,_ = self.drag
            self.drag = None
            self.ed.record(old,i)

    def leaveEvent(self,e):
        self.hover = None
        self.update()

    def paintEvent(self,e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(),QColor('#0a1520'))
        p.setPen(QColor('#93afc4'))
        if not self.axis:
            p.drawText(self.rect(),Qt.AlignmentFlag.AlignCenter,'Profil pojawi się po zamknięciu poprawnej pętli.')
            return
        limit = self.ed.state.layout.max_grade
        p.drawText(12,21,'PROFIL   /   '+f'maks. {self.peak:.1%}   ·   próg {limit:.1%}')
        p.setPen(QColor('#ffae92' if self.peak>limit+1e-6 else '#81e7c9'))
        if self.hover is not None:
            s = min(1.,max(0.,(self.hover-57)/(self.width()-85)))*self.axis.length
            z,dz = self.axis._height(s)
            info = f'{s:.1f} m   ·   Z {z:.2f} m   ·   {dz:+.1%}'
        elif self.axis.patches:
            info = 'Linia przerywana · profil bazowy'
        else:
            info = 'Przeciągnij punkt w pionie'
        p.drawText(QRectF(0,2,self.width()-13,26),Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter,info)
        for i in range(5):
            z = self.lo+(self.hi-self.lo)*i/4
            s = self.axis.length*i/4
            q = self.at(s,z)
            p.setPen(QColor('#243b4c'))
            p.drawLine(self.at(s,self.lo),self.at(s,self.hi))
            p.drawLine(self.at(0,z),self.at(self.axis.length,z))
            p.setPen(QColor('#96acbf'))
            p.drawText(QRectF(0,q.y()-10,50,20),Qt.AlignmentFlag.AlignRight|Qt.AlignmentFlag.AlignVCenter,f'{z:.2f}')
            p.drawText(QRectF(q.x()-29,self.height()-22,58,18),Qt.AlignmentFlag.AlignCenter,f'{s:.0f} m')
        if self.axis.patches:
            p.setPen(QPen(QColor('#c79f67'),1.5,Qt.PenStyle.DashLine))
            p.drawPolyline(QPolygonF([self.at(s,self.ed.axis.z(s)) for s,_,_ in self.samples]))
        for a,b in zip(self.samples,self.samples[1:]):
            steep = max(abs(a[2]),abs(b[2]))>limit+1e-6
            p.setPen(QPen(QColor('#ff795f' if steep else '#71dec0'),2.3))
            p.drawLine(self.at(*a[:2]),self.at(*b[:2]))
        if self.hover is not None:
            x = max(57,min(self.width()-28,self.hover))
            p.setPen(QColor('#accbd9'))
            p.drawLine(QPointF(x,35),QPointF(x,self.height()-30))
        for i,c in self.handles():
            chosen = i==self.ed.index
            p.setPen(QPen(QColor('#ffffff' if chosen else '#0a1520'),2))
            p.setBrush(QColor('#ffc777' if chosen or not i else '#71dec0'))
            p.drawEllipse(c,6,6)
            if chosen or len(self.axis.knot_s)<26:
                p.setPen(QColor('#e5edf3'))
                p.drawText(c+QPointF(6,-7),str(i+1))
        p.end()
