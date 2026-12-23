"""Per-project environment controls: Season -> Landscape -> Daytime -> Weather -> Sky."""
from dataclasses import replace
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QWidget,QVBoxLayout,QHBoxLayout,QLabel,QPushButton,QSlider,
                               QCheckBox,QComboBox,QMessageBox)
from environment import (SEASONS,LANDSCAPES,DAYTIMES,SKIES,RANGES,Settings,
                         GRIP,GRIP_PRESETS,WHEELS,weathers_for,apply_structured)
from placements import project_path


class EnvironmentPanel(QWidget):
    def __init__(self,host,log):
        super().__init__()
        self.host,self.log = host,log
        self.doc = None
        self.updating = False
        self._weather_season = None
        bar = QVBoxLayout(self)
        bar.setSpacing(7)

        def label(value,role='title'):
            w = QLabel(value)
            w.setObjectName(role)
            w.setWordWrap(True)
            bar.addWidget(w)
            return w

        self.boxes = {}
        def toggle(field,name):
            b = QCheckBox(name)
            b.toggled.connect(lambda value:self.set_value(field,value))
            self.boxes[field] = b
            bar.addWidget(b)

        def add_slider(key,title,unit):
            row = QHBoxLayout()
            row.addWidget(QLabel(title),1)
            value = QLabel()
            row.addWidget(value)
            bar.addLayout(row)
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(*RANGES[key])
            slider.valueChanged.connect(lambda v,k=key:self.set_value(k,v))
            self.sliders[key] = slider,value,unit
            bar.addWidget(slider)

        self.sliders = {}
        toggle('enabled','Pokaż otoczenie')
        views = QHBoxLayout()
        for title,road in [('Panorama',False),('Z toru',True)]:
            button = QPushButton(title)
            button.clicked.connect(lambda _,r=road:self.view(r))
            views.addWidget(button)
        bar.addLayout(views)

        label('PORA ROKU')
        self.season = QComboBox()
        self.season.addItems(list(SEASONS))
        self.season.setToolTip('Wiosna, Lato i Jesień dzielą wspólny system pogody i cząsteczek. Zima ma własną pogodę i cząsteczki.')
        self.season.activated.connect(self.change_season)
        bar.addWidget(self.season)

        label('MOTYW MIEJSCA (TŁO)')
        self.landscape = QComboBox()
        self.landscape.addItems(list(LANDSCAPES))
        self.landscape.setToolTip('Zmienia otaczające drzewa graniczne oraz pasmo górskie w tle.')
        self.landscape.activated.connect(self.change_landscape)
        bar.addWidget(self.landscape)
        toggle('forest','Las i zadrzewienia')
        toggle('mountains','Pasmo górskie')
        add_slider('distance','Odległość tła od mapy',' m')
        add_slider('height','Wysokość panoram','')
        add_slider('rotation','Obrót tła i nieba','°')

        label('PORA DNIA')
        self.daytime = QComboBox()
        self.daytime.addItems(list(DAYTIMES))
        self.daytime.setToolTip('Ustawia położenie słońca, barwę światła i domyślne sklepienie nieba.')
        self.daytime.activated.connect(self.change_daytime)
        bar.addWidget(self.daytime)

        label('POGODA')
        self.weather = QComboBox()
        self.weather.setToolTip('Oryginalne pogody z gry BSR oraz dodatkowe warianty dopasowane do pory roku.')
        self.weather.activated.connect(self.change_weather)
        bar.addWidget(self.weather)
        add_slider('fog','Mgła','%')
        add_slider('clouds','Warstwa chmur','%')

        label('NIEBO')
        self.sky = QComboBox()
        for key,name in SKIES.items():
            self.sky.addItem(name,key)
        self.sky.setToolTip('Wybór tekstury sklepienia nieba (dopasowuje kolorystykę motywu i eksportuje się do gry).')
        self.sky.activated.connect(lambda i:self.set_value('sky',self.sky.itemData(i)))
        bar.addWidget(self.sky)

        label('CIENIE')
        add_slider('ground_shadow','Cienie na podłożu','%')
        add_slider('car_shadow','Cieniowanie auta w grze','%')

        label('FIZYKA NAWIERZCHNI · 5Q')
        toggle('physics','Włącz przyczepność gracza')
        label('Po eksporcie. Procent ustawień opon gracza.', 'hint')
        self.conditions = QComboBox()
        self.conditions.addItems(['Własne',*GRIP_PRESETS])
        self.conditions.activated.connect(self.change_grip)
        bar.addWidget(self.conditions)
        for key,title in zip(GRIP,('Asfalt','Szuter','Trawa na torze','Piasek','Poza jezdnią')):
            add_slider(key,title,'%')

        label('EFEKTY KÓŁ')
        self.wheels = QComboBox()
        for code,title_fx in WHEELS.items():
            self.wheels.addItem(title_fx,code)
        self.wheels.activated.connect(lambda i:self.set_value('wheels',self.wheels.itemData(i)))
        bar.addWidget(self.wheels)
        label('Tryb automatyczny uwzględnia porę roku i pogodę. W deszczu gracz i rywale mają taką samą intensywność rozprysku.','hint')

        self.save_button = QPushButton('Zapisz otoczenie')
        self.save_button.clicked.connect(self.save)
        bar.addWidget(self.save_button)
        reset = QPushButton('Przywróć domyślne dla pory roku i miejsca')
        reset.clicked.connect(self.reset_defaults)
        bar.addWidget(reset)
        self.note = label('','hint')
        label('Cienie podłoża widać w widoku Pełny świat. Cieniowanie auta i wybrane niebo działają po eksporcie do gry.','hint')
        bar.addStretch()
        self._populate_weathers('Lato')
        self.setEnabled(False)

    def _populate_weathers(self,season):
        if self._weather_season==season:
            return
        self._weather_season = season
        self.weather.clear()
        self.weather.addItems(['Własne ustawienia',*weathers_for(season)])

    def view(self,road):
        canvas = self.host.canvas
        world = canvas.world
        if world is None:
            return
        self.host.boxes['textured'].setChecked(True)
        if road:
            self.host.approach(min(30.,world.length*.2))
        else:
            cam = canvas.camera
            cam.fly = cam.top = False
            cam.target = world.center.copy()
            cam.target[2] += 3.
            cam.pitch,cam.yaw,cam.distance = -.23,.25,world.radius_world*.56
            self.host.sync()
            canvas.setFocus()

    def bind(self,source,name):
        layer = project_path(source,name)
        path = layer.with_name(layer.name.removesuffix('.objects.json')+'.environment.json')
        if self.doc and self.doc.path==path:
            return
        self.doc = None
        self.host.canvas.environment = None
        try:
            self.doc = Settings(path)
            self.apply(self.doc.value)
            self.log('environment_load',path=path,season=self.doc.value.season,
                     landscape=self.doc.value.landscape,sky=self.doc.value.sky)
        except (ValueError,TypeError,KeyError,OSError) as exc:
            self.note.setText('Błąd ustawień · '+str(exc))
            self.log('environment_error',path=path,error=str(exc))
        self.setEnabled(self.doc is not None)

    def change_grip(self,i):
        if i and self.doc:
            values = GRIP_PRESETS[self.conditions.itemText(i)]
            self.apply(replace(self.doc.value,physics=True,**dict(zip(GRIP,values))))

    def change_season(self,i):
        if self.doc:
            s = self.season.itemText(i)
            self._populate_weathers(s)
            self.apply(apply_structured(self.doc.value,season=s))

    def change_landscape(self,i):
        if self.doc:
            self.apply(apply_structured(self.doc.value,landscape=self.landscape.itemText(i)))

    def change_daytime(self,i):
        if self.doc:
            self.apply(apply_structured(self.doc.value,daytime=self.daytime.itemText(i)))

    def change_weather(self,i):
        if i and self.doc:
            self.apply(apply_structured(self.doc.value,weather_name=self.weather.itemText(i)))

    def reset_defaults(self):
        if self.doc:
            cur = self.doc.value
            self.apply(apply_structured(cur,season=cur.season,landscape=cur.landscape,daytime=cur.daytime))

    def set_value(self,key,value):
        if not self.updating and self.doc:
            self.apply(replace(self.doc.value,**{key:value}))

    def apply(self,value):
        self.updating = True
        self.doc.value = self.host.canvas.environment = value
        self._populate_weathers(value.season)
        self.season.setCurrentText(value.season)
        self.landscape.setCurrentText(value.landscape)
        self.daytime.setCurrentText(value.daytime)
        w_table = weathers_for(value.season)
        matched_w = 0
        for idx,(w_name,w_cfg) in enumerate(w_table.items(),1):
            exp_sky = w_cfg['eve_sky'] if value.daytime=='Wieczór' else w_cfg['day_sky']
            if value.weather_name==w_name and value.fog==w_cfg['fog'] and value.clouds==w_cfg['clouds'] and value.sky==exp_sky:
                matched_w = idx
                break
        self.weather.setCurrentIndex(matched_w)
        self.sky.setCurrentIndex(self.sky.findData(value.sky))
        self.wheels.setCurrentIndex(self.wheels.findData(value.wheels))
        values = tuple(getattr(value,k) for k in GRIP)
        self.conditions.setCurrentIndex(next((i for i,v in enumerate(GRIP_PRESETS.values(),1) if values==v),0))
        for key,w in self.boxes.items():
            w.setChecked(getattr(value,key))
        for key,(slider,lbl,unit) in self.sliders.items():
            if key in GRIP:
                slider.setEnabled(value.physics)
            v = getattr(value,key)
            slider.setValue(v)
            lbl.setText(str(v)+unit)
        dirty = self.doc.saved!=value
        self.save_button.setEnabled(dirty or self.doc.original is None)
        self.save_button.setToolTip(str(self.doc.path))
        self.note.setText('Niezapisane zmiany' if dirty else
                          'Zapisano dla tej trasy' if self.doc.original else 'Domyślne otoczenie')
        self.host.tabs.setTabText(2,'Otoczenie •' if dirty else 'Otoczenie')
        self.updating = False
        self.host.canvas.update()

    def save(self):
        if not self.doc or not self.save_button.isEnabled():
            return True
        try:
            self.doc.save()
        except (ValueError,OSError) as exc:
            self.log('environment_error',path=self.doc.path,error=str(exc))
            self.host.error(f'Nie udało się zapisać otoczenia.\n{self.doc.path}\n{exc}')
            return False
        self.apply(self.doc.value)
        self.log('environment_save',path=self.doc.path,season=self.doc.value.season,
                 landscape=self.doc.value.landscape,daytime=self.doc.value.daytime,sky=self.doc.value.sky)
        return True

    def leave(self):
        if not self.doc or self.doc.saved==self.doc.value:
            return True
        b = QMessageBox.StandardButton
        answer = QMessageBox.question(self,'Otoczenie','Zapisać zmiany otoczenia tej trasy?',
                                      b.Save|b.Discard|b.Cancel,b.Save)
        return answer==b.Discard or (answer==b.Save and self.save())
