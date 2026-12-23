"""Qt bindings for the editable object layer."""
from dataclasses import replace
import math
import json
from collections import Counter
import unicodedata
import numpy as np
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QLabel, QPushButton,QTabWidget,QLineEdit,
    QDoubleSpinBox, QComboBox, QMessageBox, QCheckBox, QSpinBox)
import placements as P
import scene


FAVORITES = scene.ROOT/'BSR_AI_WORKSPACE'/'WORLD_PROJECTS'/'model_favorites.json'


def normalized(text):
    text = text.casefold().replace('ł','l').replace('_',' ')
    return ''.join(ch for ch in unicodedata.normalize('NFD',text) if not unicodedata.combining(ch))


class Panel(QWidget):
    def __init__(self,host,log):
        super().__init__()
        self.host,self.canvas,self.log = host,host.canvas,log
        self.doc = self.pending = self.drag = None
        self.clipboard = None
        self.row_start = None
        self.quantity = 1
        self.editing = False
        self.render = (),-1
        self.views = ()
        bar = QVBoxLayout(self)
        bar.setSpacing(6)

        def label(value,role='title'):
            w = QLabel(value)
            w.setObjectName(role)
            w.setWordWrap(True)
            bar.addWidget(w)
            return w

        def row():
            layout = QHBoxLayout()
            bar.addLayout(layout)
            return layout

        def button(layout,title,action):
            b = QPushButton(title)
            b.clicked.connect(lambda:action())
            layout.addWidget(b)
            return b

        outer = bar
        self.pages = QTabWidget()
        outer.addWidget(self.pages)
        def page(title):
            widget = QWidget()
            self.pages.addTab(widget,title)
            layout = QVBoxLayout(widget)
            layout.setContentsMargins(3,6,3,3)
            return layout
        bar = page('Biblioteka')
        self.search = QLineEdit()
        self.search.setPlaceholderText('Szukaj we wszystkich modelach…')
        self.search.setClearButtonEnabled(True)
        bar.addWidget(self.search)
        self.scope = QComboBox()
        self.scope.addItems(['Kategorie','★  Ulubione','Ostatnio wybrane','Użyte na torze','Wszystkie modele'])
        bar.addWidget(self.scope)
        self.matches = label('','hint')
        self.favorites = set()
        self.recent = []
        self.stars,self.rows,self.tags = {},{},{}
        self.favorite_path = FAVORITES
        try:
            if self.favorite_path.exists():
                raw = json.loads(self.favorite_path.read_text(encoding='utf8'))
                if not isinstance(raw,list) or not all(isinstance(s,str) for s in raw):
                    raise ValueError('Nieprawidłowa lista modeli')
                self.favorites.update(raw)
        except (ValueError,OSError) as exc:
            self.log('favorites_read_error',error=str(exc))
            self.favorite_path = None
        self.category = QComboBox()
        self.category.addItems(['Namioty','Drzewa płaskie','Padok 3D','Budynki 3D','Zieleń i oświetlenie 3D'])
        self.category.addItems(P.landscape.track_props.GROUPS)
        self.category.addItem('Bramy reklamowe')
        self.category.addItem('Natura · skały i rośliny')
        bar.addWidget(self.category)
        self.shore = button(bar,'Obsadź brzegi wody',self.populate_shore)
        self.shore.setToolTip('Rozmieść mieszankę roślin i kamieni wokół wszystkich zbiorników. Ctrl+Z cofa serię.')
        self.library = {}
        self.results = QVBoxLayout()
        self.results.setSpacing(3)
        bar.addLayout(self.results)
        import asset_library as assets
        for slug in P.MODELS:
            m = assets.model(slug)
            container = self.rows[slug] = QWidget()
            line = QHBoxLayout(container)
            line.setContentsMargins(0,0,0,0)
            self.results.addWidget(container)
            b = button(line,m.label,lambda key=slug:self.start(key))
            line.setStretch(0,1)
            star = self.stars[slug] = button(line,'☆',lambda key=slug:self.favorite(key))
            star.setFixedWidth(32)
            star.setStyleSheet('font-size:17px;color:#ffad75;padding:2px')
            star.setEnabled(self.favorite_path is not None)
            self.mark_star(slug)
            b.setToolTip(assets.model_id(slug))
            b.setStyleSheet('text-align:left;padding:3px 6px')
            if slug in P.CARDS or slug in P.BUILDINGS:
                from texture_index import image
                try:
                    pix = m.pixels()
                    h,w = pix.shape[:2]
                    b.setIcon(QIcon(QPixmap.fromImage(image(w,h,pix))))
                except (OSError,ValueError,KeyError) as exc:
                    b.setEnabled(False)
                    b.setToolTip(str(exc))
                    self.log('building_error' if slug in P.BUILDINGS else 'card_error',model=slug,error=str(exc))
            elif slug in P.landscape.track_props.ASSETS:
                b.setIcon(QIcon(str(scene.ROOT/'BSR_Diagnostics'/'preview3d'/'5k'/'icons'/(slug+'.png'))))
            else:
                b.setIcon(QIcon(str(scene.ROOT/'BSR_ModTools'/'preview3d'/'icons'/(slug+'.png'))))
            b.setIconSize(QSize(64,40))
            if slug in P.landscape.track_props.ASSETS:
                try:
                    w,d,h = m.bounds
                    b.setToolTip(f'{m.track}  ·  {w:.1f} × {d:.1f} × {h:.1f} m')
                except (OSError,ValueError,KeyError,IndexError) as exc:
                    b.setEnabled(False)
                    b.setToolTip(str(exc))
                    self.log('track_prop_error',model=slug,error=str(exc))
            b.setCheckable(True)
            self.library[slug] = b
        self.group = QWidget()
        line = QHBoxLayout(self.group)
        line.setContentsMargins(0,0,0,0)
        line.addWidget(QLabel('Liczba w rzędzie'))
        self.number = QSpinBox()
        self.number.setRange(1,100)
        self.number.setSpecialValueText('Pojedynczo')
        self.number.valueChanged.connect(self.quantity_changed)
        line.addWidget(self.number,1)
        bar.addWidget(self.group)
        self.auto = QWidget()
        layout = QVBoxLayout(self.auto)
        layout.setContentsMargins(0,0,0,0)
        self.side = QComboBox()
        self.side.addItems(['Naprzemiennie','Lewa strona','Prawa strona'])
        layout.addWidget(self.side)
        self.spacing = QDoubleSpinBox()
        self.spacing.setRange(3,200)
        self.spacing.setValue(20)
        self.spacing.setPrefix('Odstęp   ')
        self.spacing.setSuffix(' m')
        layout.addWidget(self.spacing)
        self.scatter_button = button(layout,'Rozmieść wzdłuż toru',self.scatter)
        self.scatter_button.setToolTip('Wybierz model. Rozstawione obiekty można edytować. Ctrl+Z cofa całą serię.')
        bar.addWidget(self.auto)
        button(bar,'Katalog tekstur',self.browse)
        bar.addStretch()
        self.scope.currentIndexChanged.connect(self.change_scope)
        self.category.currentIndexChanged.connect(self.filter)
        self.search.textChanged.connect(lambda _:self.filter(self.category.currentIndex()))
        self.category.setCurrentIndex(4)
        bar = page('Na mapie')
        self.title = label('OBIEKTY')
        self.find = QLineEdit()
        self.find.setPlaceholderText('Znajdź na torze · nazwa lub numer')
        self.find.setClearButtonEnabled(True)
        bar.addWidget(self.find)
        self.find.textChanged.connect(self.scene_list)
        self.find.returnPressed.connect(lambda:self.visit(1))
        self.list = QComboBox()
        self.list.setMinimumContentsLength(12)
        self.list.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.list.activated.connect(lambda i:self.choose(self.list.itemData(i)))
        bar.addWidget(self.list)
        arrows = row()
        self.prev_hit = button(arrows,'← Poprzedni',lambda:self.visit(-1))
        self.next_hit = button(arrows,'Następny →',lambda:self.visit(1))
        self.coords = label('','metrics')
        self.face = QCheckBox('Zwróć do kamery')
        self.face.toggled.connect(self.orient)
        self.face.hide()
        bar.addWidget(self.face)
        self.dimensions = QWidget()
        dims = QVBoxLayout(self.dimensions)
        dims.setContentsMargins(0,0,0,0)
        self.fields = {}
        for field,title,lo,hi in [('width','Szerokość',5,60),('depth','Głębokość',4,40),
                                  ('floors','Kondygnacje',1,12),('height','Wysokość',2.4,72)]:
            line = QHBoxLayout()
            dims.addLayout(line)
            line.addWidget(QLabel(title))
            box = QSpinBox() if field=='floors' else QDoubleSpinBox()
            box.setRange(lo,hi)
            if field!='floors':
                box.setSuffix(' m')
                box.setSingleStep(.5)
            box.setKeyboardTracking(False)
            box.valueChanged.connect(lambda value,key=field:self.resize_building(key,value))
            self.fields[field] = box
            line.addWidget(box,1)
        self.dimensions.hide()
        bar.addWidget(self.dimensions)
        self.sign_panel = QWidget()
        sign = QVBoxLayout(self.sign_panel)
        sign.setContentsMargins(0,0,0,0)
        self.sponsors = QComboBox()
        for ad in P.landscape.arches.ADS:
            self.sponsors.addItem(ad.capitalize(),ad)
        self.sponsors.activated.connect(lambda i:self.edit_sign('sponsor',self.sponsors.itemData(i)))
        sign.addWidget(QLabel('Reklama na bramie'))
        sign.addWidget(self.sponsors)
        self.sign_fields = {}
        for field,title in [('span','Rozstaw nóg'),('rise','Prześwit')]:
            line = QHBoxLayout()
            sign.addLayout(line)
            line.addWidget(QLabel(title))
            box = QDoubleSpinBox()
            box.setSingleStep(.1)
            box.setSuffix(' m')
            box.setKeyboardTracking(False)
            box.valueChanged.connect(lambda value,k=field:self.edit_sign(k,value))
            line.addWidget(box,1)
            self.sign_fields[field] = box
        self.sign_panel.hide()
        bar.addWidget(self.sign_panel)
        self.controls = []
        for name,lo,hi,step,suffix in [('Obrót',-360,360,5,'°'),('Skala',.1,10,.1,' ×')]:
            line = row()
            line.addWidget(QLabel(name))
            box = QDoubleSpinBox()
            box.setRange(lo,hi)
            box.setSuffix(suffix)
            box.setSingleStep(step)
            box.setKeyboardTracking(False)
            box.valueChanged.connect(self.transform)
            line.addWidget(box,1)
            self.controls.append(box)
        self.angle,self.scale = self.controls
        line = row()
        self.controls.extend([button(line,'Zbliż',self.focus),button(line,'Kopiuj',self.copy),
                              button(line,'Usuń',self.delete)])
        bar.addStretch()
        bar = outer
        self.hint = label('','hint')
        line = row()
        self.back = button(line,'Cofnij',lambda:self.history(False))
        self.next = button(line,'Ponów',lambda:self.history(True))
        self.save_button = button(bar,'Zapisz obiekty',self.save)
        self.pages.currentChanged.connect(lambda tab:self.choose(self.doc.index) if tab==1 and self.doc and self.pending else None)
        label('Shift + LPM  obrót modelu\nAlt + LPM  obrót kamery\nPPM  przesuwanie  ·  kółko  zoom\nCtrl+C / V  kopiuj i wklej\nEsc  anuluj  ·  Ctrl+D  duplikuj\nCtrl+Z / Y  historia  ·  Ctrl+S  zapis','hint')
        bar.addStretch()
        self.setEnabled(False)

    def mark_star(self,key):
        b = self.stars[key]
        active = key in self.favorites
        b.setText('★' if active else '☆')
        action = 'Usuń z ulubionych' if active else 'Dodaj do ulubionych'
        b.setAccessibleName(action+' · '+P.MODELS[key].label)
        b.setToolTip(action if self.favorite_path else 'Nie udało się odczytać model_favorites.json')

    def favorite(self,key):
        if not self.favorite_path:
            return
        updated = self.favorites ^ {key}
        try:
            self.favorite_path.parent.mkdir(exist_ok=True,parents=True)
            scene.diag.atomic(self.favorite_path,json.dumps(sorted(updated),ensure_ascii=False))
        except OSError as exc:
            self.host.error(f'Nie zapisano ulubionych. {exc}')
            return
        self.favorites = updated
        self.mark_star(key)
        self.filter(self.category.currentIndex(),False)

    def change_scope(self,index):
        order = self.recent if index==2 else list(self.rows)
        for i,key in enumerate(order):
            self.results.insertWidget(i,self.rows[key])
        self.filter(self.category.currentIndex())

    def filter(self,index,cancel=True):
        query = normalized(self.search.text()).split()
        scope = self.scope.currentIndex()
        self.category.setVisible(scope==0)
        self.category.setEnabled(not query)
        counts = Counter(m.model for m in self.doc.items) if self.doc else Counter()
        found = 0
        for key,b in self.library.items():
            group = 4 if key in P.landscape.PROPS else 0 if key.startswith('tent_') else 1 if key in P.CARDS else 3 if key in P.BUILDINGS else 2
            asset = P.landscape.track_props.ASSETS.get(key)
            title = b.text()
            if asset:
                group = 5+asset.group
                title += ' '+asset.track.replace('_',' ')+' '+asset.track
            if key in P.landscape.ARCHES:
                group = 5+len(P.landscape.track_props.GROUPS)
                title += ' reklama balon dmuchana'
            if key in P.landscape.nature.MODELS:
                group = self.category.count()-1
                title += ' natura'
                if key=='reeds':
                    title += ' trzcina'
            self.tags[key] = normalized(title+' '+key+' '+self.category.itemText(group))
            visible = (bool(query) or group==index,key in self.favorites,key in self.recent,
                       key in counts,True)[scope] and all(q in self.tags[key] for q in query)
            self.rows[key].setVisible(visible)
            b.setVisible(visible)
            found += visible
        self.matches.setText(f'Modele  {found} / {len(self.library)}' if found else
                             ('Dodaj model gwiazdką w katalogu.' if scope==1 and not self.favorites else 'Brak pasujących modeli'))
        natural = index==self.category.count()-1 and not scope
        self.shore.setVisible(natural and not query)
        self.group.setVisible(bool(scope or query) or index in (0,1) or 4<=index<5+len(P.landscape.track_props.GROUPS) or natural)
        self.auto.setVisible(bool(scope or query) or index==4 or natural)
        if cancel and self.doc and self.pending:
            self.pending = self.row_start = None
            self.refresh()

    def scene_list(self):
        self.list.clear()
        if not self.doc:
            return
        terms = normalized(self.find.text()).split()
        self.list.addItem('Wybierz obiekt…',-1)
        for i,m in enumerate(self.doc.items):
            if all((word.lstrip('0')==str(i+1) if word.isdecimal() else word in self.tags[m.model]) for word in terms):
                self.list.addItem(f'{i+1:02}   {P.MODELS[m.model].label}',i)
        n = self.list.count()-1
        self.title.setText(f'NA MAPIE   /   {n} z {len(self.doc.items)}')
        self.list.setCurrentIndex(max(0,self.list.findData(self.doc.index)))
        if self.doc.index>=0 and self.list.currentIndex()==0:
            self.title.setText(self.title.text()+f'  ·  wybrano nr {self.doc.index+1}')
        self.prev_hit.setEnabled(n>0)
        self.next_hit.setEnabled(n>0)

    def visit(self,step):
        n = self.list.count()-1
        if n>0:
            current = self.list.currentIndex()
            j = (current-1+step)%n if current else (0 if step>0 else n-1)
            self.choose(self.list.itemData(j+1))
            self.focus()

    def populate_shore(self):
        if not self.doc or not self.canvas.world:
            return
        items = P.landscape.nature.shoreline(self.canvas.world,self.views)
        if not items:
            self.hint.setText('Brak wolnego brzegu. Sprawdź poziom wody i nachylenie terenu.')
            return
        self.host.boxes['custom'].setChecked(True)
        self.doc.edit(self.doc.items+items,len(self.doc.items)+len(items)-1)
        self.choose(self.doc.index)
        self.hint.setText(f'Brzegi wody · dodano {len(items)} obiektów. Ctrl+Z cofa serię.')
        self.log('objects_shore',added=len(items))

    def scatter(self):
        if not self.pending or self.pending.model not in P.landscape.PROPS or not self.canvas.world.cross_section:
            return
        slug = self.pending.model
        items = P.landscape.scatter(self.canvas.world,self.views,slug,self.spacing.value(),(0,1,-1)[self.side.currentIndex()])
        if not items:
            self.hint.setText('Brak wolnych miejsc na łagodnym gruncie.')
            return
        self.doc.edit(self.doc.items+items,len(self.doc.items)+len(items)-1)
        self.choose(self.doc.index)
        self.hint.setText(f'Dodano {len(items)} obiektów. Ctrl+Z cofa serię.')
        self.log('objects_scatter',model=slug,added=len(items),spacing=self.spacing.value())

    def start(self,key):
        self.recent = [key]+[k for k in self.recent if k!=key][:11]
        if self.scope.currentIndex()==2:
            self.results.insertWidget(0,self.rows[key])
        self.arm(P.Item(key,0,0,0,facing=key in P.CARDS),
                 self.number.value() if key in P.CARDS or key in P.landscape.PROPS or key in P.landscape.track_props.ASSETS else 1)

    def resize_building(self,key,value):
        if not self.doc or (not self.pending and self.doc.index<0):
            return
        item = self.pending or self.doc.items[self.doc.index]
        if item.model not in P.BUILDINGS:
            return
        changes = {key:value}
        if key=='floors':
            height = (item.height+(value-item.floors)*3.1 if item.model=='club'
                      else item.height*value/item.floors)
            changes['height'] = round(min(72.,max(2.4*value,height)),2)
        changed = replace(item,**changes)
        if self.pending:
            self.pending = changed
            self.refresh()
        else:
            self.change(changed)

    def edit_sign(self,key,value):
        if self.doc and self.doc.index>=0 and not self.pending:
            item = self.doc.items[self.doc.index]
            if item.model in P.landscape.ARCHES:
                self.change(replace(item,**{key:value if key=='sponsor' else value/item.scale}))

    def quantity_changed(self,value):
        if self.pending and self.pending.model not in P.landscape.ARCHES and (self.pending.model in P.CARDS or self.pending.model in P.landscape.STATIC):
            self.quantity = value
            self.row_start = None
            self.refresh()

    def orient(self,on):
        if self.pending:
            self.pending = replace(self.pending,facing=on)
        elif self.doc and self.doc.index>=0:
            self.change(replace(self.doc.items[self.doc.index],facing=on))
        self.canvas.setFocus()

    def browse(self):
        import texture_index
        from texture_browser import Browser
        try:
            if not texture_index.INDEX.exists():
                texture_index.build()
            dialog = Browser(self)
            self.log('textures_open',count=len(dialog.data))
            dialog.exec()
            self.log('textures_close',favorites=len(dialog.favorites))
            dialog.deleteLater()
        except (OSError,ValueError,TypeError,KeyError) as exc:
            self.log('textures_error',error=str(exc))
            self.host.error(f'Nie można otworzyć katalogu tekstur.\n{exc}')

    def bind(self,source,name,world):
        self.pending = self.drag = None
        self.surface = P.Surface(world)
        path = P.project_path(source,name)
        if not self.doc or self.doc.path!=path:
            self.doc = None
            try:
                self.doc = P.Document(path)
                self.log('objects_load',path=path,count=len(self.doc.items))
            except (OSError,ValueError,TypeError,AttributeError,OverflowError,KeyError) as exc:
                self.log('objects_error',path=path,error=str(exc))
                self.host.error(f'Nie można otworzyć warstwy obiektów.\n{path}\n{exc}')
        self.setEnabled(bool(self.doc))
        self.refresh()

    def activate(self,on):
        self.editing = on
        self.pending = self.drag = None
        if on:
            self.host.boxes['custom'].setChecked(True)
        elif self.doc:
            self.host.sync_style()
        self.refresh()
        self.canvas.setFocus()

    def refresh(self):
        d = self.doc
        if not d:
            self.host.tabs.setTabText(1,'Obiekty')
            self.dimensions.hide()
            self.sign_panel.hide()
            self.render = (),-1
            self.views = ()
            self.title.setText('NA MAPIE')
            self.save_button.setText('Zapisz obiekty')
            self.list.clear()
            self.coords.clear()
            self.hint.setText('Warstwa niedostępna')
            return
        self.views = tuple(self.surface.ground(m) for m in d.items)
        self.render = self.views,d.index if self.editing else -1
        if self.scope.currentIndex()==3:
            self.filter(self.category.currentIndex(),False)
        self.scene_list()
        selected = self.views[d.index] if d.index>=0 else None
        current = self.pending or selected
        self.scatter_button.setEnabled(bool(self.pending and self.pending.model in P.landscape.PROPS and
                                             self.canvas.world and self.canvas.world.cross_section))
        building = bool(current and current.model in P.BUILDINGS)
        arch = bool(current and current.model in P.landscape.ARCHES and not self.pending)
        self.sign_panel.setVisible(arch)
        if arch:
            ad = current.sponsor or P.landscape.arches.STYLES[current.model][1]
            self.sponsors.setCurrentIndex(self.sponsors.findData(ad))
            for key,box in self.sign_fields.items():
                box.blockSignals(True)
                lo,hi = (1,120) if key=='span' else (.5,30)
                box.setRange(math.ceil(lo*current.scale*100)/100,math.floor(hi*current.scale*100)/100)
                box.setValue(getattr(current,key)*current.scale)
                box.blockSignals(False)
        self.dimensions.setVisible(building)
        if building:
            for name,box in self.fields.items():
                box.blockSignals(True)
                if name=='height':
                    box.setMinimum(round(current.floors*2.4,2))
                box.setValue(getattr(current,name))
                box.blockSignals(False)
        self.face.setVisible(bool(current and current.model in P.CARDS))
        self.face.blockSignals(True)
        self.face.setChecked(bool(current and current.facing))
        self.face.blockSignals(False)
        for key,b in self.library.items():
            b.setChecked(bool(self.pending and self.pending.model==key))
        self.hint.setText('Kliknij powierzchnię, aby wstawić. Esc anuluje.' if self.pending else
                          'LPM  przesuń   ·   Shift + LPM  obróć')
        if self.pending and self.quantity>1:
            self.hint.setText('Kliknij początek rzędu.' if self.row_start is None else
                              f'Kliknij koniec rzędu · {self.quantity} szt.   Esc anuluje')
        elif selected and not self.pending and self.surface.ground(selected,strict=True) is None:
            self.hint.setText('Poza siatką terenu. Zachowano zapisaną wysokość.')
        self.coords.setText(f'X {selected.x:.2f}   Y {selected.y:.2f}   Z {selected.z:.2f} m' if selected else '')
        self.coords.setVisible(selected is not None)
        for ctrl in self.controls:
            ctrl.setEnabled(selected is not None and not self.pending)
        if selected and selected.facing:
            self.angle.setEnabled(False)
        for box,value in [(self.angle,selected.angle if selected else 0),(self.scale,selected.scale if selected else 1)]:
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)
        self.back.setEnabled(bool(d.undo))
        self.next.setEnabled(bool(d.redo))
        dirty = d.items!=d.saved
        self.host.tabs.setTabText(1,'Obiekty •' if dirty else 'Obiekty')
        self.save_button.setText('Zapisz obiekty  •' if dirty else 'Zapisano' if d.original else 'Zapisz obiekty')
        self.save_button.setToolTip(str(d.path))
        self.save_button.setEnabled(dirty)
        self.host.setWindowModified(dirty)
        self.canvas.update()

    def choose(self,index):
        self.pending = self.drag = None
        self.doc.index = index
        if index>=0:
            self.host.boxes['custom'].setChecked(True)
        self.refresh()
        self.canvas.setFocus()

    def arm(self,item,quantity=1):
        self.pages.setCurrentIndex(0)
        self.host.boxes['custom'].setChecked(True)
        self.quantity,self.row_start = quantity,None
        self.pending,self.drag = item,None
        self.refresh()
        self.canvas.setFocus()

    def locate(self,pos):
        c = self.canvas
        line = P.ray(c.camera,pos.x(),pos.y(),c.width(),c.height())
        return line,self.surface.pick(line)

    def row_items(self,point):
        if point is None:
            self.hint.setText('Poza terenem. Kliknij drogę lub grunt.')
            return ()
        if self.quantity==1:
            if self.pending.model in P.landscape.ARCHES:
                return (P.landscape.arches.snap(self.pending,self.canvas.world,point),)
            return (self.pending.at(point),)
        if np.linalg.norm(point[:2]-self.row_start[:2])<.1:
            self.hint.setText('Wskaż koniec dalej od początku rzędu.')
            return ()
        items = tuple(self.surface.ground(self.pending.at(p),strict=True)
                      for p in np.linspace(self.row_start,point,self.quantity))
        if None in items:
            self.hint.setText('Rząd wychodzi poza siatkę. Wskaż inny koniec.')
            return ()
        return items

    def preview_row(self,pos):
        if not self.pending or not self.isEnabled():
            return
        single = self.pending.model in P.BUILDINGS or self.pending.model in P.landscape.STATIC
        if self.row_start is None and (not single or self.quantity>1):
            return
        _,(point,_) = self.locate(pos)
        items = self.row_items(point)
        self.render = self.views+items,len(self.views)+len(items)-1 if items else -1
        if items and self.quantity==1:
            self.hint.setText('Wskaż jezdnię V2, aby dopasować bramę.' if self.pending.model in P.landscape.ARCHES
                              else 'Kliknij, aby wstawić obiekt. Esc anuluje.')
        elif items:
            spacing = np.linalg.norm(point[:2]-self.row_start[:2])/(self.quantity-1)
            self.hint.setText(f'{self.quantity} szt. co {spacing:.2f} m · kliknij, aby wstawić')

    def press(self,pos,rotate=False):
        if not self.doc or not self.editing or not self.isEnabled():
            return False
        if 'custom' not in self.canvas.layers:
            self.host.boxes['custom'].setChecked(True)
        line,(point,limit) = self.locate(pos)
        d = self.doc
        if self.pending:
            if self.quantity>1 and self.row_start is None and point is not None:
                self.row_start = point
                self.refresh()
                return True
            additions = self.row_items(point)
            if additions:
                d.edit(d.items+additions,len(d.items)+len(additions)-1)
                self.choose(d.index)
                self.log('objects_add',model=d.items[-1].model,count=len(d.items),added=len(additions))
            return True
        hit = P.select(self.views,line,limit,self.canvas.camera)
        if hit>=0:
            self.pages.setCurrentIndex(1)
        if hit>=0 and self.list.findData(hit)<0:
            self.find.clear()
        self.choose(d.index if rotate and hit<0 else hit)
        if rotate and d.index>=0 and self.views[d.index].facing:
            self.hint.setText('Aby obracać ręcznie, wyłącz „Zwróć do kamery”.')
            return True
        if d.index>=0 and (rotate or point is not None):
            self.drag = (pos,point,rotate)
        return True

    def move(self,pos):
        if not self.drag:
            return
        start,anchor,rotate = self.drag
        self.render = self.views,self.doc.index
        if rotate:
            i = self.doc.index
            angle = self.views[i].angle+(pos.x()-start.x())*.5
            if abs(angle)>360:
                angle = (angle+180)%360-180
            self.angle.blockSignals(True)
            self.angle.setValue(angle)
            self.angle.blockSignals(False)
            if pos.x()!=start.x():
                item = replace(self.views[i],angle=self.angle.value())
                self.render = self.views[:i]+(item,)+self.views[i+1:],i
            return
        if (pos-start).manhattanLength()<4:
            return
        _,(point,_) = self.locate(pos)
        if point is None:
            self.hint.setText('Poza terenem. Obiekt wróci na miejsce.')
            return
        i = self.doc.index
        old = self.views[i]
        xy = point[:2]-anchor[:2]+(old.x,old.y)
        moved = self.surface.ground(old.at((*xy,point[2])),strict=True)
        if moved is not None:
            self.render = self.views[:i]+(moved,)+self.views[i+1:],i
            self.coords.setText(f'X {moved.x:.2f}   Y {moved.y:.2f}   Z {moved.z:.2f} m')

    def release(self,pos):
        if self.drag:
            self.move(pos)
            items,i = self.render
            if items is not self.views:
                self.change(items[i])
            self.drag = None
            self.refresh()

    def change(self,item):
        d = self.doc
        i = d.index
        d.edit(d.items[:i]+(item,)+d.items[i+1:],i)
        self.refresh()

    def transform(self):
        if self.doc and self.doc.index>=0:
            self.change(replace(self.doc.items[self.doc.index],angle=self.angle.value(),scale=self.scale.value()))

    def focus(self):
        m = self.views[self.doc.index]
        size = (m.width,m.depth,m.height) if m.model in P.BUILDINGS else P.MODELS[m.model].bounds
        if m.model in P.landscape.ARCHES:
            size = (m.span*1.126,1.02,m.rise*1.43)
        self.host.focus(np.array([m.x,m.y,m.z+size[2]*m.scale*.45]))
        self.canvas.camera.distance = max(size)*m.scale*1.6

    def copy(self):
        if self.doc.index>=0:
            self.arm(self.doc.items[self.doc.index])

    def remember(self):
        if self.doc.index>=0:
            self.clipboard = self.doc.items[self.doc.index]
            self.hint.setText('Skopiowano · '+P.MODELS[self.clipboard.model].label+'   Ctrl+V, aby wkleić')

    def paste(self):
        if self.clipboard:
            self.arm(self.clipboard)
        else:
            self.hint.setText('Zaznacz obiekt i skopiuj go przez Ctrl+C.')

    def delete(self):
        d = self.doc
        if d.index>=0:
            i = d.index
            d.edit(d.items[:i]+d.items[i+1:],-1)
            self.choose(-1)

    def history(self,forward):
        self.doc.history(forward)
        self.choose(self.doc.index)

    def save(self):
        d = self.doc
        if not d or d.saved==d.items:
            return True
        try:
            d.save()
        except (ValueError,OSError) as exc:
            self.log('objects_error',path=d.path,error=str(exc))
            self.host.error(f'Nie udało się zapisać obiektów.\n{d.path}\n{exc}')
            return False
        self.log('objects_save',path=d.path,count=len(d.items))
        self.refresh()
        self.host.status.setText(f'Zapisano {len(d.items)} obiektów   ·   {d.path.name}')
        return True

    def leave(self):
        d = self.doc
        if not d or d.items==d.saved:
            return True
        b = QMessageBox.StandardButton
        answer = QMessageBox.question(self,'Obiekty 3D','Zapisać zmiany w rozmieszczeniu obiektów?',
                                      b.Save|b.Discard|b.Cancel,b.Save)
        if answer==b.Discard:
            self.doc = None
            self.host.setWindowModified(False)
            self.refresh()
            return True
        return answer==b.Save and self.save()
