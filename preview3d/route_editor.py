"""5I.1 • interactive control-point editing in a private project draft."""
from dataclasses import replace
from PySide6.QtCore import Qt,QTimer
import math
from PySide6.QtWidgets import QComboBox,QTabWidget
from PySide6.QtGui import QShortcut,QKeySequence
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QGridLayout,QWidget,QLabel,
    QPushButton,QLineEdit,QDoubleSpinBox,QMessageBox,QCheckBox,QScrollArea)
from route_board import Board
from elevation import Elevation
from crossing_panel import Crossings
import route


class RouteEditor(QDialog):
    def __init__(self,parent,project,loader,log):
        super().__init__(parent)
        self.loader,self.log = loader,log
        self.setWindowTitle('BSR World  /  Rysowanie trasy')
        available = self.screen().availableGeometry()
        self.resize(min(1180,available.width()-30),min(870,available.height()-50))
        self.worker = self.result = None
        self.axis = None
        self.index = -1
        self.state = project.initial
        self.live = None
        main = QHBoxLayout(self)
        self.board = Board(self)
        views = self.views = QVBoxLayout()
        main.addLayout(views,1)
        views.addWidget(self.board,3)
        self.chart = Elevation(self)
        scroll = QScrollArea()
        self.scroll = scroll
        scroll.setFixedWidth(370)
        scroll.setWidgetResizable(True)
        main.addWidget(scroll)
        panel = QWidget()
        scroll.setWidget(panel)
        self.panel = panel
        bar = QVBoxLayout(panel)
        bar.setSpacing(5)
        def label(value,role='title'):
            w = QLabel(value)
            w.setObjectName(role)
            w.setWordWrap(True)
            bar.addWidget(w)
            return w

        def button(name,action):
            b = QPushButton(name)
            b.setAutoDefault(False)
            b.clicked.connect(lambda:action())
            return b

        controls = QHBoxLayout()
        views.addLayout(controls)
        self.height_label = QLabel('Wysokość')
        controls.addWidget(self.height_label)
        self.altitude = QDoubleSpinBox()
        self.altitude.setRange(-9999,9999)
        self.altitude.setSuffix(' m')
        self.altitude.setDecimals(3)
        self.altitude.setSingleStep(.1)
        self.altitude.setKeyboardTracking(False)
        self.altitude.valueChanged.connect(self.elevate)
        controls.addWidget(self.altitude)
        controls.addStretch()
        self.smooth = button('Wygładź profil',lambda:self.commit(self.state.smooth(),self.index))
        self.smooth.setToolTip('Wygładza całą pętlę i redukuje zbyt strome odcinki profilu bazowego. Ctrl+Z cofa.')
        self.flatten = button('Wyzeruj',lambda:self.commit(self.state.update(heights=[]),self.index))
        self.flatten.setToolTip('Zeruje wysokości wszystkich punktów, zachowując mosty.')
        controls.addWidget(self.smooth)
        controls.addWidget(self.flatten)
        views.addWidget(self.chart,1)
        label('BSR   /   TRASA  V2','brand')
        bar.addWidget(button('Nowy tor od zera',self.new))
        self.name = QLineEdit()
        self.name.setStyleSheet('background:#203142;padding:7px;border-radius:4px')
        self.name.setMaxLength(48)
        bar.addWidget(self.name)
        self.origin = label('','hint')
        self.stats = label('','metrics')
        self.note = label('','hint')
        outer = bar
        self.sections = QTabWidget()
        outer.addWidget(self.sections)
        def section(name):
            page = QWidget()
            self.sections.addTab(page,name)
            layout = QVBoxLayout(page)
            layout.setContentsMargins(2,7,2,3)
            layout.setSpacing(5)
            return layout
        geometry = bar = section('Trasa')
        shoulders = section('Pobocza')
        crossings = section('Przecięcia')
        pavement = section('Jezdnia')
        row = QHBoxLayout()
        self.snap = QCheckBox('Przyciągaj co')
        self.spacing = QComboBox()
        for n in (100,50,25,10,5):
            self.spacing.addItem('1 m' if n==100 else f'{n} cm',n)
        self.spacing.activated.connect(lambda _:self.snap.setChecked(True))
        self.snap.setToolTip('Odznacz dla swobodnego ruchu z dokładnością do 1 cm.')
        row.addWidget(self.snap)
        row.addWidget(self.spacing,1)
        bar.addLayout(row)
        self.profile = {}
        bar = pavement
        label('NAWIERZCHNIA')
        self.surface = QComboBox()
        self.surface.addItems(['Asfalt','Szuter','Trawa','Piasek'])
        self.segment_surface = QComboBox()
        self.mark_boxes = []
        self.segment_surface.addItems(['Z toru','Asfalt','Szuter','Trawa','Piasek'])
        self.segment_surface.setToolTip('Od bieżącego punktu do następnego, w kierunku jazdy.')
        self.surface.activated.connect(lambda j:self.dimension('surface',('asphalt','gravel','grass','sand')[j]))
        self.segment_surface.activated.connect(self.change_surface)
        self.segment_title = QLabel()
        grid = QGridLayout()
        grid.addWidget(QLabel('Domyślna'),0,0)
        grid.addWidget(self.surface,0,1)
        grid.addWidget(self.segment_title,1,0)
        grid.addWidget(self.segment_surface,1,1)
        bar.addLayout(grid)
        label('PRZEKRÓJ   /   CAŁY TOR')
        label('Szerokość jezdni dotyczy całej trasy. Lewe i prawe pobocze ustawisz też dla wybranego punktu w karcie Pobocza.','hint')
        for key,title in [('width','Jezdnia'),('left','Lewe pobocze'),('right','Prawe pobocze')]:
            row = QHBoxLayout()
            row.addWidget(QLabel(title))
            box = QDoubleSpinBox()
            box.setRange(1. if key=='width' else .5,100)
            box.setSuffix(' m')
            box.setSingleStep(.25)
            box.setKeyboardTracking(False)
            box.valueChanged.connect(lambda value,k=key:self.dimension(k,value))
            row.addWidget(box,1)
            self.profile[key] = box
            bar.addLayout(row)
        label('Brązowy kolor oznacza szuter. Z toru przywraca domyślną nawierzchnię. Wybierz na mapie początek odcinka zgodnie ze strzałkami.','hint')
        label('LINIE NA PLANIE')
        for title in ('Białe · bramki wyścigu','Bursztynowe · zmiana nawierzchni','Turkusowe · punkty rysowania'):
            box = QCheckBox(title)
            box.setChecked(True)
            box.toggled.connect(lambda _:self.board.update())
            self.mark_boxes.append(box)
            bar.addWidget(box)
        bar.addStretch()
        bar = geometry
        self.coords = []
        self.selected = label('PUNKT')
        for title in ('X','Y','Promień domyślny'):
            row = QHBoxLayout()
            row.addWidget(QLabel(title))
            field = QDoubleSpinBox()
            field.setRange(*((.1,500) if title.startswith('Promień') else (-999999,999999)))
            field.setSuffix(' m')
            field.setSingleStep(.5)
            field.setKeyboardTracking(False)
            row.addWidget(field,1)
            bar.addLayout(row)
            field.valueChanged.connect(self.numeric)
            self.coords.append(field)
        row = QHBoxLayout()
        self.override = QCheckBox('Własny promień')
        self.corner = QDoubleSpinBox()
        self.corner.setRange(.1,500)
        self.corner.setSuffix(' m')
        self.corner.setSingleStep(.5)
        self.corner.setKeyboardTracking(False)
        self.override.toggled.connect(self.local_radius)
        self.corner.valueChanged.connect(self.local_radius)
        row.addWidget(self.override)
        row.addWidget(self.corner,1)
        bar.addLayout(row)
        grid = QGridLayout()
        bar.addLayout(grid)
        self.delete = button('Usuń punkt',self.remove)
        self.back = button('Cofnij',lambda:self.history(False))
        self.next = button('Ponów',lambda:self.history(True))
        self.close_loop = button('Zamknij pętlę',self.finish)
        for i,b in enumerate((self.delete,button('Dopasuj',self.board.fit))):
            grid.addWidget(b,i//2,i%2)
        history = QHBoxLayout()
        history.addWidget(self.back)
        history.addWidget(self.next)
        outer.addLayout(history)
        bar.addWidget(self.close_loop)
        self.save = button('Zapisz i pokaż 3D',self.build)
        self.save.setStyleSheet('QPushButton:enabled{background:#7ae2c1;color:#0c2430;font-weight:bold}')
        views.addWidget(self.save)
        bar = crossings
        label('MOSTY I SKRZYŻOWANIA')
        self.cross_hint = label('Przetnij dwie nitki zamkniętej trasy. Kliknij znacznik przecięcia na mapie.','hint')
        self.cross = Crossings(self)
        bar.addWidget(self.cross)
        bar.addStretch()
        bar = shoulders
        self.walls = QCheckBox('Ogrodzenia przy trasie')
        self.walls.toggled.connect(lambda v:self.dimension('walls',v))
        bar.addWidget(self.walls)
        self.styles = ('classic','timber','rail','stripe','ranch','mesh')
        self.fence_style = QComboBox()
        self.fence_style.addItems(['Siatka BSR','Drewniane belki','Stalowa bariera','Bariera biało-czerwona'])
        self.fence_style.addItems(['Biały płot krzyżowy','Siatka torowa · żółto-czarna'])
        self.fence_style.activated.connect(lambda j:self.dimension('fence_style',self.styles[j]))
        bar.addWidget(self.fence_style)
        self.local_styles = []
        for side,caption in enumerate(('Lewy','Prawy')):
            combo = QComboBox()
            combo.addItem(caption+' · jak na całej trasie')
            for j in range(len(self.styles)):
                combo.addItem(caption+' · '+self.fence_style.itemText(j))
            combo.activated.connect(lambda j,k=side:self.change_fence(k,j))
            self.local_styles.append(combo)
            bar.addWidget(combo)
        self.posts = QCheckBox('Słupki przy zmianie płotu')
        self.posts.clicked.connect(lambda v:self.dimension('fence_posts',v))
        bar.addWidget(self.posts)
        height_row = QHBoxLayout()
        height_row.addWidget(QLabel('Wysokość płotu'))
        self.fence_height = QDoubleSpinBox()
        self.fence_height.setRange(.3,4.)
        self.fence_height.setSingleStep(.1)
        self.fence_height.setSuffix(' m')
        self.fence_height.setKeyboardTracking(False)
        self.fence_height.setToolTip('Obie strony trasy. Reklamy dopasują się automatycznie. Pod mostem wysokość ogranicza prześwit.')
        self.fence_height.valueChanged.connect(lambda v:self.dimension('fence_height',v))
        height_row.addWidget(self.fence_height,1)
        bar.addLayout(height_row)
        self.gaps,self.spans = [],[]
        self.fence_title = label('PŁOTY   /   OD KRAWĘDZI JEZDNI')
        grid = QGridLayout()
        bar.addLayout(grid)
        for k,title in enumerate(('Lewy','Prawy')):
            grid.addWidget(QLabel(title),0,k+1)
            check = QCheckBox('Tak')
            check.toggled.connect(lambda v,j=k:self.fence(j+2,v))
            grid.addWidget(check,3,k+1)
            self.spans.append(check)
        for j,title in enumerate(('Cały tor','Punkt')):
            grid.addWidget(QLabel(title),j+1,0)
            for k in range(2):
                box = QDoubleSpinBox()
                box.setRange(0,100)
                box.setSingleStep(.05)
                box.setSuffix(' m')
                box.setSpecialValueText('Auto' if not j else 'Z toru')
                box.setKeyboardTracking(False)
                box.setToolTip('Wpisz 0, aby przywrócić ustawienie domyślne. Minimum 5 cm.')
                box.valueChanged.connect(lambda v,n=k,local=j:self.fence(n,max(.05,v) if v else None,local))
                self.gaps.append(box)
                grid.addWidget(box,j+1,k+1)
        self.span_label = QLabel()
        grid.addWidget(self.span_label,3,0)
        self.verges = []
        self.verge_title = label('POBOCZA   /   PUNKT')
        grid = QGridLayout()
        bar.addLayout(grid)
        for k,title in enumerate(('Lewe','Prawe')):
            grid.addWidget(QLabel(title),0,k+1)
        for j,title in enumerate(('Szerokość','Płot od brzegu')):
            grid.addWidget(QLabel(title),j+1,0)
            for k in range(2):
                box = QDoubleSpinBox()
                box.setRange(0,100)
                box.setSingleStep(.05 if j else .1)
                box.setSuffix(' m')
                box.setSpecialValueText('Asfalt' if j else 'Z toru')
                box.setKeyboardTracking(False)
                box.valueChanged.connect(lambda v,n=2*j+k:self.verge(n,v))
                self.verges.append(box)
                grid.addWidget(box,j+1,k+1)
        label('Płot od brzegu mierzy odstęp od zewnętrznej krawędzi pobocza w stronę asfaltu. Wpisz 0, aby wrócić do pomiaru od asfaltu.','hint')
        label('Punkt zmienia odstęp płynnie. „Tak” włącza płot do następnego punktu. Wpisz 0, aby przywrócić Auto lub Z toru.','hint')
        bar.addStretch()
        bar = geometry
        label('LPM dodaje lub przeciąga punkt. Kliknij punkt 1, aby zamknąć pętlę. Kliknij przerywany odcinek, aby wstawić punkt. W otwartym szkicu użyj Shift + LPM. PPM przesuwa widok, kółko zmienia zoom.','hint')
        bar.addStretch()
        outer.addStretch()
        for key,fn in [('Ctrl+Z',self.back.click),('Ctrl+Y',self.next.click),
                       ('Ctrl+Shift+Z',self.next.click),('Delete',self.remove),
                       ('Ctrl+S',self.save.click),('Ctrl+N',self.new)]:
            QShortcut(QKeySequence(key),self).activated.connect(
                lambda f=fn:f() if not self.worker and not self.board.drag and not self.chart.drag else None)
        self.reset(project)
        QTimer.singleShot(0,self.board.fit)

    def open_section(self,name):
        for i in range(self.sections.count()):
            if self.sections.tabText(i)==name:
                self.sections.setCurrentIndex(i)
                QTimer.singleShot(0,self,lambda:self.scroll.ensureWidgetVisible(
                    self.verges[0] if name=='Pobocza' else self.sections,0,12))
                break

    def reset(self,project):
        self.sections.setCurrentIndex(0)
        self.cross.index = 0
        if self.live:
            self.live.clear_project()
        self.project = project
        self.name.setText(project.suggestion)
        self.origin.setText('Zmiana nazwy utworzy kopię.' if project.path else
                            'Nowy projekt w WORLD_PROJECTS / Trasy' if project.source is None else
                            'Kopia z obiektami i otoczeniem. Oryginał pozostanie bez zmian.')
        self.undo,self.redo = [],[]
        self.board.pan = self.board.drag = self.board.hover = None
        self.chart.drag = self.chart.hover = None
        self.select(-1,project.initial)
        self.board.fit()

    def discard(self):
        return self.state==self.project.initial or QMessageBox.question(
            self,'Szkic trasy','Porzucić niezapisane zmiany trasy?',
            QMessageBox.StandardButton.Yes|QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)==QMessageBox.StandardButton.Yes

    def reject(self):
        if self.worker:
            return
        if self.chart.drag:
            old,i,_,_ = self.chart.drag
            self.chart.drag = None
            self.select(i,old)
        elif self.board.drag:
            state,_,i = self.board.drag
            self.board.drag = None
            self.select(i,state)
        elif self.discard():
            super().reject()

    def new(self):
        if self.discard():
            self.reset(route.Project(None,'Tor',8.))

    def select(self,i,state=None):
        self.index = i
        if state is not None:
            self.state = state
        self.refresh()

    def record(self,previous,i):
        if previous!=self.state:
            self.undo.append((previous,i))
            self.redo.clear()
        self.refresh()

    def commit(self,state,i):
        old,index = self.state,self.index
        self.state,self.index = state,i
        self.record(old,index)

    def history(self,forward):
        src,dest = (self.redo,self.undo) if forward else (self.undo,self.redo)
        if src:
            dest.append((self.state,self.index))
            self.state,self.index = src.pop()
            self.refresh()

    def numeric(self):
        x,y,r = [field.value() for field in self.coords]
        state = replace(self.state,radius=r)
        if self.index>=0 and self.sender()!=self.coords[2]:
            state = state.move(self.index,(x,y))
        self.commit(state,self.index)

    def dimension(self,key,value):
        self.commit(self.state.update(**{key:value}),self.index)

    def change_fence(self,k,j):
        if self.index>=0:
            values = list(self.state.layout.fence_styles)
            pair = list(values[self.index])
            pair[k] = ((None,)+self.styles)[j]
            values[self.index] = tuple(pair)
            self.dimension('fence_styles',tuple(values))

    def change_surface(self,j):
        if self.index>=0:
            values = list(self.state.layout.surfaces)
            values[self.index] = (None,'asphalt','gravel','grass','sand')[j]
            self.dimension('surfaces',tuple(values))

    def verge(self,k,value):
        if self.index<0:
            return
        rows = list(self.state.layout.verges)
        row = list(rows[self.index])
        row[k] = max(.1 if k<2 else .02,value) if value else None
        rows[self.index] = tuple(row)
        self.dimension('verges',tuple(rows))

    def fence(self,k,value,local=True):
        layout = self.state.layout
        if local:
            if self.index<0:
                return
            rows = list(layout.fences)
            row = list(rows[self.index])
            row[k] = value
            rows[self.index] = tuple(row)
            self.dimension('fences',tuple(rows))
        else:
            gaps = list(layout.gaps)
            gaps[k] = value
            self.dimension('gaps',tuple(gaps))

    def elevate(self,value):
        if self.index>=0:
            self.commit(self.state.elevate(self.index,value),self.index)

    def local_radius(self,*_):
        if self.index>=0:
            value = self.corner.value() if self.override.isChecked() else None
            self.commit(self.state.set_radius(self.index,value),self.index)

    def insert(self,i,p):
        try:
            self.commit(self.state.insert(i,p),i)
        except ValueError as exc:
            self.note.setText(str(exc))

    def remove(self):
        if self.index>=0:
            self.commit(self.state.remove(self.index),min(self.index,len(self.state.points)-2))

    def finish(self):
        if len(self.state.points)>=4:
            self.commit(replace(self.state,closed=True),0)

    def refresh(self):
        s,i = self.state,self.index
        count = len(s.points)
        self.axis = None
        try:
            self.axis = s.axis()
            message = 'Pętla zamknięta. Przed zapisem sprawdzę pełną siatkę V2.'
        except ValueError as exc:
            message = str(exc)
        self.chart.refresh()
        self.surface.setCurrentIndex(('asphalt','gravel','grass','sand').index(s.layout.surface))
        self.fence_style.setCurrentIndex(self.styles.index(s.layout.fence_style))
        self.fence_style.setEnabled(s.layout.walls)
        self.fence_height.blockSignals(True)
        self.fence_height.setValue(s.layout.fence_height)
        self.fence_height.setEnabled(s.layout.walls)
        self.fence_height.blockSignals(False)
        span = i>=0 and (s.closed or i+1<count)
        self.segment_title.setText(f'Odcinek {i+1} → {(i+1)%count+1}' if span else 'Wybierz punkt')
        self.posts.setChecked(s.layout.fence_posts)
        self.posts.setEnabled(s.layout.walls)
        for k,combo in enumerate(self.local_styles):
            combo.setEnabled(span and s.layout.walls and s.layout.fences[i][2+k])
            combo.setCurrentIndex(((None,)+self.styles).index(s.layout.fence_styles[i][k]) if span else 0)
        self.segment_surface.setEnabled(span)
        self.segment_surface.setCurrentIndex((None,'asphalt','gravel','grass','sand').index(s.layout.surfaces[i]) if span else 0)
        self.corridor = None
        if self.axis:
            n = max(12,math.ceil(self.axis.length/route.scene.v2.Profile.step))
            self.corridor = s.layout.corridor(self.chart.axis,[j*self.axis.length/n for j in range(n)])
        self.walls.blockSignals(True)
        self.cross.refresh()
        self.cross_hint.setVisible(not self.cross.items)
        self.verge_title.setText(f'POBOCZA   /   PUNKT {i+1}' if i>=0 else 'POBOCZA   /   WYBIERZ PUNKT')
        verge = s.layout.verges[i] if i>=0 else (None,)*4
        for k,box in enumerate(self.verges):
            box.blockSignals(True)
            box.setEnabled(i>=0 and (k<2 or s.layout.walls))
            box.setValue(verge[k] or 0)
            box.blockSignals(False)
        self.walls.setChecked(s.layout.walls)
        self.walls.blockSignals(False)
        row = s.layout.fences[i] if i>=0 else (None,None,False,False)
        self.fence_title.setText('PŁOTY   /   OD ASFALTU'+(f'   ·   PKT {i+1}' if i>=0 else ''))
        self.span_label.setText(f'{i+1} → {(i+1)%count+1}' if i>=0 and (s.closed or i+1<count) else 'Odcinek')
        for k,box in enumerate(self.gaps):
            box.blockSignals(True)
            box.setEnabled(s.layout.walls and (k<2 or (i>=0 and not verge[k])))
            if k>=2:
                box.setSpecialValueText('Brzeg' if verge[k] else 'Z toru')
            box.setValue(0 if k>=2 and verge[k] else (s.layout.gaps+row[:2])[k] or 0)
            box.blockSignals(False)
        for k,check in enumerate(self.spans):
            check.blockSignals(True)
            check.setEnabled(s.layout.walls and i>=0 and (s.closed or i+1<count))
            check.setChecked(row[k+2])
            check.setText('Tak' if row[k+2] else 'Nie')
            check.blockSignals(False)
        steep = self.chart.peak>s.layout.max_grade+1e-6
        if steep:
            message = 'Czerwone odcinki przekraczają próg nachylenia. Zmień wysokości lub wygładź profil.'
        alerts = self.corridor and self.corridor.warnings
        if alerts:
            message = (message+' ' if steep else '')+' · '.join(sorted(alerts))
        self.note.setText(message)
        self.note.setStyleSheet('color:#ffb08d' if alerts or steep or (not self.axis and s.closed) else 'color:#a1b6c8')
        self.altitude.blockSignals(True)
        self.altitude.setEnabled(i>=0)
        self.altitude.setValue(s.layout.heights[i] if i>=0 and s.layout.heights else 0.)
        self.altitude.blockSignals(False)
        self.height_label.setText(f'Z · punkt {i+1}' if i>=0 else 'Wysokość')
        self.smooth.setEnabled(bool(self.axis and s.layout.heights))
        self.flatten.setEnabled(bool(s.layout.heights))
        length = f'{self.axis.length:.1f} m' if self.axis else 'szkic'
        custom = sum(r is not None for r in s.layout.radii)
        self.stats.setText(f'{count} pkt   ·   {length}   ·   własne R: {custom}')
        for field,box in self.profile.items():
            box.blockSignals(True)
            box.setValue(getattr(s.layout,field))
            box.blockSignals(False)
        radius = s.layout.radii[i] if i>=0 else None
        self.override.blockSignals(True)
        self.override.setChecked(radius is not None)
        self.override.setEnabled(i>=0)
        self.override.blockSignals(False)
        self.corner.blockSignals(True)
        self.corner.setValue(s.radius if radius is None else radius)
        self.corner.setEnabled(radius is not None)
        self.corner.blockSignals(False)
        self.selected.setText(f'PUNKT   /   {i+1}' if i>=0 else 'WYBIERZ PUNKT')
        xy = s.points[i] if i>=0 else (0,0)
        for k,(field,value) in enumerate(zip(self.coords,(*xy,s.radius))):
            field.blockSignals(True)
            field.setEnabled(k==2 or i>=0)
            field.setValue(value)
            field.blockSignals(False)
        self.delete.setEnabled(i>=0)
        self.close_loop.setEnabled(count>=4 and not s.closed)
        self.back.setEnabled(bool(self.undo))
        self.next.setEnabled(bool(self.redo))
        self.save.setEnabled(bool(self.axis and not self.corridor.conflicts))
        self.board.update()
        if self.live:
            self.live.refresh()

    def build(self):
        if self.worker or not self.axis or self.corridor.conflicts:
            return
        name = self.name.text().strip()
        try:
            self.project.check(name)
        except (OSError,ValueError) as exc:
            self.note.setText(str(exc))
            return
        if self.live:
            self.live.pause()
        self.panel.setEnabled(False)
        self.save.setEnabled(False)
        self.board.setEnabled(False)
        self.chart.setEnabled(False)
        self.altitude.setEnabled(False)
        self.smooth.setEnabled(False)
        self.flatten.setEnabled(False)
        self.note.setText('Sprawdzam teren, zakręty i połączenia…')
        layout = replace(self.state.layout,name=name)
        self.worker = self.loader((layout,2,self.state.radius))
        self.worker.finished.connect(self.built)
        self.worker.start()

    def built(self):
        worker,self.worker = self.worker,None
        worker.deleteLater()
        self.panel.setEnabled(True)
        self.board.setEnabled(True)
        self.chart.setEnabled(True)
        self.refresh()
        world = worker.result
        name = self.name.text().strip()
        try:
            if world is None:
                raise ValueError(worker.error)
            if any(msg=='Niepełna geometria V2' for msg,_ in world.warnings):
                code = world.warnings[0][0].split()[0]
                raise ValueError({'deck_gap':'Za mały prześwit. Sprawdź najazdy i wysokości obu dróg.',
                                  'unverified_bridge':'Nie udało się potwierdzić prześwitu pod mostem.',
                                  'acute_junction':'Kąt skrzyżowania musi wynosić co najmniej 30°.',
                                  'junction_conflict':'Za mało miejsca na skrzyżowanie. Rozsuń przecięcia i łuki.',
                                  'junction_fold':'Wyprostuj dojazdy do skrzyżowania.'}.get(code,
                                  'Sprawdź nachodzenie jezdni, poboczy i płotów. '+world.warnings[0][0]))
            path = self.project.save(name,self.state)
        except (OSError,ValueError) as exc:
            self.note.setStyleSheet('color:#ffb08d')
            self.note.setText('Nie zapisano. '+str(exc))
            self.log('route_error',error=str(exc))
            if self.live:
                self.live.resume()
            return
        self.result = path,self.state.radius,world
        layout = self.state.layout
        self.log('route_save',path=path,points=len(self.state.points),length=world.length,
                 width=layout.width,left=layout.left,right=layout.right,
                 custom_radii=sum(r is not None for r in layout.radii),
                 gravel_segments=sum(layout.material(i)=='gravel' for i in range(len(layout.ctrl))),
                 local_verges=sum(any(row) for row in layout.verges),crossings=len(world.axis.crossings),
                 fence_gaps=layout.gaps,fence_overrides=sum(row!=(None,None,True,True) for row in layout.fences),
                 grade=world.grade,z_min=min(layout.heights or [0]),z_max=max(layout.heights or [0]))
        self.accept()
