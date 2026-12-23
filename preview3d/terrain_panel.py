"""Tools for one editable terrain layer per route."""
import math
import numpy as np
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QGridLayout,QLabel,QPushButton,QDoubleSpinBox,
                               QComboBox,QButtonGroup,QMessageBox,QCheckBox,QHBoxLayout)
import placements as P
import route
from sculpt import Terrain
from ground_paint import MATERIALS


class TerrainPanel(QWidget):
    def __init__(self,host,log):
        super().__init__()
        self.host,self.canvas,self.log = host,host.canvas,log
        self.doc = self.source = self.last = self.cursor = None
        self.active = False
        bar = QVBoxLayout(self)
        bar.setContentsMargins(10,10,10,10)
        def label(value,role='title'):
            w = QLabel(value)
            w.setObjectName(role)
            w.setWordWrap(True)
            bar.addWidget(w)
            return w
        def button(value,fn):
            w = QPushButton(value)
            w.clicked.connect(lambda:fn())
            return w
        label('TEREN','brand')
        self.note = label('Wybierz trasę V2.','hint')
        self.categories = QButtonGroup(self)
        tabs = QHBoxLayout()
        bar.addLayout(tabs)
        for i,title in enumerate(('Rzeźba','Grunt','Woda')):
            b = button(title,lambda k=i:self.group.button((0,4,9)[k]).click())
            b.setCheckable(True)
            self.categories.addButton(b,i)
            tabs.addWidget(b)
        self.tools = QWidget()
        bar.addWidget(self.tools)
        form = QGridLayout(self.tools)
        form.setContentsMargins(0,0,0,0)
        self.group = QButtonGroup(self)
        self.modes = ['up','down','smooth','reset']
        self.painting = False
        self.powers = [.25,1.]
        self.modes.extend(MATERIALS)
        self.modes.extend(('water','drain'))
        for i,title in enumerate(('Podnieś','Obniż','Wygładź','Przywróć',
                                  'Piasek','Ziemia','Żwir','Beton','Gumka · trawa','Woda','Usuń wodę')):
            b = button(title,self.update_tool)
            b.setCheckable(True)
            self.group.addButton(b,i)
            if i<9:
                form.addWidget(b,i//2+(1 if i<4 else 2),i%2,1,2 if i==8 else 1)
            else:
                form.addWidget(b,8,i-9)
        self.modes.append('level')
        flatten = button('Wyrównaj do Z',self.update_tool)
        flatten.setCheckable(True)
        self.group.addButton(flatten,11)
        form.addWidget(flatten,3,0,1,2)
        self.sample_height = QCheckBox('Pobierz Z na początku ruchu')
        self.sample_height.setChecked(True)
        self.target = QDoubleSpinBox()
        self.target.setDecimals(3)
        self.target.setRange(-10000,10000)
        self.target.setSingleStep(.1)
        self.target.setSuffix(' m')
        self.target.setEnabled(False)
        self.sample_height.toggled.connect(self.target.setDisabled)
        self.target_label = QLabel('Docelowe Z')
        form.addWidget(self.sample_height,4,0,1,2)
        form.addWidget(self.target_label,5,0)
        form.addWidget(self.target,5,1)
        self.edge_label = QLabel('Krawędź')
        self.edge = QComboBox()
        self.edge.addItems(['Miękka','Standardowa','Twarda'])
        self.edge.setCurrentIndex(1)
        form.addWidget(self.edge_label,6,0)
        form.addWidget(self.edge,6,1)
        self.mix = QComboBox()
        self.mix.addItems(['Ziemia · ciemna','Ziemia · glina','Ziemia · rumosz skalny'])
        self.mix.activated.connect(lambda _:self.group.button(5).click())
        form.addWidget(self.mix,14,0,1,2)
        self.verges = QCheckBox('Maluj również pobocza')
        form.addWidget(self.verges,7,0,1,2)
        self.level = QDoubleSpinBox()
        self.level.setRange(-10000,10000)
        self.level.setSingleStep(.05)
        self.level.setKeyboardTracking(False)
        self.level.setSuffix(' m')
        self.level.setToolTip('Pierwsze dotknięcie ustala poziom 15 cm nad gruntem. Zmiana Z dotyczy całej mapy.')
        self.level.valueChanged.connect(self.change_level)
        self.level_label = QLabel('Poziom wody Z')
        form.addWidget(self.level_label,9,0)
        form.addWidget(self.level,9,1)
        self.group.button(0).setChecked(True)
        self.tools.setStyleSheet('QDoubleSpinBox {padding:5px 3px} QPushButton {padding:6px 4px}')
        self.radius,self.power = QDoubleSpinBox(),QDoubleSpinBox()
        for i,(name,box,lo,hi,step,value) in enumerate([
                ('Promień',self.radius,2,80,1,10),('Siła',self.power,.01,1,.05,.25)],10):
            caption = QLabel(name)
            if box is self.power:
                self.strength = caption
            form.addWidget(caption,i,0)
            box.setRange(lo,hi)
            box.setSingleStep(step)
            box.setSuffix(' m')
            box.setValue(value)
            box.setKeyboardTracking(False)
            form.addWidget(box,i,1)
        presets = QHBoxLayout()
        for size in (2,6,15,30):
            presets.addWidget(button(f'{size} m',lambda r=size:self.radius.setValue(r)))
        form.addLayout(presets,0,0,1,2)
        self.back = button('Cofnij',lambda:self.history(False))
        self.next = button('Ponów',lambda:self.history(True))
        form.addWidget(self.back,12,0)
        form.addWidget(self.next,12,1)
        self.save_button = button('Zapisz tylko teren',self.save)
        self.save_button.setStyleSheet('QPushButton:enabled{background:#7ae2c1;color:#0c2430;font-weight:bold}')
        form.addWidget(self.save_button,13,0,1,2)
        self.info = label('','metrics')
        self.position = label('','hint')
        label('WIDOK')
        bar.addWidget(button('Widok z góry   ·   T',lambda:host.mode(0 if self.canvas.camera.top else 2)))
        for key,title in [('contours','Poziomice   ·   H'),('issues','Problemy   ·   G'),('wire','Siatka   ·   M')]:
            bar.addWidget(button(title,lambda k=key:host.boxes[k].toggle()))
        label('Ctrl + rolka zmienia promień. Alt + LPM obraca kamerę. PPM przesuwa widok. Esc anuluje ruch.','hint')
        self.help = label('','hint')
        self.show_category(0)
        bar.addStretch()
        self.tools.setEnabled(False)

    @property
    def dirty(self):
        return bool(self.doc and self.doc.dirty)

    def bind(self,source,name,w,available):
        self.cursor = self.last = self.doc = None
        self.source = w if available and w.cross_section and np.any(w.data[:,0,3]==2) else None
        self.path = route.paths(source,name)[2]
        self.tools.setEnabled(False)
        self.info.hide()
        self.position.clear()
        self.note.setText('Wybierz poprawną trasę w geometrii V2.')
        self.host.tabs.setTabText(3,'Teren')
        if self.source and (self.active or self.path.exists()):
            self.open()
        return self.doc.world if self.doc else w

    def open(self):
        try:
            self.doc = Terrain(self.source,self.path)
            self.log('terrain_load',path=self.path,offsets=len(self.doc.saved),unused=len(self.doc.unused))
        except (OSError,ValueError,TypeError,AttributeError,OverflowError) as exc:
            self.note.setText('Błąd terenu · '+str(exc))
            self.log('terrain_error',error=str(exc),path=self.path)
            return
        self.tools.setEnabled(True)
        self.info.show()
        self.sync()

    def activate(self,on):
        self.end()
        self.canvas.terrain_press = False
        self.active = on
        self.cursor = None
        if on and self.source and not self.doc:
            self.open()
            if self.doc:
                self.canvas.world = self.doc.world
                self.refresh()

    def show_category(self,k):
        self.categories.button(k).setChecked(True)
        for i in range(len(self.modes)):
            self.group.button(i).setVisible(k==(0 if i<4 or i==11 else 1 if i<9 else 2))
        self.edge.setVisible(k==0)
        self.edge_label.setVisible(k==0)
        for widget in (self.sample_height,self.target_label,self.target):
            widget.setVisible(self.group.checkedId()==11)
        self.verges.setVisible(k==1)
        self.mix.setVisible(k==1)
        self.level_label.setVisible(k==2)
        self.level.setVisible(k==2)
        self.strength.setVisible(k!=2)
        self.power.setVisible(k!=2)
        self.help.setText((
            'LPM zmienia wysokość gruntu. Shift odwraca kierunek. Jezdnia i pobocza są chronione.',
            'LPM maluje, Shift przywraca trawę. Zaznacz pobocza, aby malować aż do krawędzi jezdni.',
            'Pierwsze kliknięcie ustala poziom 15 cm nad gruntem. Zmień Z dla całej mapy. Shift usuwa wodę. Woda nie pokrywa jezdni ani poboczy.'
        )[k])

    def update_tool(self):
        self.end()
        i = self.group.checkedId()
        self.show_category(0 if i<4 or i==11 else 1 if i<9 else 2)
        self.powers[self.painting] = self.power.value()
        self.painting = 4<=i<=10
        if i==11:
            self.help.setText('Przeciągnij od punktu wzorcowego lub odznacz pobieranie i wpisz Z. Siła 1 wyrównuje środek pędzla. Jezdnia i pobocza są chronione.')
        self.radius.setMinimum(.5 if self.painting else 2)
        self.strength.setText('Krycie' if self.painting else 'Siła')
        self.power.setValue(self.powers[self.painting])
        if self.painting:
            self.host.boxes['textured'].setChecked(True)
        self.power.setSuffix(' m' if self.group.checkedId()<2 else ' ×')
        self.canvas.setFocus()

    def change_level(self,value):
        if not self.doc:
            return
        self.end()
        self.doc.before = self.doc.snapshot()
        self.doc.paint.level = value
        self.doc.finish()
        self.sync()
        self.canvas.update()

    def sync(self):
        d = self.doc
        self.level.blockSignals(True)
        self.level.setValue(d.paint.level if d.paint.level is not None else float(d.base.min())+.15)
        self.level.blockSignals(False)
        self.host.tabs.setTabText(3,'Teren •' if self.dirty else 'Teren')
        self.save_button.setEnabled(self.dirty)
        self.back.setEnabled(bool(d.undo))
        self.next.setEnabled(bool(d.redo))
        self.note.setText('Niezapisane zmiany' if self.dirty else 'Zapisano dla tej trasy' if d.original else 'Grunt bazowy')
        self.info.setText(f'Zmiana Z    {d.delta.min():+.2f} … {d.delta.max():+.2f} m\n'
                          f'Największa skarpa    {d.peak:.1f}°\nZmienione wierzchołki    {np.count_nonzero(d.delta)}'
                          +(f'\nPoza bieżącą siatką    {len(d.unused)}' if d.unused else ''))

    def refresh(self):
        w = self.doc.world
        self.canvas.uploaded = None
        self.host.editor.surface = P.Surface(w)
        self.host.editor.refresh()
        self.host.sync_style()
        self.host.update_places(w)
        self.host.shell.review_world(w)
        self.sync()
        self.canvas.update()

    def brush(self):
        if not self.active or self.cursor is None:
            return (0.,0.,0.,0.)
        return (*self.cursor,self.radius.value(),self.sign)

    def point(self,pos,shift=False,paint=False):
        if not self.active or not self.doc or not self.host.tabs.isEnabled():
            return
        canvas = self.canvas
        both = self.verges.isChecked() and 4<=self.group.checkedId()<=8
        hit = self.doc.pick(P.ray(canvas.camera,pos.x(),pos.y(),canvas.width(),canvas.height()),both)
        if hit is None:
            self.cursor = self.last = None
            self.position.setText('Wskaż teren poza jezdnią i poboczem.')
            return
        self.cursor = hit[:2]
        i = self.group.checkedId()
        if shift and i<2:
            i = 1-i
        if shift and self.painting:
            i = 10 if i>=9 else 8
        self.sign = (1,-1,0,0)[i] if i<4 else (-1 if i==8 else 0 if i==11 else 1)
        r = self.radius.value()
        inside = self.doc.free & (np.sum((self.doc.xy-self.cursor)**2,axis=1)<r*r)
        self.position.setText(f'Z {hit[2]:.2f} m   ·   {inside.sum()} wierzch.' if inside.any()
                              else 'Brak punktów w zasięgu. Przesuń pędzel lub zwiększ promień.')
        if self.painting:
            self.position.setText(self.group.button(i).text()+f'   ·   Z {hit[2]:.2f} m')
        elif self.doc.pinned:
            self.position.setText('Krawędź chroniona. Zmień pobocze lub profil trasy. Pędzel działa na sąsiedni grunt.')
        if not paint:
            return
        step = max(.1 if self.painting else .5,r*.22)
        distance = math.dist(self.last,self.cursor) if self.last is not None else 0
        if self.last is not None and distance<step:
            return
        n = max(1,int(distance/step))
        start = self.cursor if self.last is None else self.last
        if distance>r*4:
            n = 1
        mode = ('both_' if both else '')+ (('earth','loam','scree')[self.mix.currentIndex()] if i==5 else self.modes[i])
        if i==11 and self.sample_height.isChecked() and self.doc.before is None:
            self.target.setValue(float(hit[2]))
        if mode=='water' and self.doc.paint.level is None:
            self.doc.before = self.doc.snapshot()
            self.doc.paint.level = round(float(hit[2])+.15,2)
        for p in np.linspace(start,self.cursor,n+1)[1:]:
            self.doc.dab(p,mode,r,1. if i in (9,10) else self.power.value(),
                         exponent=(3.,2.,.5)[self.edge.currentIndex()],target=self.target.value())
        if i==9 and hit[2]>=self.doc.paint.level:
            self.position.setText(f'Grunt Z {hit[2]:.2f} m ponad wodą. Podnieś poziom Z lub obniż teren.')
        self.last = self.cursor
        if not self.painting:
            canvas.terrain_changed = True
        canvas.update()

    def end(self,cancel=False):
        self.last = None
        if self.doc and self.doc.before is not None:
            if cancel:
                self.doc.restore(self.doc.before)
            self.doc.finish()
            if self.painting:
                self.sync()
                self.canvas.update()
            else:
                self.refresh()

    def history(self,forward):
        if self.active and self.doc:
            self.end()
            self.doc.history(forward)
            self.refresh()

    def save(self):
        self.end()
        if not self.dirty:
            return True
        try:
            self.doc.save()
        except (OSError,ValueError) as exc:
            self.log('terrain_error',path=self.path,error=str(exc))
            self.host.error(f'Nie udało się zapisać terenu.\n{self.path}\n{exc}')
            return False
        self.log('terrain_save',path=self.path,offsets=len(self.doc.saved),slope=self.doc.peak,paint=len(self.doc.paint.saved))
        self.sync()
        return True

    def leave(self):
        self.end()
        if not self.dirty:
            return True
        b = QMessageBox.StandardButton
        answer = QMessageBox.question(self,'Teren','Zapisać zmiany terenu?',b.Save|b.Discard|b.Cancel,b.Save)
        return answer==b.Discard or (answer==b.Save and self.save())
