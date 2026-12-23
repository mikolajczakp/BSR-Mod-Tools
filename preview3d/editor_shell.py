"""9A.2 – navigation and read-only longitudinal view of the loaded 3D world."""
from enum import IntEnum
import numpy as np
from PySide6.QtCore import Qt, QPointF, QSize, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QLabel, QPushButton, QToolButton,
                               QMenu, QScrollArea, QSizePolicy)


class Page(IntEnum):
    WORLD = 0
    OBJECTS = 1
    SKY = 2
    TERRAIN = 3
    REVIEW = 4


STYLE = """
QWidget {background:#171f24;color:#e8eff2}
QWidget#rail, QWidget#profile {background:#10181d;border-radius:7px}
QLabel#brand {color:#ff995f;font-size:15pt;font-weight:900;font-style:italic}
QLabel#title {color:#a7bec9}
QPushButton, QComboBox, QDoubleSpinBox, QLineEdit {background:#243038;border-color:#39484f}
QPushButton:hover, QToolButton#tool:hover {background:#35454d}
QPushButton:checked {color:#83e1bd;background:#21413c;border-color:#518b79}
QPushButton#primary:enabled {background:#ff9358;color:#211912;font-weight:bold}
QPushButton#primary:hover:enabled {background:#ffae7e}
QToolButton#tool {border:none;border-left:3px solid transparent;border-radius:5px;
 background:#10181d;color:#c5d3d9;font-size:9pt;font-weight:600;padding:3px 1px}
QToolButton#tool:checked {border-left-color:#ff8848;color:#ffab76;background:#392e29}
QToolButton#tool:disabled {color:#75858b}
QToolButton#tool:focus {border-bottom:1px solid #83e1bd}
QMenu {padding:5px;border:1px solid #50636a}
QMenu::item {padding:8px 18px}
QMenu::item:selected {background:#34544f}
QMenu::item:disabled {color:#798891}
QLabel#dirty {color:#ffac75;font-weight:bold}
QScrollArea {border:1px solid #334249}
"""


class Profile(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.setObjectName('profile')
        self.setAttribute(Qt.WA_StyledBackground)
        self.setFixedHeight(104)
        self.setMinimumWidth(280)
        self.setCursor(Qt.PointingHandCursor)
        self.setAccessibleName('Profil wysokości toru')
        self.setToolTip('Kliknij, aby ustawić kamerę 3D. Wybierz Trasa, aby edytować wysokość.')
        self.bind(None)

    def bind(self, axis):
        self.axis = axis
        self.station = None
        self.setVisible(axis is not None)
        if axis is not None:
            self.samples = [float(axis.z(axis.length*i/400)) for i in range(401)]
            self.low, self.high = min(self.samples), max(self.samples)
        self.update()

    def mousePressEvent(self, e):
        if self.axis is None or e.button()!=Qt.LeftButton or self.host.worker:
            return
        fraction = min(1., max(0., (e.position().x()-18)/(self.width()-36)))
        self.station = s = self.axis.length*fraction
        self.host.mode(0)
        self.host.focus(np.array([*self.axis.pos(s), self.axis.z(s)]))
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.axis is None:
            return
        axis = self.axis
        w = self.width()-36
        def at(u,z):
            return QPointF(18+u*w,56-(z-(self.high+self.low)/2)*44/max(.5,self.high-self.low))
        line = [at(i/400,z) for i,z in enumerate(self.samples)]
        with QPainter(self) as p:
            p.setRenderHint(QPainter.Antialiasing)
            p.setPen(QColor('#a9c1cb'))
            p.drawText(16,20,'PROFIL   /   '+f'{self.low:.2f} … {self.high:.2f} m')
            p.setPen(Qt.NoPen)
            p.setBrush(QColor('#264740'))
            p.drawPolygon(QPolygonF([QPointF(18,81), *line, QPointF(18+w,81)]))
            p.setPen(QPen(QColor('#81e0bd'),1.8))
            p.drawPolyline(QPolygonF(line))
            p.setPen(QColor('#a9c1cb'))
            for i in range(5):
                p.drawText(round(12+i*(w-26)/4),98,f'{axis.length*i/4:.0f} m')
            if self.station is not None:
                s = self.station
                z = axis.z(s)
                pt = at(s/axis.length,z)
                p.setPen(QColor('#ff9c64'))
                p.drawLine(QPointF(pt.x(),28),QPointF(pt.x(),82))
                p.setBrush(QColor('#ff9c64'))
                p.drawEllipse(pt,4,4)
                p.drawText(0,0,self.width()-14,30,Qt.AlignRight|Qt.AlignVCenter,
                           f'{s:.1f} m   /   Z {z:.2f} m')


def icon(path):
    pix = QPixmap()
    pix.loadFromData(f'<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 24 24"><path d="{path}" fill="none" stroke="#a8dcca" stroke-linecap="round" stroke-linejoin="round" stroke-width="1.7"/></svg>'.encode())
    return QIcon(pix)


class Shell:
    def __init__(self, host, head, body):
        self.host = h = host
        self.rail = QWidget()
        self.rail.setObjectName('rail')
        self.rail.setFixedWidth(88)
        body.insertWidget(0,self.rail)
        bar = QVBoxLayout(self.rail)
        bar.setContentsMargins(4,8,4,8)
        bar.setSpacing(2)
        self.tools = {}
        def tool(label,path,page=None,section=None):
            b = QToolButton()
            b.setObjectName('tool')
            b.setText(label)
            b.setIcon(icon(path))
            b.setIconSize(QSize(23,23))
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            b.setSizePolicy(QSizePolicy.Expanding,QSizePolicy.Preferred)
            b.setMaximumHeight(66)
            if page is not None:
                self.tools[page] = b
                b.setCheckable(True)
                b.clicked.connect(lambda:self.visit(page))
            else:
                b.setToolTip('Otwórz edytor trasy · '+label)
                b.clicked.connect(lambda:h.route_dialog(section=section))
            bar.addWidget(b)
        tool('Świat 3D','M3 7l9-5 9 5v10l-9 5-9-5z M3 7l9 5 9-5 M12 12v10',Page.WORLD)
        tool('Trasa','M4 20C21 19 2 6 20 4 M3 17v5 M20 2v5',section='Trasa')
        tool('Jezdnia','M5 21L9 3 M19 21L15 3 M12 4v3 M12 11v3 M12 18v3',section='Jezdnia')
        tool('Pobocza','M3 6h18 M3 18h18 M3 12h18 M6 4v4 M18 16v4',section='Pobocza')
        tool('Mosty','M2 9h20 M4 20V9 M20 20V9 M4 18a8 8 0 0 1 16 0',section='Przecięcia')
        tool('Teren','M2 19l8-14 5 10 3-5 5 9Z',Page.TERRAIN)
        tool('Obiekty','M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M17 14v7 M14 17h7',Page.OBJECTS)
        tool('Otoczenie','M3 16h18 M6 20h12 M6 14a6 6 0 1 1 12 0 M12 2v2 M2 7l2 2 M22 7l-2 2',Page.SKY)
        tool('Kontrola','M3 12l6 6L21 5',Page.REVIEW)
        bar.addStretch()
        review = QScrollArea()
        review.setWidgetResizable(True)
        box = QWidget()
        review.setWidget(box)
        self.review = QVBoxLayout(box)
        self.review.addWidget(QLabel('Kontrola bieżącej geometrii'))
        self.summary = QLabel('Wczytywanie…')
        self.summary.setWordWrap(True)
        self.summary.setObjectName('metrics')
        self.review.addWidget(self.summary)
        self.issues = QVBoxLayout()
        self.review.addLayout(self.issues)
        from bsrmap_dialog import run
        self.full = QPushButton('Pełna kontrola trasy')
        self.full.clicked.connect(lambda:run(h,check_only=True))
        self.review.addWidget(self.full)
        self.add = QPushButton('Dodaj do gry · Custom')
        self.add.clicked.connect(lambda:run(h,library=True))
        self.review.addWidget(self.add)
        for widget in (self.add,self.full):
            widget.setEnabled(False)
        hint = QLabel('Pełna kontrola zapisanego projektu V2 obejmuje oba kierunki, 32 pola startowe, bramki i kolizje. Ostrzeżenia nie blokują eksportu.')
        hint.setWordWrap(True)
        self.review.addWidget(hint)
        self.review.addStretch()
        h.tabs.addTab(review,'Kontrola')
        h.tabs.tabBar().hide()
        h.tabs.currentChanged.connect(self.sync)
        self.history = QLabel()
        self.sync(h.tabs.currentIndex())
        self.history.setObjectName('hint')
        self.dirty = QLabel()
        self.dirty.setObjectName('dirty')
        head.addWidget(self.dirty)
        self.check = QPushButton('Sprawdź')
        self.check.clicked.connect(lambda:self.visit(Page.REVIEW))
        head.addWidget(self.check)
        self.export = QPushButton('Eksportuj')
        self.export.setObjectName('primary')
        menu = QMenu(self.export)
        self.export.setMenu(menu)
        exports = [(menu.addAction(self.add.text()),self.add),
                   (menu.addAction('Paczka do udostępnienia · .bsrmap…'),h.share_map)]
        advanced = menu.addMenu('Zaawansowane')
        exports.extend((advanced.addAction(b.text()),b) for b in (h.publish_button,h.collision_test))
        for action,b in exports:
            action.triggered.connect(b.click)
        def refresh():
            for a,b in exports:
                a.setEnabled(b.isEnabled())
        menu.aboutToShow.connect(refresh)
        head.addWidget(self.export)
        self.timer = QTimer(h)
        self.timer.timeout.connect(self.mark)
        self.timer.start(600)

    def mark(self):
        h = self.host
        if h.worker or not h.active or h.canvas.terrain_press:
            return
        self.update_history(h.tabs.currentIndex())
        dirty = h.unsaved_layers()
        labels = [name for panel,name in ((h.terrain,'Teren'),(h.editor,'Obiekty'),(h.surroundings,'Otoczenie')) if panel in dirty]
        self.dirty.setText('● '+str(len(labels)) if labels else '')
        self.dirty.setToolTip('Do zapisania · '+', '.join(labels) if labels else '')
        if h.isWindowModified()!=bool(labels):
            h.setWindowModified(bool(labels))

    def visit(self,page):
        h = self.host
        if h.hide_tools.isChecked():
            h.hide_tools.click()
        h.tabs.setCurrentIndex(page)
        self.sync(page)

    def update_history(self,index):
        panel,name = {Page.OBJECTS:(self.host.editor,'Obiekty'),
                      Page.TERRAIN:(self.host.terrain,'Teren')}.get(index,(None,''))
        d = panel.doc if panel else None
        self.history.setText(f'{name}   ·   Ctrl+Z  {len(d.undo)}   /   Ctrl+Y  {len(d.redo)}' if d else '')

    def sync(self,index):
        self.update_history(index)
        for page,b in self.tools.items():
            b.setChecked(index==page)

    def clear(self):
        self.host.profile.bind(None)
        self.summary.setText('Brak geometrii')
        self.history.clear()
        self.full.setEnabled(False)
        self.add.setEnabled(False)
        self.dirty.clear()
        self.host.setWindowModified(False)
        self.clear_issues()

    def clear_issues(self):
        while self.issues.count():
            button = self.issues.takeAt(0).widget()
            button.hide()
            button.deleteLater()

    def bind(self,w,gallery):
        self.clear()
        if not gallery and self.host.active[1]==2:
            self.host.profile.bind(w.axis)
            self.host.profile.setVisible(not self.host.hide_tools.isChecked())
        self.full.setEnabled(self.host.share_map.isEnabled())
        self.add.setEnabled(self.host.share_map.isEnabled())
        self.review_world(w)

    def review_world(self,w):
        self.clear_issues()
        self.summary.setText(f'Długość     {w.length:.2f} m\nBramki     {len(w.gates)}\nOstrzeżenia     {len(w.warnings)}')
        for label,point in w.warnings:
            b = QPushButton(label)
            b.setEnabled(point is not None)
            b.clicked.connect(lambda _,p=point:self.host.focus(p))
            self.issues.addWidget(b)
        self.mark()

    def busy(self,value):
        for widget in (self.rail,self.export,self.check):
            widget.setEnabled(not value)

