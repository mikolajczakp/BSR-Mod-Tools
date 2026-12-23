"""Local texture browser. No writes to Data or to the current track."""
import json
from pathlib import Path
from PySide6.QtCore import Qt, QSize
from PySide6.QtGui import QPixmap,QIcon
from PySide6.QtWidgets import (QDialog,QVBoxLayout,QHBoxLayout,QLabel,QLineEdit,QComboBox,
    QListWidget,QListWidgetItem,QListView,QPushButton,QCheckBox,QMessageBox,QPlainTextEdit)
import texture_index as index

FAVORITES = index.scene.ROOT/'BSR_AI_WORKSPACE'/'WORLD_PROJECTS'/'texture_favorites.json'


class Browser(QDialog):
    def __init__(self,parent=None,storage=FAVORITES):
        super().__init__(parent)
        self.storage = storage
        self.setWindowTitle('BSR World  /  Katalog tekstur 5G')
        self.resize(1150,720)
        self.data = json.loads(index.INDEX.read_text('utf8'))['entries']
        priority = ['Postacie','Roślinność','Tła i panoramy','Budynki','Trasa i nawierzchnie','Podłoże']
        rank = {key:i for i,key in enumerate(priority)}
        self.data.sort(key=lambda row:rank.get(row['files'][0]['group'],len(rank)))
        self.favorites = set(json.loads(storage.read_text('utf8'))) if storage.exists() else set()
        self.icons = {}
        self.current = None
        bar = QVBoxLayout(self)
        heading = QLabel('BSR   /   TEKSTURY     ·     MAPS HIGH')
        heading.setObjectName('brand')
        bar.addWidget(heading)
        filters = QHBoxLayout()
        bar.addLayout(filters)
        self.search = QLineEdit()
        self.search.setPlaceholderText('Szukaj po nazwie lub ścieżce…')
        filters.addWidget(self.search,1)
        files = [f for row in self.data for f in row['files']]

        def combo(title,values):
            box = QComboBox()
            box.addItems([title]+sorted(set(values)))
            filters.addWidget(box)
            box.currentIndexChanged.connect(self.filter)
            return box

        self.category = combo('Wszystkie kategorie',[f['group'] for f in files])
        self.folder = combo('Wszystkie źródła',[self.source(f) for f in files])
        self.alpha = combo('Kanał alfa',[row['alpha'] for row in self.data])
        self.search.textChanged.connect(self.filter)
        line = QHBoxLayout()
        bar.addLayout(line)
        self.starred = QCheckBox('Tylko ulubione')
        self.linked = QCheckBox('Nazwa w FSO toru')
        for widget in (self.starred,self.linked):
            line.addWidget(widget)
            widget.toggled.connect(self.filter)
        line.addStretch()
        self.count = QLabel()
        line.addWidget(self.count)
        body = QHBoxLayout()
        bar.addLayout(body,1)
        self.grid = QListWidget()
        self.grid.setViewMode(QListView.ViewMode.IconMode)
        self.grid.setResizeMode(QListView.ResizeMode.Adjust)
        self.grid.setMovement(QListView.Movement.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setIconSize(QSize(150,100))
        self.grid.setGridSize(QSize(170,134))
        self.grid.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.grid.currentRowChanged.connect(self.show_entry)
        body.addWidget(self.grid,1)
        side = QVBoxLayout()
        body.addLayout(side)
        self.picture = QLabel()
        self.picture.setFixedSize(330,310)
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        side.addWidget(self.picture)
        self.flip = QCheckBox('Odwróć pionowo')
        self.flip.toggled.connect(self.display)
        side.addWidget(self.flip)
        self.details = QLabel()
        self.details.setWordWrap(True)
        self.details.setFixedWidth(330)
        side.addWidget(self.details)
        self.paths = QPlainTextEdit()
        self.paths.setReadOnly(True)
        self.paths.setFixedWidth(330)
        side.addWidget(self.paths,1)
        self.star = QPushButton()
        self.star.setAutoDefault(False)
        self.star.setCheckable(True)
        self.star.clicked.connect(self.toggle)
        side.addWidget(self.star)
        close = QPushButton('Wróć do edytora')
        close.setAutoDefault(False)
        close.clicked.connect(self.accept)
        side.addWidget(close)
        self.setStyleSheet("""
            QLineEdit,QListWidget,QPlainTextEdit {background:#0d151e;border:1px solid #314357;
              border-radius:6px;padding:7px}
            QListWidget::item {border-radius:5px;padding:4px}
            QListWidget::item:selected {background:#26685e;color:white}
            QListWidget::item:hover {background:#294058}
        """)
        self.filter()

    @staticmethod
    def source(f):
        return Path(f['path']).parent.name or 'Główne'

    def filter(self):
        query = self.search.text().strip().casefold()
        self.results = []
        self.grid.blockSignals(True)
        self.grid.clear()
        for row in self.data:
            uid = row['id']
            if self.starred.isChecked() and uid not in self.favorites:
                continue
            if self.alpha.currentIndex() and row['alpha']!=self.alpha.currentText():
                continue
            matches = [f for f in row['files'] if query in f['path'].casefold()
                       and (not self.folder.currentIndex() or self.source(f)==self.folder.currentText())
                       and (not self.category.currentIndex() or f['group']==self.category.currentText())
                       and (not self.linked.isChecked() or f['fso'])]
            if not matches:
                continue
            self.results.append((row,matches[0]))
            if uid not in self.icons:
                self.icons[uid] = QIcon(str(index.CACHE/(uid+'.png')))
            name = Path(matches[0]['path']).stem
            if matches[0]['group']=='Postacie':
                name = name.removeprefix('256').capitalize()
            item = QListWidgetItem(self.icons[uid],name)
            item.setSizeHint(QSize(166,132))
            item.setToolTip(matches[0]['path'])
            self.grid.addItem(item)
        self.grid.blockSignals(False)
        self.count.setText(f'{len(self.results)} / {len(self.data)} obrazów')
        if self.results:
            self.grid.setCurrentRow(0)
        else:
            self.show_entry(-1)

    def show_entry(self,i):
        self.star.setEnabled(i>=0)
        self.picture.clear()
        self.paths.clear()
        self.current = None
        if i<0:
            self.details.setText('Brak wyników. Zmień filtry.')
            self.star.setChecked(False)
            self.star.setText('Dodaj do ulubionych')
            return
        row,f = self.results[i]
        self.current = row['id']
        self.update_star()
        self.details.setText(f"{f['group']}   ·   {row['w']} × {row['h']} px\n"
                             f"Alfa · {row['alpha']}    /    FSP {f['fmt']}    /    Pliki · {len(row['files'])}")
        self.paths.setPlainText('\n\n'.join(a['path']+('   [FSO]' if a['fso'] else '')
                              for a in [f]+[x for x in row['files'] if x!=f]))
        self.preview = QPixmap(str(index.CACHE/(self.current+'.png')))
        try:
            w,h,_,rgba = index.decode((index.SOURCE/f['path']).read_bytes())
            self.preview = QPixmap.fromImage(index.image(w,h,rgba))
        except (OSError,ValueError,KeyError):
            self.details.setText('Źródło niedostępne · miniatura z katalogu')
        self.display()

    def display(self):
        if self.current:
            img = self.preview.toImage()
            if self.flip.isChecked():
                img = img.flipped(Qt.Orientation.Vertical)
            self.picture.setPixmap(QPixmap.fromImage(img).scaled(self.picture.size(),
                Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))

    def update_star(self):
        marked = self.current in self.favorites
        self.star.setChecked(marked)
        self.star.setText('★  W ulubionych' if marked else '☆  Dodaj do ulubionych')

    def toggle(self):
        new = self.favorites ^ {self.current}
        try:
            self.storage.parent.mkdir(exist_ok=True,parents=True)
            index.scene.diag.atomic(self.storage,json.dumps(sorted(new),indent=1))
            self.favorites = new
        except OSError as exc:
            QMessageBox.warning(self,'Błąd zapisu',str(exc))
        self.update_star()
        if self.starred.isChecked():
            self.filter()
