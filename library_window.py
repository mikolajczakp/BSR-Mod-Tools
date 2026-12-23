"""External map browser. The compiler runs out of process, never on the UI thread."""
import sys
import track_library as lib
from PySide6.QtCore import QProcess, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QApplication,QWidget,QLabel,QLineEdit,QListWidget,
                               QVBoxLayout,QHBoxLayout,QPushButton,QProgressBar)


class Library(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('Big Scale Racing  ·  Biblioteka tras')
        if lib.TRACK_TYPES:
            self.setWindowTitle('Big Scale Racing  ·  TRACK TYPE  ·  5S.4E.1')
        self.resize(930,560)
        self.setMinimumSize(820,525)
        self.setStyleSheet("""
            QWidget {background:#0d151f;color:#e7edf5;font:10pt 'Segoe UI'}
            QLabel#heading {font:600 19pt 'Segoe UI'}
            QLabel#accent {font:600 10pt 'Segoe UI';color:#7ee1c2}
            QLabel#muted {color:#a7bacd}
            QLineEdit,QListWidget,QPushButton {background:#172634;border:1px solid #344556;
                border-radius:6px;padding:8px}
            QListWidget::item {padding:9px}
            QListWidget::item:selected {background:#235748;color:white;border-radius:4px}
            QPushButton:hover {border-color:#79dcbc}
            QPushButton#play {background:#79dcbc;color:#0b211d;font:600 11pt 'Segoe UI'}
            QPushButton:disabled,QPushButton#play:disabled {background:#213242;color:#899baa}
            QProgressBar {background:#162634;border:none;max-height:4px}
            QProgressBar::chunk {background:#79dcbc}
        """)
        root=QVBoxLayout(self)
        root.setContentsMargins(25,22,25,20)
        root.setSpacing(12)
        top=QHBoxLayout()
        root.addLayout(top)
        top.addWidget(self.label('Biblioteka tras','heading'),1)
        self.refresh=QPushButton('Odśwież listę')
        top.addWidget(self.refresh)
        main=QHBoxLayout()
        main.setSpacing(22)
        root.addLayout(main,1)
        left,right=QVBoxLayout(),QVBoxLayout()
        main.addLayout(left,2)
        main.addLayout(right,3)
        self.search=QLineEdit()
        self.search.setPlaceholderText('Szukaj trasy lub autora')
        self.search.setClearButtonEnabled(True)
        self.list=QListWidget()
        self.count=self.label('','muted')
        for widget in (self.search,self.list,self.count):
            left.addWidget(widget)
        self.image=QLabel()
        self.image.setFixedSize(460,259)
        self.image.setAlignment(Qt.AlignCenter)
        self.title=self.label('','accent')
        self.details=self.label('','muted')
        self.details.setWordWrap(True)
        self.play=QPushButton('Przygotuj i uruchom grę')
        for widget in (self.image,self.title,self.details,self.play):
            right.addWidget(widget)
        self.progress=QProgressBar()
        self.progress.setRange(0,0)
        self.progress.setVisible(False)
        self.status=self.label('','muted')
        self.status.setWordWrap(True)
        root.addWidget(self.progress)
        root.addWidget(self.status)
        self.job=QProcess(self)
        self.job.finished.connect(self.done)
        self.job.errorOccurred.connect(self.error)
        self.refresh.clicked.connect(self.reload)
        self.search.textChanged.connect(self.filter)
        self.list.currentRowChanged.connect(self.select)
        self.play.clicked.connect(self.run)
        self.reload()

    def label(self,text,style):
        obj=QLabel(text)
        obj.setTextFormat(Qt.PlainText)
        obj.setObjectName(style)
        return obj

    def reload(self):
        self.items,issues=lib.catalog()
        self.status.setText('Dodaj pliki .bsrmap do CustomTracks i odśwież listę. Przed zmianą trasy zamknij grę.'
                            if not issues else f'Pominięto {len(issues)} plików. Najedź tutaj, aby sprawdzić powód.')
        self.status.setToolTip('\n'.join(f'{p.name} — {err}' for p,err in issues))
        self.filter()

    def filter(self):
        q=self.search.text().strip().casefold()
        self.rows=[e for e in self.items if q in f'{e.title} {e.author} {e.project}'.casefold()]
        self.list.clear()
        self.list.addItems([e.title for e in self.rows])
        self.count.setText(f'Widoczne trasy   {len(self.rows)} / {len(self.items)}')
        active=lib.current().get('uid')
        self.list.setCurrentRow(next((i for i,e in enumerate(self.rows) if e.uid==active),0))
        self.select(self.list.currentRow())

    def select(self,i):
        self.play.setEnabled(i>=0 and self.job.state()==QProcess.NotRunning)
        self.image.clear()
        if i<0:
            self.title.setText('Brak pasujących tras')
            self.details.clear()
            return
        e=self.rows[i]
        self.title.setText(e.title[:48])
        self.details.setText(f'{e.author or "BSR"}   ·   v{e.version}   ·   {e.uid[:8]}\nW grze wybierz TRACK  →  {e.project[:15]}')
        if lib.TRACK_TYPES:
            self.details.setText(f'{e.project[:15]}   ·   {e.uid[:8]}\nW grze wybierz TRACK TYPE  →  CUSTOM TRACKS')
        try:
            pic=QPixmap()
            pic.loadFromData(lib.bsrmap.read_map(e.file)[1]['preview.jpg'])
            self.image.setPixmap(pic.scaled(self.image.size(),Qt.KeepAspectRatio,Qt.SmoothTransformation))
        except Exception:
            self.play.setEnabled(False)
            self.status.setText('Nie można odczytać mapy. Odśwież listę.')

    def busy(self,flag):
        self.progress.setVisible(flag)
        for obj in (self.refresh,self.search,self.list,self.play):
            obj.setEnabled(not flag)

    def run(self):
        e=self.rows[self.list.currentRow()]
        self.busy(True)
        self.status.setText('Sprawdzam zasoby i przygotowuję tor. Pierwsze generowanie może potrwać kilkadziesiąt sekund.')
        self.job.start(sys.executable,['-B',lib.__file__,'--play','--id',e.uid,'--archive',e.archive])

    def done(self,code,status):
        self.busy(False)
        err=bytes(self.job.readAllStandardError()).decode('utf8','replace').strip()
        self.job.readAllStandardOutput()
        self.status.setText('Przekazano uruchomienie gry do Windows. Zamknij grę przed zmianą trasy.'
                            if code==0 and status==QProcess.NormalExit else
                            (err.splitlines() or ['Nie udało się przygotować toru. Sprawdź library.log.'])[-1])

    def error(self,err):
        if err==QProcess.FailedToStart:
            self.busy(False)
            self.status.setText('Nie udało się włączyć generatora.')

    def closeEvent(self,event):
        if self.job.state()!=QProcess.NotRunning:
            event.ignore()
            self.status.setText('Poczekaj na zakończenie przygotowywania trasy.')
        else:
            super().closeEvent(event)


if __name__=='__main__':
    app=QApplication(sys.argv)
    window=Library()
    window.show()
    sys.exit(app.exec())
