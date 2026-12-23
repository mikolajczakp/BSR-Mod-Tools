"""Top-down metre grid and interactive control polygon."""
import math
import road_marks
from PySide6.QtCore import Qt,QPointF,QRectF
from PySide6.QtGui import QPainter,QPen,QColor,QPolygonF,QFont
from PySide6.QtWidgets import QWidget


class Board(QWidget):
    def __init__(self,editor):
        super().__init__()
        self.ed = editor
        self.setMinimumSize(450,380)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.center = QPointF()
        self.scale = 6.
        self.drag = self.pan = self.hover = None

    def fit(self):
        points = self.ed.state.points
        if not points:
            self.center = QPointF()
            self.scale = min(self.width()/130,self.height()/90)
        else:
            x,y = zip(*points)
            self.center = QPointF((min(x)+max(x))/2,(min(y)+max(y))/2)
            layout = self.ed.state.layout
            margin = max(24,layout.width+2*max(layout.max_verges())+10)
            self.scale = min(self.width()/(max(x)-min(x)+margin),self.height()/(max(y)-min(y)+margin))
        self.update()

    def screen(self,p):
        return QPointF(self.width()/2+(p[0]-self.center.x())*self.scale,
                       self.height()/2-(p[1]-self.center.y())*self.scale)

    def world(self,q):
        return (self.center.x()+(q.x()-self.width()/2)/self.scale,
                self.center.y()-(q.y()-self.height()/2)/self.scale)

    def snap(self,q):
        cm = self.ed.spacing.currentData() if self.ed.snap.isChecked() else 1
        return tuple(round(v*100/cm)*cm/100 for v in self.world(q))

    def nearest(self,q):
        points = self.ed.state.points
        return min(((self.screen(p)-q).manhattanLength(),i) for i,p in enumerate(points))[1] if points else -1

    def segment(self,q):
        state = self.ed.state
        best,index = 13.,-1
        for i in range(len(state.points)-(not state.closed)):
            a = self.screen(state.points[i])
            d = self.screen(state.points[(i+1)%len(state.points)])-a
            t = max(0.,min(1.,QPointF.dotProduct(q-a,d)/max(.001,QPointF.dotProduct(d,d))))
            delta = q-a-t*d
            dist = math.hypot(delta.x(),delta.y())
            if dist<best:
                best,index = dist,i+1
        return index

    def mousePressEvent(self,e):
        self.setFocus()
        q = e.position()
        if e.button() in (Qt.MouseButton.RightButton,Qt.MouseButton.MiddleButton):
            self.pan = q
            return
        if e.button()!=Qt.MouseButton.LeftButton:
            return
        state = self.ed.state
        i = self.nearest(q)
        if i>=0 and (self.screen(state.points[i])-q).manhattanLength()<15:
            if i==0 and not state.closed and len(state.points)>=4:
                self.ed.finish()
                return
            self.ed.select(i)
            self.drag = (state,q,i)
        elif not state.closed and not e.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.ed.insert(len(state.points),self.snap(q))
        else:
            for j,c in enumerate(self.ed.cross.items):
                if (q-self.screen((c.x,c.y))).manhattanLength()<19:
                    self.ed.cross.select(j)
                    self.ed.sections.setCurrentIndex(2)
                    self.ed.scroll.ensureWidgetVisible(self.ed.cross)
                    return
            index = self.segment(q)
            if index>=0:
                self.ed.insert(index,self.snap(q))
            else:
                self.ed.select(-1)

    def mouseMoveEvent(self,e):
        q = e.position()
        self.hover = q
        if self.pan is not None:
            d = (q-self.pan)/self.scale
            self.center += QPointF(-d.x(),d.y())
            self.pan = q
        elif self.drag:
            state,start,i = self.drag
            if (start-q).manhattanLength()>3:
                point = self.snap(q)
                self.ed.select(i,state.move(i,point))
        self.update()

    def mouseReleaseEvent(self,e):
        if e.button()==Qt.MouseButton.LeftButton and self.drag:
            state,_,i = self.drag
            self.drag = None
            self.ed.record(state,i)
        else:
            self.pan = None

    def leaveEvent(self,e):
        self.hover = None
        self.update()

    def wheelEvent(self,e):
        q = e.position()
        before = QPointF(*self.world(q))
        self.scale = max(.08,min(95.,self.scale*1.16**(e.angleDelta().y()/120)))
        self.center += before-QPointF(*self.world(q))
        self.update()

    def paintEvent(self,e):
        p = QPainter(self)
        p.fillRect(self.rect(),QColor('#0d1722'))
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        def pen(color,w=1,dash=False):
            pn = QPen(QColor(color),w)
            pn.setCapStyle(Qt.PenCapStyle.RoundCap)
            pn.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            if dash:
                pn.setStyle(Qt.PenStyle.DashLine)
            p.setPen(pn)
        left,top = self.world(QPointF())
        right,bottom = self.world(QPointF(self.width(),self.height()))
        step = next(s for s in (1,2,5,10,20,50,100,200,500,1000,2000,5000) if s*self.scale>=36)
        for i in range(math.ceil(left/step),math.floor(right/step)+1):
            pen('#335367' if i==0 else '#1a3041')
            p.drawLine(self.screen((i*step,top)),self.screen((i*step,bottom)))
        for i in range(math.ceil(bottom/step),math.floor(top/step)+1):
            pen('#335367' if i==0 else '#1a3041')
            p.drawLine(self.screen((left,i*step)),self.screen((right,i*step)))
        state,axis = self.ed.state,self.ed.axis
        if axis:
            corridor = self.ed.corridor
            samples = [axis.at(s) for s in corridor.stations]
            points = [self.screen(q) for q in samples]
            p.setPen(Qt.PenStyle.NoPen)
            for col,color in [(3,'#31695c'),(0,'#486635')]:
                edge = [self.screen((x-v*r[col],y+u*r[col])) for (x,y,u,v),r in zip(samples,corridor.rows)]
                p.setBrush(QColor(color))
                p.drawPolygon(QPolygonF(points+[points[0],edge[0]]+edge[::-1]),Qt.FillRule.WindingFill)
            p.setBrush(Qt.BrushStyle.NoBrush)
            polygon = QPolygonF(points+[points[0]])
            w = state.layout.width*self.scale
            for color,size in [('#95b4c6',w+2),('#384b5c',w)]:
                pen(color,max(size,1))
                p.drawPolyline(polygon)
            if any(corridor.gravel) or any(corridor.grass) or any(corridor.sand):
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor('#b58350'))
                half = state.layout.width/2
                sides = [[self.screen((x-v*d,y+u*d)) for d in (-half,half)] for x,y,u,v in samples]
                p.setRenderHint(QPainter.RenderHint.Antialiasing,False)
                for j,gravel in enumerate(corridor.gravel):
                    if gravel or corridor.grass[j] or corridor.sand[j]:
                        p.setBrush(QColor('#b58350' if gravel else '#e1be82' if corridor.sand[j] else '#619747'))
                        p.drawPolygon(QPolygonF(sides[j]+sides[(j+1)%len(sides)][::-1]))
                p.setRenderHint(QPainter.RenderHint.Antialiasing)
                p.setBrush(Qt.BrushStyle.NoBrush)
            pen('#84ebca',1.8)
            p.drawPolyline(polygon)
            for side,spans in corridor.edges.items():
                pen('#ffd37a' if side>0 else '#ff997c',1.45)
                for _,_,a,b in spans:
                    p.drawLine(self.screen(a),self.screen(b))
            pen('#ff434d',4)
            for a,b in corridor.conflicts:
                p.drawLine(self.screen(a),self.screen(b))
            arrows = max(1,min(24,int(axis.length*self.scale/145)))
            for i in range(arrows):
                x,y,u,v = axis.at(i*axis.length/arrows)
                c = self.screen((x,y))
                d = QPointF(u,-v)
                r = QPointF(v,u)
                pen('#ffd681' if i==0 else '#89efd1',2.5)
                if i==0:
                    p.drawLine(c-r*w/2,c+r*w/2)
                for sign in (-1,1):
                    p.drawLine(c+d*5,c-d*4+r*(sign*5))
            gates,changes,guides = (box.isChecked() for box in self.ed.mark_boxes)
            def stripe(s,color,width,dashed=False,min_half=0):
                x,y,u,v = axis.at(s)
                centre = self.screen((x,y))
                half = QPointF(v,u)*max(w*.49,min_half)
                pen(color,width,dashed)
                p.drawLine(centre-half,centre+half)
            if guides:
                for s in axis.knot_s[1:]:
                    stripe(s,'#995ff1db',1.,True,12)
            if gates:
                for s in road_marks.checkpoints(state.layout,corridor.axis):
                    stripe(s,'#bafffdf5',1.25)
            if changes:
                for s in road_marks.boundaries(corridor):
                    shift = max(.078,1./self.scale)
                    for d in (-shift,shift):
                        stripe(s+d,'#ccffcf78',max(1.,.062*self.scale),min_half=12)
        points = [self.screen(q) for q in state.points]
        if points:
            pen('#839bad' if axis or not state.closed else '#ff9276',1.45,True)
            p.drawPolyline(QPolygonF(points+([points[0]] if state.closed else [])))
            if not state.closed and self.hover is not None:
                pen('#75dcbf',1.6,True)
                p.drawLine(points[-1],self.screen(self.snap(self.hover)))
        p.setFont(QFont('Segoe UI',9,600))
        for j,c in enumerate(self.ed.cross.items):
            q = self.screen((c.x,c.y))
            if c.mode=='most':
                s = c.s2 if c.upper else c.s1
                _,_,u,v = axis.at(s)
                d = QPointF(u,-v)*(16+state.layout.width*self.scale*.65)
                pen('#ffd37a',4)
                p.drawLine(q-d,q+d)
            pen('#ffffff' if j==self.ed.cross.index else '#172532',2)
            p.setBrush(QColor('#193144'))
            p.drawEllipse(q,14,14)
            pen('#ffe094')
            p.drawText(QRectF(q.x()-16,q.y()-10,32,20),Qt.AlignmentFlag.AlignCenter,
                       ('M' if c.mode=='most' else 'S')+str(j+1))
            p.setBrush(Qt.BrushStyle.NoBrush)
        for i,c in enumerate(points):
            color = '#ffcb77' if i==0 else '#81e7c9'
            radius = state.layout.radii[i]
            if radius is not None:
                pen('#ffc086')
                p.drawText(c+QPointF(13,-13),f'R {radius:g}')
                color = '#ffc086'
            if i==self.ed.index:
                pen('#ffffff',2)
                p.drawEllipse(c,13,13)
            pen('#08141d',1.5)
            p.setBrush(QColor(color))
            size = 10 if i<99 else 12
            p.drawEllipse(c,size,size)
            p.drawText(QRectF(c.x()-16,c.y()-10,32,20),Qt.AlignmentFlag.AlignCenter,str(i+1))
        if not points:
            pen('#a7c7d9')
            p.drawText(self.rect(),Qt.AlignmentFlag.AlignCenter,'Kliknij, aby ustawić pierwszy punkt trasy')
        pen('#9fbdd2')
        cursor = '   ·   X %.2f   Y %.2f m'%self.snap(self.hover) if self.hover is not None else ''
        p.drawText(16,self.height()-16,f'Siatka {step} m{cursor}')
        p.end()
