"""BSR World Editor · geometry preview and editable object layer."""
from collections import OrderedDict
import json
from pathlib import Path
import sys
import time
import traceback

from copy import deepcopy
from PySide6.QtCore import Qt, QTimer, QThread, Signal
from PySide6.QtGui import QSurfaceFormat, QShortcut, QKeySequence
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import (QApplication, QLineEdit, QMainWindow, QWidget, QLabel, QPushButton,
    QComboBox, QCheckBox, QFileDialog, QVBoxLayout, QHBoxLayout, QGridLayout,
    QMessageBox, QDoubleSpinBox, QScrollArea, QTabWidget, QSplitter, QStackedLayout)
from object_panel import Panel
from environment_panel import EnvironmentPanel
from terrain_panel import TerrainPanel
from placements import CARDS
import moderngl as gl
import scene
import route
from editor_shell import Page, Profile, Shell, STYLE as SHELL_STYLE
from route_editor import RouteEditor
import paddock
from scenery import LAYERS
from renderer import Camera, Renderer

LOG = scene.ROOT/'BSR_Diagnostics'/'preview3d'
K = Qt.Key


def log(action, **data):
    try:
        LOG.mkdir(parents=True,exist_ok=True)
        with (LOG/'events.jsonl').open('a',encoding='utf-8') as f:
            f.write(json.dumps(dict(time=scene.diag.now(),action=action,**data),
                               ensure_ascii=False,default=str)+'\n')
    except OSError:
        pass
    if LOG == scene.ROOT/'BSR_Diagnostics'/'preview3d' and action in (
            'scene','exception','gl_error','invalid_context','load_error'):
        scene.diag.event(scene.ROOT,'preview3d_'+action,**data)


class Loader(QThread):
    def __init__(self,key):
        super().__init__()
        self.key = key
        self.result = None
        self.error = ''

    def run(self):
        started = time.perf_counter()
        try:
            self.result = scene.load(*self.key)
            log('assets',version=self.key[1],ms=round(1000*(time.perf_counter()-started)),
                **self.result.pack.summary())
        except Exception as e:
            self.error = str(e) or type(e).__name__
            log('load_error',source=str(self.key[0]),traceback=traceback.format_exc())


class Canvas(QOpenGLWidget):
    stats = Signal(str)
    failure = Signal(str)
    modeChanged = Signal()

    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMouseTracking(True)
        self.setMinimumSize(420,340)
        self.camera = Camera()
        self.guides = self.draft_objects = None
        self.editor = None
        self.environment = None
        self.reported_background = False
        self.object_press = False
        self.terrain = None
        self.terrain_press = self.terrain_changed = False
        self.world = self.renderer = None
        self.uploaded = None
        self.failed = False
        self.wire = self.contours = False
        self.markings = [True,True,False]
        self.issues = False
        self.textured = True
        self.layers = set(LAYERS)
        self.next_sample = time.perf_counter()+5
        self.keys = set()
        self.last = self.start = time.perf_counter()
        self.frames = 0
        self.tick = QTimer(self)
        self.tick.timeout.connect(self.animate)
        self.tick.start(16)

    def report_error(self):
        self.failed = True
        self.tick.stop()
        log('gl_error',traceback=traceback.format_exc())
        self.failure.emit('Błąd renderowania. Szczegóły w BSR_Diagnostics/preview3d/events.jsonl')

    def initializeGL(self):
        try:
            ctx = gl.create_context(require=330)
            self.renderer = Renderer(ctx)
            self.context().aboutToBeDestroyed.connect(self.cleanup)
            log('opengl',gpu=ctx.info['GL_RENDERER'],version=ctx.info['GL_VERSION'])
        except Exception:
            self.report_error()

    def cleanup(self):
        if self.renderer:
            self.makeCurrent()
            self.renderer.release()
            self.renderer = self.uploaded = None
            self.doneCurrent()

    def paintGL(self):
        if not self.renderer or self.failed:
            return
        try:
            r = self.renderer
            # Qt draws into a private framebuffer whose ID can change on resize.
            target = r.ctx.detect_framebuffer(self.defaultFramebufferObject())
            if self.world is None:
                target.use()
                target.clear(.047,.079,.114,1.,depth=1.)
                return
            if self.uploaded is not self.world:
                r.upload(self.world)
                self.uploaded = self.world
            elif self.terrain_changed:
                r.update_ground(self.world)
            self.terrain_changed = False
            if self.editor:
                r.set_objects(*self.editor.render)
            elif self.draft_objects is not None:
                r.set_objects(*self.draft_objects)
            scale = self.devicePixelRatioF()
            size = max(1,round(self.width()*scale)),max(1,round(self.height()*scale))
            r.draw(target,size,self.camera,self.wire,self.issues,self.contours,
                   self.textured,self.layers,self.environment,
                   self.terrain.brush() if self.terrain else (0.,0.,0.,0.),tuple(self.markings))
            if self.guides is not None:
                r.draw_guides(self.guides,self.camera,size)
            if r.background_error and not self.reported_background:
                self.reported_background = True
                log('environment_error',error=r.background_error)
                self.failure.emit('Brak tekstury otoczenia. Szczegóły w events.jsonl.')
            self.frames += 1
        except Exception:
            self.report_error()

    def animate(self):
        now = time.perf_counter()
        dt,self.last = min(.08,now-self.last),now
        if self.world is None or not self.isVisible() or self.window().isMinimized():
            return
        if self.keys:
            if self.terrain:
                self.terrain.cursor = None
            def direction(a,b):
                return int(a in self.keys)-int(b in self.keys)
            self.camera.advance(direction(K.Key_D,K.Key_A),direction(K.Key_W,K.Key_S),
                                direction(K.Key_E,K.Key_Q),dt,K.Key_Shift in self.keys)
        if now-self.start>.5:
            x,y,z = self.camera.eye
            if now>=self.next_sample and now-self.start<1:
                log('fps',rate=round(self.frames/(now-self.start),1),layers=sorted(self.layers),
                    textures=self.textured,wire=self.wire,issues=self.issues)
                self.next_sample = now+10
            self.stats.emit(f'{self.frames/(now-self.start):.0f} FPS    ·    X {x:.1f}    Y {y:.1f}    Z {z:.1f} m')
            self.frames,self.start = 0,now
        self.update()

    def home(self):
        if self.world:
            self.camera.reset(self.world,self.width()/max(self.height(),1))
            self.modeChanged.emit()
            self.setFocus()

    def mousePressEvent(self,e):
        self.setFocus()
        self.anchor = e.position()
        if e.button()==Qt.MouseButton.LeftButton:
            if self.terrain and self.terrain.active and self.terrain.doc and not e.modifiers() & Qt.KeyboardModifier.AltModifier:
                self.terrain_press = True
                self.terrain.point(e.position(),bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier),True)
                return
            self.object_press = bool(self.editor and not e.modifiers() & Qt.KeyboardModifier.AltModifier
                                     and self.editor.press(e.position(),bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier)))

    def mouseReleaseEvent(self,e):
        if e.button()==Qt.MouseButton.LeftButton and self.terrain_press:
            self.terrain_press = False
            self.terrain.end()
            return
        if e.button()==Qt.MouseButton.LeftButton and self.object_press:
            self.editor.release(e.position())
            self.object_press = False

    def mouseMoveEvent(self,e):
        if self.terrain and self.terrain.active:
            if self.terrain_press or not e.buttons():
                self.terrain.point(e.position(),bool(e.modifiers() & Qt.KeyboardModifier.ShiftModifier),self.terrain_press)
                return
            self.terrain.cursor = None
        if self.editor and self.editor.pending and not e.buttons():
            self.editor.preview_row(e.position())
            return
        if self.world is None or not hasattr(self,'anchor'):
            return
        d = e.position()-self.anchor
        self.anchor = e.position()
        if e.buttons() & Qt.MouseButton.LeftButton:
            if self.object_press:
                self.editor.move(e.position())
                return
            self.camera.rotate(d.x(),d.y())
            self.modeChanged.emit()
        elif e.buttons() & (Qt.MouseButton.RightButton|Qt.MouseButton.MiddleButton):
            self.camera.pan(d.x(),d.y(),self.height())

    def leaveEvent(self,e):
        if self.terrain:
            self.terrain.cursor = self.terrain.last = None
        if self.editor and self.editor.pending:
            self.editor.render = self.editor.views,-1
        super().leaveEvent(e)

    def wheelEvent(self,e):
        if self.terrain and self.terrain.active and self.terrain.doc and e.modifiers() & Qt.KeyboardModifier.ControlModifier:
            box = self.terrain.radius
            box.setValue(box.value()+e.angleDelta().y()/120)
            e.accept()
            self.update()
            return
        if self.terrain:
            self.terrain.cursor = None
        if self.world:
            self.camera.zoom(e.angleDelta().y()/120)
            e.accept()

    def keyPressEvent(self,e):
        if e.key() in (K.Key_W,K.Key_A,K.Key_S,K.Key_D,K.Key_Q,K.Key_E,K.Key_Shift):
            self.keys.add(K(e.key()))
        else:
            super().keyPressEvent(e)

    def keyReleaseEvent(self,e):
        if not e.isAutoRepeat():
            self.keys.discard(e.key())

    def focusOutEvent(self,e):
        if self.terrain_press:
            self.terrain_press = False
            self.terrain.end()
        self.keys.clear()
        super().focusOutEvent(e)


def text(value,role=''):
    label = QLabel(value)
    label.setObjectName(role)
    label.setWordWrap(True)
    return label


def button(name,fn,check=False):
    b = QPushButton(name)
    b.setCheckable(check)
    b.clicked.connect(fn)
    return b


class Preview(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('BSR  /  Edytor tras 3D[*]')
        available = self.screen().availableGeometry()
        self.resize(min(1380,available.width()-30),min(850,available.height()-50))
        self.cache = OrderedDict()
        self.worker = self.active = None
        self.options = list(scene.catalogue())
        self.showcase = len(self.options)
        self.options.append((paddock.TITLE,paddock.layout,10.))
        self.options.extend(route.catalogue())
        self.canvas = Canvas()
        self.canvas.modeChanged.connect(self.sync)
        self.canvas.failure.connect(self.error,Qt.ConnectionType.QueuedConnection)
        self.live = None
        self.setCentralWidget(QWidget())
        self.pages = QStackedLayout(self.centralWidget())
        host = self.workspace = QWidget()
        self.pages.addWidget(host)
        main = QVBoxLayout(host)
        main.setContentsMargins(10,9,10,7)
        head = QHBoxLayout()
        main.addLayout(head)
        head.addWidget(text('BSR  /  3D','brand'))
        head.addSpacing(15)
        self.tracks = QComboBox()
        self.tracks.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.tracks.setMinimumContentsLength(9)
        self.tracks.addItems([x[0] for x in self.options])
        head.addWidget(self.tracks,1)
        self.open = button('Otwórz…',self.open_file)
        self.open.setToolTip('Importuj .bsrmap lub otwórz układ JSON')
        head.addWidget(self.open)
        self.gallery = button('Padok',self.open_gallery)
        head.addWidget(self.gallery)
        self.versions = [button(f'V{i}',lambda _,v=i:self.request(v),True) for i in (1,2)]
        self.save_layers = button('Zapisz projekt',self.save_all)
        self.save_layers.setToolTip('Zapisz wszystkie zmienione warstwy  ·  Ctrl+S')
        head.addWidget(self.save_layers)
        self.styles = QComboBox()
        self.styles.addItems(['Geometria','Trasa','Pełny świat','Diagnostyka'])
        self.styles.setCurrentIndex(2)
        self.styles.setMinimumWidth(156)
        head.addWidget(self.styles)
        self.toolbar = QWidget()
        strip = QHBoxLayout(self.toolbar)
        strip.setContentsMargins(0,0,0,0)
        main.addWidget(self.toolbar)
        row = self.splitter = QSplitter(Qt.Orientation.Horizontal)
        row.setChildrenCollapsible(False)
        row.setHandleWidth(8)
        body = QHBoxLayout()
        main.addLayout(body,1)
        body.addWidget(row,1)
        viewport = QWidget()
        center = self.center_view = QVBoxLayout(viewport)
        center.setContentsMargins(0,0,0,0)
        center.addWidget(self.canvas,1)
        self.profile = Profile(self)
        center.addWidget(self.profile)
        row.addWidget(viewport)
        pane = QScrollArea()
        pane.setWidgetResizable(True)
        self.tabs = QTabWidget()
        self.tabs.setMinimumWidth(344)
        self.tabs.setMaximumWidth(590)
        self.tabs.setUsesScrollButtons(False)
        side = QWidget()
        pane.setWidget(side)
        row.addWidget(self.tabs)
        row.setStretchFactor(0,1)
        row.setSizes([1000,380])
        self.tabs.addTab(pane,'Świat')
        self.editor = self.canvas.editor = Panel(self,log)
        objects = QScrollArea()
        objects.setWidgetResizable(True)
        objects.setWidget(self.editor)
        self.tabs.addTab(objects,'Obiekty')
        self.surroundings = EnvironmentPanel(self,log)
        settings = QScrollArea()
        settings.setWidgetResizable(True)
        settings.setWidget(self.surroundings)
        self.tabs.addTab(settings,'Otoczenie')
        self.terrain = self.canvas.terrain = TerrainPanel(self,log)
        tools = QScrollArea()
        tools.setWidgetResizable(True)
        tools.setWidget(self.terrain)
        self.tabs.addTab(tools,'Teren')
        self.tabs.currentChanged.connect(self.switch_panel)
        ed = self.editor
        for key,fn in [('Ctrl+Z',ed.back.click),('Ctrl+Y',ed.next.click),('Ctrl+Shift+Z',ed.next.click),
                       ('Ctrl+C',ed.remember),('Ctrl+V',ed.paste),
                       ('Ctrl+D',ed.copy),('Delete',ed.delete),('Esc',lambda:ed.choose(-1))]:
            self.hotkey(key,lambda f=fn,k=key:self.edit_key(k,f))
        self.hotkey('Ctrl+S',self.save_all)
        bar = QVBoxLayout(side)
        bar.setSpacing(9)
        self.draw_route = button('Edytuj trasę',self.route_dialog)
        self.draw_route.setStyleSheet('QPushButton:enabled{background:#7ae2c1;color:#0c2430;font-weight:bold}')
        strip.addWidget(self.draw_route)
        self.hotkey('Ctrl+Shift+S',self.save_all)
        self.hotkey('Ctrl+N',lambda:self.route_dialog(True))
        outer = bar
        self.folds = {}
        def section(title,opened=True):
            toggle = QPushButton()
            toggle.setCheckable(True)
            toggle.setStyleSheet('QPushButton{background:#1b2c3b;color:#b9d1df;text-align:left;font-weight:600;} QPushButton:hover{background:#274354;}')
            content = QWidget()
            layout = QVBoxLayout(content)
            layout.setContentsMargins(2,1,2,4)
            def expand(on):
                toggle.setText(('−   ' if on else '+   ')+title)
                content.setVisible(on)
            self.folds[title] = toggle
            outer.addWidget(toggle)
            outer.addWidget(content)
            toggle.toggled.connect(expand)
            toggle.setChecked(opened)
            expand(opened)
            return layout
        strip.addSpacing(8)
        self.mode_buttons = []
        for i,name in enumerate(('Orbita 3D','Lot','Z góry')):
            b = button(name,lambda _,k=i:self.mode(k),True)
            strip.addWidget(b)
            self.mode_buttons.append(b)
        strip.addWidget(button('Reset · R',self.canvas.home))
        strip.addStretch()
        self.shots = {}
        self.shot_buttons = []
        strip.addWidget(text('UJĘCIA','hint'))
        for i in range(1,4):
            b = button(str(i),lambda _,n=i:self.shot(n))
            b.setObjectName('shot')
            b.setToolTip(f'Kliknij pusty numer, aby zapamiętać widok. Alt+{i} przywraca, Ctrl+{i} zastępuje.')
            strip.addWidget(b)
            self.shot_buttons.append(b)
            self.hotkey(f'Ctrl+{i}',lambda n=i:self.shot(n,True))
            self.hotkey(f'Alt+{i}',lambda n=i:self.shot(n,False))
        strip.addSpacing(8)
        self.hide_tools = button('Ukryj panel · F9',self.focus_view,True)
        strip.addWidget(self.hide_tools)
        self.hotkey('F9',self.hide_tools.click)
        bar = section('Miejsca i ostrzeżenia')
        self.jump = QComboBox()
        self.jump.activated.connect(lambda i:self.approach(self.jump.itemData(i)) if i>0 else None)
        bar.addWidget(self.jump)
        self.places = QVBoxLayout()
        bar.addLayout(self.places)
        bar = section('Warstwy')
        self.boxes = {}
        self.decor = button('Dekoracje   ·   B',self.toggle_decor,True)
        self.decor.setChecked(True)
        bar.addWidget(self.decor)
        self.hotkey('B',self.decor.click)
        layers = QGridLayout()
        bar.addLayout(layers)
        order = sorted(LAYERS,key=lambda field:field in ('lamp','tree'))
        for i,field in enumerate(order):
            label = LAYERS[field]
            box = QCheckBox(label)
            box.setChecked(True)
            self.boxes[field] = box
            box.toggled.connect(lambda on,f=field:self.layer(f,on))
            layers.addWidget(box,i//2,i%2)
        bar = section('Widok techniczny',False)
        for label,field,hot in [('Tekstury nawierzchni','textured','X'),
                                ('Siatka trójkątów','wire','M'),('Problemy','issues','G'),
                                ('Poziomice co 25 cm','contours','H')]:
            box = QCheckBox(label+'    '+hot)
            self.boxes[field] = box
            box.setChecked(getattr(self.canvas,field))
            box.toggled.connect(lambda on,f=field:self.layer(f,on))
            bar.addWidget(box)
            self.hotkey(hot,box.toggle)
        self.styles.activated.connect(self.preset)
        bar = section('Linie na jezdni',False)
        self.mark_boxes = []
        for i,title in enumerate(('Bramki przy pachołkach','Zmiana nawierzchni','Punkty rysowania trasy')):
            box = QCheckBox(title)
            box.setChecked(self.canvas.markings[i])
            box.toggled.connect(lambda on,j=i:self.set_mark(j,on))
            self.mark_boxes.append(box)
            bar.addWidget(box)
        bar = section('Geometria i statystyki',False)
        versions = QHBoxLayout()
        bar.addLayout(versions)
        for b,label in zip(self.versions,('V1 · Klasyczna','V2 · Edytor')):
            b.setText(label)
            versions.addWidget(b)
        radius = QHBoxLayout()
        bar.addLayout(radius)
        radius.addWidget(text('R domyślny'))
        self.radius = QDoubleSpinBox()
        self.radius.setRange(.1,500)
        self.radius.setSuffix(' m')
        self.radius.setValue(self.options[0][2])
        self.radius.setSingleStep(.5)
        radius.addWidget(self.radius)
        self.apply = button('Zastosuj',lambda:self.request(2))
        radius.addWidget(self.apply)
        self.info = text('Wczytywanie…','metrics')
        bar.addWidget(self.info)
        bar = section('Eksport')
        self.share_map = button('Zapisz mapę .bsrmap…',self.share_project)
        self.share_map.setToolTip('Przenośny projekt z miniaturą do otwarcia w edytorze')
        self.share_map.setEnabled(False)
        bar.addWidget(self.share_map)
        self.publish_button = button('Zapisz · raport i eksport do gry…',self.publish_track)
        self.publish_button.setToolTip('Dla zapisanych projektów V2. Zamknij grę przed eksportem.')
        self.publish_button.setEnabled(False)
        bar.addWidget(self.publish_button)
        self.collision_test = button('Próbny eksport kolizji FST',self.export_collision)
        self.collision_test.setToolTip('Zapisuje próbkę bieżącej geometrii do BSR_Diagnostics. Nie instaluje trasy.')
        self.collision_test.setEnabled(False)
        bar.addWidget(self.collision_test)
        self.model_list = QComboBox()
        self.model_list.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.model_list.setMinimumContentsLength(7)
        self.model_list.addItems(['Wszystkie modele']+[m.label for m in paddock.models()])
        self.model_list.activated.connect(self.focus_model)
        self.model_list.hide()
        head.insertWidget(4,self.model_list)
        bar = section('Sterowanie',False)
        outer.addStretch()
        bar.addWidget(text('LPM  obrót / rozglądanie\nPPM  przesuwanie · kółko  zoom\nWASD  ruch · Q/E  dół/góra\nShift  szybciej · F  lot · T  z góry\nV  zmiana geometrii · R  reset','hint'))
        self.surroundings.setToolTip('Podgląd sezonu i pogody projektu. Warunki wyścigu wybierasz w grze.')
        self.shell = Shell(self,head,body)
        foot = QHBoxLayout()
        main.addLayout(foot)
        self.status = text('Przygotowanie…')
        self.fps = QLabel()
        self.fps.setMinimumWidth(304)
        self.canvas.stats.connect(self.fps.setText)
        foot.addWidget(self.status,1)
        foot.addWidget(self.shell.history)
        foot.addWidget(self.fps)
        self.tracks.currentIndexChanged.connect(self.change)
        self.hotkey('R',self.canvas.home)
        self.hotkey('F',lambda:self.mode(0 if self.canvas.camera.fly else 1))
        self.hotkey('T',lambda:self.mode(0 if self.canvas.camera.top else 2))
        self.hotkey('V',lambda:self.request(1 if self.active and self.active[1]==2 else 2))
        QTimer.singleShot(0,lambda:self.request(2))
        QTimer.singleShot(3000,self.check_gl)

    def focus_view(self,hidden):
        if hidden:
            self.previous_tool = self.tabs.currentIndex()
            self.tabs.setCurrentIndex(Page.WORLD)
        self.shell.rail.setVisible(not hidden)
        self.profile.setVisible(not hidden and self.profile.axis is not None)
        self.tabs.setVisible(not hidden)
        if not hidden:
            self.tabs.setCurrentIndex(self.previous_tool)
        self.hide_tools.setText('Pokaż panel · F9' if hidden else 'Ukryj panel · F9')
        self.canvas.setFocus()

    def refresh_shots(self):
        for n,b in enumerate(self.shot_buttons,1):
            occupied = self.active and (self.active[0],n) in self.shots
            b.setText(f'{n}  ●' if occupied else f'{n}  +')

    def shot(self,n,store=None):
        if not self.active or self.worker:
            return
        key = self.active[0],n
        if store or (store is None and key not in self.shots):
            self.shots[key] = deepcopy(self.canvas.camera)
            self.refresh_shots()
            self.status.setText(f'Zapamiętano ujęcie {n} do końca sesji  ·  Ctrl+{n} zastępuje')
        elif key in self.shots:
            self.canvas.camera = deepcopy(self.shots[key])
            self.sync()
            self.canvas.update()
            self.status.setText(f'Przywrócono ujęcie {n}')
        else:
            self.status.setText(f'Puste ujęcie  ·  Ctrl+{n} zapamiętuje kamerę')
        self.canvas.setFocus()

    def set_mark(self,i,on):
        self.canvas.markings[i] = on
        self.canvas.update()

    def switch_panel(self,index):
        self.editor.activate(index==Page.OBJECTS)
        self.terrain.activate(index==Page.TERRAIN)

    def edit_key(self,key,fn):
        if not self.tabs.isEnabled():
            return
        if isinstance(QApplication.focusWidget(),QLineEdit):
            return
        if self.terrain.active:
            if key=='Esc':
                self.canvas.terrain_press = False
                self.terrain.end(True)
            elif key in ('Ctrl+Z','Ctrl+Y','Ctrl+Shift+Z'):
                self.terrain.history(key!='Ctrl+Z')
        elif self.editor.editing and self.editor.doc:
            fn()

    def check_gl(self):
        if not self.canvas.isValid() and not self.canvas.failed:
            log('invalid_context')
            self.error('Brak kontekstu OpenGL 3.3. Sprawdź sterownik karty graficznej.')

    def hotkey(self,key,fn):
        QShortcut(QKeySequence(key),self).activated.connect(fn)

    def layer(self,field,state):
        if field in LAYERS:
            if state:
                self.canvas.layers.add(field)
            else:
                self.canvas.layers.discard(field)
        else:
            setattr(self.canvas,field,state)
        self.sync_style()
        log('layer',layer=field,visible=state)
        self.canvas.setFocus()

    def sync_style(self):
        c = self.canvas
        gallery = bool(self.active and self.active[0]==self.showcase)
        applicable = {'custom'} if gallery else set(LAYERS)-{'curb','fence'}
        self.decor.setChecked(bool(c.layers & applicable))
        idx = -1
        if not c.wire and not c.issues and not c.contours:
            if not c.textured and not c.layers:
                idx = 0
            elif c.textured and not c.layers & applicable and {'curb','fence'}<=c.layers:
                idx = 1
            elif c.textured and (applicable|{'curb','fence'})<=c.layers:
                idx = 2
        elif c.wire and c.issues and not (c.contours or c.textured or c.layers):
            idx = 3
        self.styles.setPlaceholderText('Własne warstwy')
        self.styles.setCurrentIndex(idx)
        w = c.world
        if w is not None:
            for name in LAYERS:
                count = w.pack.counts[name]+(len(self.editor.views) if name=='custom' else 0)
                self.boxes[name].setToolTip(f'Liczba w scenie: {count}')
            extra = sum(len(v)//3 for (k,_),v in w.pack.groups.items() if k in c.layers)
            if 'custom' in c.layers:
                extra += sum(2 if item.model in CARDS else len(item.geometry())//3 for item in self.editor.views)
            profile = ''
            if w.cross_section:
                width,left,right = w.cross_section
                profile = (f'Jezdnia     {width:g} m\nPobocza   L {left:g} m   P {right:g} m\n'
                           f'Własne promienie     {w.custom_count}\n')
            self.info.setText(profile+f'Długość     {w.length:.2f} m\nNachylenie osi     {w.grade:.2%}\n'
                              f'Wierzchołki podłoża     {w.points:,}\nTrójkąty warstw     {len(w.data)+extra:,}'+
                              (f'\nRóżnica poziomów     {w.gap:.3f} m\nMin. prześwit         {w.gap-scene.v1.DECK_T:.3f} m' if w.gap is not None else ''))

    def toggle_decor(self,checked):
        for layer in LAYERS:
            if layer not in ('curb','fence'):
                self.boxes[layer].setChecked(checked)
        self.sync_style()

    def preset(self,index):
        for name,box in self.boxes.items():
            state = (index==2 and name in LAYERS or
                     index==1 and name in ('curb','fence') or
                     index in (1,2) and name=='textured' or
                     index==3 and name in ('wire','issues'))
            box.setChecked(state)
        self.sync_style()
        log('preset',mode=self.styles.currentText())
        self.canvas.setFocus()

    def sync(self):
        cam = self.canvas.camera
        current = 2 if cam.top else 1 if cam.fly else 0
        for i,b in enumerate(self.mode_buttons):
            b.setChecked(i==current)

    def mode(self,i):
        cam = self.canvas.camera
        cam.fly,cam.top = i==1,i==2
        self.sync()
        self.canvas.setFocus()

    def focus(self,p):
        if self.canvas.world:
            self.canvas.camera.focus(p)
            self.sync()
            self.canvas.setFocus()

    def approach(self,s):
        self.canvas.camera.approach(self.canvas.world.axis,s)
        self.sync()
        self.canvas.setFocus()

    def error(self,message):
        self.status.setText(message)
        QMessageBox.warning(self,'BSR World Editor',message)

    def open_gallery(self):
        self.preset(2)
        if self.tracks.currentIndex()!=self.showcase:
            self.tracks.setCurrentIndex(self.showcase)
        elif self.canvas.world:
            self.focus_model(0)

    def focus_model(self,index):
        if self.active and self.active[0]==self.showcase:
            self.model_list.setCurrentIndex(index)
            self.boxes['custom'].setChecked(True)
            paddock.aim(self.canvas.camera,paddock.models()[index-1] if index else None)
            self.sync()
            self.canvas.setFocus()

    def changed_layers(self):
        self.terrain.end()
        return self.unsaved_layers()

    def unsaved_layers(self):
        dirty = []
        if self.terrain.dirty:
            dirty.append(self.terrain)
        if self.editor.doc and self.editor.doc.saved!=self.editor.doc.items:
            dirty.append(self.editor)
        if self.surroundings.doc and self.surroundings.doc.saved!=self.surroundings.doc.value:
            dirty.append(self.surroundings)
        return dirty

    def save_all(self):
        if self.worker or not self.active:
            return
        dirty = self.changed_layers()
        for i,panel in enumerate(dirty):
            if not panel.save():
                self.shell.mark()
                self.status.setText(f'Zapis przerwany. Zapisano {i} z {len(dirty)} warstw. Sprawdź pozostałe zmiany.')
                return
        self.shell.mark()
        self.status.setText('Zapisano zmienione warstwy' if dirty else 'Brak zmian do zapisania')

    def route_dialog(self,blank=False,section='Trasa'):
        if self.worker or self.live:
            return
        dirty = self.changed_layers()
        if dirty:
            b = QMessageBox.StandardButton
            if QMessageBox.question(self,'Trasa','Zapisać zmienione warstwy przed otwarciem edytora trasy?',
                                    b.Save|b.Cancel,b.Save)!=b.Save:
                return
            if not all(panel.save() for panel in dirty):
                return
        name,src,_ = self.options[self.tracks.currentIndex()]
        try:
            project = route.Project(None,'Tor',8.) if blank or not self.active else route.Project(src,name,self.radius.value())
        except (OSError,ValueError,TypeError,KeyError) as exc:
            self.error(str(exc))
            return
        dialog = RouteEditor(self,project,Loader,log)
        dialog.open_section(section)
        log('route_open',source=name,blank=project.source is None,section=section)
        from live_route import LiveRoute
        self.live = LiveRoute(self,dialog)
        self.live.enter()

    def show_route(self,path,radius,world):
        i = next((k for k,opt in enumerate(self.options) if opt[1]==path),len(self.options))
        name = path.parent.name
        if i==len(self.options):
            self.options.append((name,path,radius))
            self.tracks.addItem(name)
        else:
            self.options[i] = (name,path,radius)
            self.tracks.setItemText(i,name)
        self.tracks.blockSignals(True)
        self.tracks.setCurrentIndex(i)
        self.tracks.blockSignals(False)
        self.radius.setValue(radius)
        self.cache.clear()
        key = (i,2,radius)
        self.cache[key] = world
        self.active = None
        self.show_world(key,world)
        self.preset(2)

    def share_project(self):
        import bsrmap_dialog
        bsrmap_dialog.run(self)

    def open_file(self):
        path,_ = QFileDialog.getOpenFileName(self,'Otwórz projekt',str(scene.ROOT/'BSR_AI_WORKSPACE'/'CUSTOM_TRACKS'),'Projekty (*.bsrmap *.json);;Mapa BSR (*.bsrmap);;Układ (*.json)')
        if path:
            p = Path(path)
            if p.suffix.lower()=='.bsrmap':
                import bsrmap_dialog
                bsrmap_dialog.run(self,p)
                return
            for k,(_,source,_) in enumerate(self.options):
                if source==p:
                    self.tracks.setCurrentIndex(k)
                    return
            self.options.append((p.parent.name+' / '+p.name,p,8.))
            self.tracks.addItem(self.options[-1][0])
            self.tracks.setCurrentIndex(len(self.options)-1)

    def change(self,index):
        if self.active and not (self.surroundings.leave() and self.terrain.leave() and self.editor.leave()):
            self.tracks.blockSignals(True)
            self.tracks.setCurrentIndex(self.active[0])
            self.tracks.blockSignals(False)
            return
        self.surroundings.doc = None
        self.surroundings.setEnabled(False)
        self.radius.setValue(self.options[index][2])
        self.request(self.active[1] if self.active else 2)

    def busy(self,value):
        self.shell.busy(value)
        self.tabs.setEnabled(not value)
        for widget in [self.open,self.tracks,self.radius,self.apply,self.gallery,self.model_list,
                       self.draw_route,self.save_layers,self.hide_tools,*self.versions]:
            widget.setEnabled(not value)

    def request(self,version):
        if self.worker:
            return
        i = self.tracks.currentIndex()
        name,src,_ = self.options[i]
        key = (i,version,self.radius.value() if version==2 else None)
        if self.active and i==self.active[0] and not self.terrain.leave():
            for k,b in enumerate(self.versions,1):
                b.setChecked(k==self.active[1])
            return
        if key in self.cache:
            self.show_world(key,self.cache[key])
            return
        self.busy(True)
        self.pending = key
        self.status.setText(f'Obliczanie · {name}  /  V{version}…')
        self.worker = Loader((src,version,key[2]))
        self.worker.finished.connect(self.loaded)
        self.worker.start()

    def loaded(self):
        task,self.worker = self.worker,None
        self.busy(False)
        task.deleteLater()
        if task.result is None:
            if self.active and self.active[0]!=self.pending[0]:
                self.canvas.world = self.canvas.uploaded = self.active = None
                self.terrain.bind(None,'',None,False)
                self.editor.doc = None
                self.editor.setEnabled(False)
                self.editor.refresh()
                self.info.setText('Brak geometrii')
                self.clear_places()
                self.shell.clear()
                self.jump.hide()
                self.canvas.update()
            for i,b in enumerate(self.versions,1):
                b.setChecked(bool(self.active and i==self.active[1]))
            self.error('Nie można zbudować wybranego wariantu. Spróbuj V1 lub innego promienia.\n'+task.error)
            return
        self.cache[self.pending] = task.result
        while len(self.cache)>6:
            self.cache.popitem(last=False)
        self.show_world(self.pending,task.result)

    def clear_places(self):
        self.jump.clear()
        while self.places.count():
            old = self.places.takeAt(0).widget()
            old.hide()
            old.deleteLater()

    def show_world(self,key,w):
        i,version,radius = key
        reset = not self.active or self.active[0]!=i
        self.active = key
        self.refresh_shots()
        name,source,_ = self.options[i]
        self.canvas.world = w = self.terrain.bind(source,name,w,version==2 and i!=self.showcase)
        self.editor.bind(source,name,w)
        self.surroundings.bind(source,name)
        if reset:
            self.canvas.home()
        for k,b in enumerate(self.versions,1):
            b.setChecked(k==version)
        self.sync_style()
        gallery = i==self.showcase
        self.model_list.setVisible(gallery)
        self.boxes['custom'].setText('Modele' if gallery else 'Moje obiekty')
        for field in ('lamp','light','cone','ad','tree','fence'):
            self.boxes[field].setVisible(not gallery and (version==1 or field not in ('tree','lamp')))
        if gallery and reset:
            self.focus_model(0)
        self.update_places(w)
        self.shell.bind(w,gallery)
        log('scene',name=name,version=version,radius=radius,triangles=len(w.data),
            warnings=[x[0] for x in w.warnings])
        self.canvas.setFocus()

    def publish_track(self):
        if self.worker or not self.active or self.active[1]!=2:
            return
        from PySide6.QtWidgets import QInputDialog
        from game_export import destination
        from export_dialog import ExportDialog
        i,_,radius = self.active
        name,src,_ = self.options[i]
        saved = next((r for n,p,r in route.catalogue() if n==name and p==src),None)
        if saved is None or abs(saved-radius)>.005 or self.radius.value()!=radius:
            self.error('Zapisz promień w edytorze trasy V2 lub przywróć zapisany promień.')
            return
        if not all(panel.save() for panel in self.changed_layers()):
            self.status.setText('Przerwano zapis warstw. Eksport anulowany.')
            return
        from review_dialog import review
        if not review(self,src,'Dalej · raport cieni'):
            return
        report = ExportDialog(self,name,name,False,review=True)
        proceed = report.exec() and report.ok
        log('export_review',project=name,ok=report.ok,
            error=None if report.ok else report.output.decode('utf8','replace')[-1000:])
        report.deleteLater()
        if not proceed:
            return
        label,ok = QInputDialog.getText(self,'Eksport do gry','Nazwa Custom Track (A–Z, a–z, 0–9, _ lub -)',text=name)
        if not ok:
            return
        root = scene.ROOT/'CustomTracks'
        label = label.strip()
        try:
            update = False
            try:
                destination(root,name,label,False)
            except FileExistsError:
                update = True
                destination(root,name,label,True)
        except (ValueError,OSError) as exc:
            self.error(str(exc))
            return
        if update and QMessageBox.question(self,'Aktualizacja toru',
                f'Zastąpić {label}? Poprzednia wersja trafi do BSR_Diagnostics.',
                QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return
        dialog = ExportDialog(self,name,label,update)
        dialog.exec()
        log('game_export',project=name,label=label,ok=dialog.ok,
            output=dialog.output.decode('utf8','replace')[-3000:])
        self.status.setText(('Wyeksportowano · ' if dialog.ok else 'Błąd eksportu · ')+label)
        dialog.deleteLater()

    def export_collision(self):
        if not self.active or self.worker or self.active[1]!=2 or self.active[0]==self.showcase:
            return
        import export_collision
        try:
            env = self.canvas.environment
            target,report = export_collision.export(self.canvas.world,self.options[self.active[0]][0],
                                                    bool(env and env.physics))
            log('collision_export',path=target,**report)
            self.status.setText(f'FST · {report["triangles"]} trójkątów · BSR_Diagnostics/preview3d/5o1')
        except Exception as exc:
            log('collision_error',error=str(exc))
            self.error(f'Nie udało się utworzyć próbki FST.\n{exc}')

    def update_places(self,w):
        i,version,radius = self.active
        gallery = i==self.showcase
        self.collision_test.setEnabled(version==2 and not gallery)
        source = self.options[i][1]
        self.publish_button.setEnabled(version==2 and not gallery and isinstance(source,Path)
                                       and source.parent.parent==route.ROOT)
        self.share_map.setEnabled(version==2 and not gallery and isinstance(source,Path)
                                  and source.parent.parent==route.ROOT)
        self.clear_places()
        if not gallery:
            self.jump.addItem('Widok z trasy…')
            places = [(0.,'Start / meta')]
            for label,stations in [('Bramka',w.gates),('Zmiana nawierzchni',w.transitions)]:
                places.extend((float(s),f'{label} {k}') for k,s in enumerate(stations,1))
            for s,label in sorted(places):
                self.jump.addItem(f'{label}   ·   {s:.1f} m',s)
            self.jump.setCurrentIndex(0)
        self.jump.setVisible(not gallery)
        for j,(label,point) in enumerate(w.targets+w.warnings):
            b = button(label,lambda _,p=point:self.focus(p))
            if j>=len(w.targets):
                b.setObjectName('warning')
            b.setEnabled(point is not None)
            self.places.addWidget(b)
            if j<len(w.targets):
                crossing = w.axis.crossings[j]
                if crossing.mode=='most':
                    lower = crossing.s2 if crossing.upper==0 else crossing.s1
                    self.places.addWidget(button('Wjazd pod most',lambda _,s=lower:self.approach(s)))
        if not w.targets and not w.warnings and not gallery:
            self.places.addWidget(text('Brak ostrzeżeń','hint'))
        name = self.options[i][0]
        variant = f'V2   /   R {radius:g} m' if radius else 'V1   /   powierzchnie FST'
        self.status.setText(f'{name}    ·    {variant}    ·    {len(w.warnings)} ostrz.')

    def closeEvent(self,event):
        if self.live:
            self.live.ed.reject()
            if self.live:
                event.ignore()
                return
        if not self.surroundings.leave() or not self.terrain.leave() or not self.editor.leave():
            event.ignore()
            return
        if self.worker:
            self.worker.finished.disconnect(self.loaded)
            self.worker.wait()
        self.canvas.cleanup()
        log('close')
        super().closeEvent(event)


STYLE = """
QSplitter::handle {background:#1b2c39;border-radius:3px}
QSplitter::handle:hover {background:#60c8ae}
QScrollBar:vertical {background:#111b26;width:10px;margin:0}
QScrollBar::handle:vertical {background:#456178;min-height:32px;border-radius:4px}
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical {height:0}
QPushButton#shot {min-width:28px;color:#8de6ca;background:#193438}
QTabBar::tab {background:#203142;padding:8px 6px;color:#c3d6e7}
QSlider::groove:horizontal {height:5px;border-radius:2px;background:#34495e}
QSlider::sub-page:horizontal {background:#56bba3;border-radius:2px}
QSlider::handle:horizontal {background:#7ae2c1;width:13px;margin:-4px 0;border-radius:6px}
QTabBar::tab:selected {background:#7ae2c1;color:#0c2430;font-weight:bold}
QTabWidget::pane {border:0}
QPushButton:disabled,QDoubleSpinBox:disabled {color:#738698}
QWidget {background:#121c27;color:#e3eaf0;font:10pt 'Segoe UI'}
QLabel#brand {color:#84eed0;font-weight:700;font-size:13pt}
QLabel#title {color:#87a2bb; font-weight:600; font-size:9pt; padding-top:7px}
QLabel#hint {color:#a1b6c8; font-size:9pt}
QLabel#metrics {padding:8px; background:#192836; border-radius:6px}
QScrollArea {border:1px solid #293d50;border-radius:8px}
QPushButton, QComboBox, QDoubleSpinBox, QLineEdit {background:#203142;border:1px solid #34495e;
 border-radius:5px;padding:6px 9px;min-height:18px}
QPushButton:hover {background:#32506a}
QPushButton:checked {background:#7ae2c1;color:#0c2430;font-weight:bold}
QPushButton#warning {color:#ffab7b;border-color:#80513d}
QCheckBox {spacing:10px}
QCheckBox::indicator {width:14px;height:14px;border:1px solid #577084;border-radius:4px}
QCheckBox::indicator:checked {background:#7ae2c1;border:1px solid #7ae2c1}
QComboBox QAbstractItemView {selection-background-color:#376486}
""" + SHELL_STYLE


def main():
    fmt = QSurfaceFormat()
    fmt.setVersion(3,3)
    fmt.setProfile(QSurfaceFormat.OpenGLContextProfile.CoreProfile)
    fmt.setDepthBufferSize(24)
    fmt.setSamples(4)
    fmt.setSwapInterval(1)
    QSurfaceFormat.setDefaultFormat(fmt)
    app = QApplication(sys.argv)
    app.setStyle('Fusion')
    app.setStyleSheet(STYLE)
    log('start')
    window = Preview()
    window.show()
    return app.exec()


if __name__=='__main__':
    def hook(kind,exc,tb):
        log('exception',traceback=''.join(traceback.format_exception(kind,exc,tb)))
        sys.__excepthook__(kind,exc,tb)
    sys.excepthook = hook
    sys.exit(main())
