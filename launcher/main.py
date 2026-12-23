"""One desktop entry for the existing racing mod and World 3D."""
import sys
import traceback
from PySide6.QtCore import Qt,QRect,QSize,QPointF,QProcess,QProcessEnvironment,QLockFile
from PySide6.QtGui import QPainter,QColor,QPixmap,QImage,QIcon,QFont,QPolygonF,QPen,QRadialGradient
from PySide6.QtWidgets import (QApplication,QWidget,QLabel,QPushButton,QVBoxLayout,QHBoxLayout,
    QGridLayout,QComboBox,QCheckBox,QDialog,QMessageBox)
import core

STYLE = """
QWidget {background:#121c29;color:#f4f6fb;font:10pt "Segoe UI"}
QLabel#section {color:#a7bacd;font:bold 9pt "Segoe UI"}
QLabel#status {color:#91d9c1;font:9pt "Segoe UI"}
QPushButton, QComboBox {background:#243244;border:1px solid #394b60;border-radius:7px;
    padding:9px 13px;font:600 11pt "Segoe UI"}
QPushButton#tile,QPushButton#play {text-align:left;padding-left:17px}
QPushButton:hover,QComboBox:hover {background:#31465a}
QPushButton#play,QPushButton#save {background:#ff874d;color:#181d25;border-color:#ff874d;font:bold 12pt "Segoe UI"}
QPushButton#play:hover,QPushButton#save:hover {background:#ffa16f}
QPushButton:focus,QComboBox:focus {border:1px solid #f6f8ff}
QPushButton:disabled,QPushButton#play:disabled {background:#233143;color:#7e91a4;border-color:#233143}
QPushButton#exit {background:transparent;padding:5px;border:none;color:#b5c5d5}
QPushButton#exit:hover,QPushButton#exit:focus {color:white;background:#243244}
QCheckBox {spacing:8px;padding:4px 0}
QCheckBox::indicator {width:17px;height:17px}
QComboBox {padding:5px 10px}
QComboBox::drop-down {width:27px;border:none}
QComboBox QAbstractItemView {selection-background-color:#375471}
"""


def icon(kind):
    pm = QPixmap(48,48)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.scale(2,2)
    if kind=='play':
        p.setPen(Qt.NoPen)
        p.setBrush(QColor('#18202c'))
        p.drawPolygon(QPolygonF([QPointF(5,2),QPointF(21,12),QPointF(5,22)]))
    else:
        p.setPen(QPen(QColor('#b9ccdf'),1.8,Qt.SolidLine,Qt.RoundCap))
        if kind=='track':
            p.drawRoundedRect(2,4,20,16,6,6)
            p.drawRoundedRect(6,8,12,8,3,3)
            p.drawLine(13,4,13,8)
        else:
            p.setBrush(QColor('#243244'))
            for y,x in ((5,8),(12,16),(19,10)):
                p.drawLine(2,y,22,y)
                p.drawEllipse(QPointF(x,y),2.3,2.3)
    p.end()
    return QIcon(pm)


class Art(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedWidth(314)
        self.image = QImage.fromData(core.bitmap(),'DIB')

    def paintEvent(self,event):
        p = QPainter(self)
        p.fillRect(self.rect(),Qt.white)
        p.setRenderHints(QPainter.Antialiasing|QPainter.SmoothPixmapTransform)
        for y in range(0,self.height(),22):
            for x in range(0,314,22):
                if (x+y)%44==0:
                    p.fillRect(x,y,22,22,QColor('#f2f4f6'))
        fade = QRadialGradient(156,221,175)
        fade.setColorAt(.55,QColor('white'))
        fade.setColorAt(1.,QColor(255,255,255,0))
        p.fillRect(self.rect(),fade)
        p.save()
        p.translate(48,27)
        p.shear(-.16,0)
        font = QFont('Arial Black')
        font.setWeight(QFont.Black)
        for text,size,y,col in [('BIG SCALE',33,33,'#192535'),('RACING',49,80,'#db3d28')]:
            font.setPixelSize(size)
            p.setFont(font)
            p.setPen(QColor(col))
            p.drawText(12,y,text)
        p.restore()
        if not self.image.isNull():
            w = 258
            h = int(w*self.image.height()/self.image.width())
            p.setCompositionMode(QPainter.CompositionMode_Multiply)
            p.drawImage(QRect(28,124,w,h),self.image,self.image.rect().adjusted(2,2,-2,-2))
            p.setCompositionMode(QPainter.CompositionMode_SourceOver)
        p.setPen(Qt.NoPen)
        for x,col in ((-40,'#192535'),(162,'#db3d28'),(195,'#ff874d')):
            p.setBrush(QColor(col))
            y = self.height()
            p.drawPolygon(QPolygonF([QPointF(x,y),QPointF(x+36,y-29),QPointF(x+250,y-29),QPointF(x+250,y)]))
        p.end()


def section(text):
    label = QLabel(text)
    label.setObjectName('section')
    return label


class Preferences(QDialog):
    def __init__(self,parent,config):
        super().__init__(parent)
        self.config = config
        self.setWindowTitle('Ustawienia gry')
        self.setMinimumWidth(530)
        box = QVBoxLayout(self)
        box.setContentsMargins(24,22,24,22)
        box.setSpacing(12)
        v = config.values
        box.addWidget(section('OBRAZ I DŹWIĘK'))
        grid = QGridLayout()
        box.addLayout(grid)
        self.res = QComboBox()
        current = v['horizontalresolution'],v['verticalresolution']
        modes = {(800,600),(1024,768),(1280,720),(1366,768),(1600,900),(1920,1080),(2560,1440),(3840,2160),current}
        for pair in sorted(modes):
            self.res.addItem('%d × %d'%pair,pair)
            if pair==current:
                self.res.setCurrentIndex(self.res.count()-1)
        self.mode = QComboBox()
        self.mode.addItems(['Pełny ekran','Okno'])
        self.mode.setCurrentIndex(v['windowed'])
        self.scale = QComboBox()
        self.scale.addItems([f'{x}%' for x in range(100,201,25)])
        self.scale.setCurrentIndex(v['ui_scale'])
        for i,(title,field) in enumerate([('Rozdzielczość',self.res),('Tryb wyświetlania',self.mode),
                                          ('Skala interfejsu',self.scale)]):
            grid.addWidget(QLabel(title),i,0)
            grid.addWidget(field,i,1)
        self.flags = {}
        for key,title in [('sound','Dźwięk gry'),('high_remote_carmodels','Szczegółowe modele przeciwników'),
                          ('ui_filter','Filtrowanie interfejsu'),('lap_delta','Różnica czasu okrążenia'),
                          ('grip_hud','Nawierzchnia i przyczepność'),('track_info','Nazwa trasy i warunki wyścigu')]:
            if key=='lap_delta':
                box.addWidget(section('PODCZAS JAZDY'))
            flag = QCheckBox(title)
            flag.setChecked(bool(v[key]))
            self.flags[key] = flag
            box.addWidget(flag)
        row = QHBoxLayout()
        box.addLayout(row)
        row.addStretch()
        for title,fn in [('Anuluj',self.reject),('Zapisz',self.save)]:
            b = QPushButton(title)
            b.clicked.connect(fn)
            row.addWidget(b)
        b.setObjectName('save')
        b.setDefault(True)

    def save(self):
        x,y = self.res.currentData()
        values = dict(horizontalresolution=x,verticalresolution=y,windowed=self.mode.currentIndex(),
                      ui_scale=self.scale.currentIndex())
        values.update({k:int(b.isChecked()) for k,b in self.flags.items()})
        try:
            self.config.save(values)
        except Exception as exc:
            QMessageBox.warning(self,'Nie zapisano ustawień',str(exc))
            return
        self.accept()


class Launcher(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle('Big Scale Racing')
        self.setWindowFlags(self.windowFlags() & ~Qt.WindowMaximizeButtonHint)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0,0,0,0)
        layout.setSpacing(0)
        self.art = Art()
        if not self.art.image.isNull():
            self.setWindowIcon(QIcon(QPixmap.fromImage(self.art.image)))
        layout.addWidget(self.art)
        menu = QVBoxLayout()
        layout.addLayout(menu,1)
        menu.setContentsMargins(30,27,30,21)
        menu.setSpacing(12)
        menu.addWidget(section('BIG SCALE RACING    /    1.11 B'))
        menu.addStretch()
        self.buttons = []
        for key,title,fn in [('play','Graj',lambda:self.start(True)),('track','Edytor tras',lambda:self.start(False)),
                             ('settings','Ustawienia',self.settings)]:
            b = QPushButton(icon(key),'   '+title)
            b.setObjectName('play' if key=='play' else 'tile')
            b.setIconSize(QSize(21,21))
            b.setMinimumHeight(61 if key=='play' else 53)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(fn)
            self.buttons.append(b)
            menu.addWidget(b)
        menu.addStretch()
        self.status = QLabel()
        self.status.setObjectName('status')
        self.status.setTextFormat(Qt.PlainText)
        self.status.setWordWrap(True)
        self.status.setMinimumHeight(38)
        menu.addWidget(self.status)
        quit_button = QPushButton('Zakończ')
        quit_button.setObjectName('exit')
        quit_button.clicked.connect(self.close)
        menu.addWidget(quit_button)
        self.resize(650,402)
        self.setMinimumSize(650,402)
        self.job = None
        self.ready()

    def ready(self):
        try:
            v = core.Settings().values
            mode = 'Okno' if v['windowed'] else 'Pełny ekran'
            self.status.setText(f"{v['horizontalresolution']} × {v['verticalresolution']}   ·   {mode}   ·   UI {100+25*v['ui_scale']}%")
        except Exception:
            self.status.setText('Sprawdź pliki konfiguracyjne.')

    def settings(self):
        try:
            if Preferences(self,core.Settings()).exec():
                self.ready()
        except Exception as exc:
            QMessageBox.warning(self,'Ustawienia',str(exc))

    def start(self,game):
        if self.job is not None:
            return
        try:
            args,env = core.command(game)
        except Exception as exc:
            QMessageBox.warning(self,'Nie można uruchomić',str(exc))
            return
        self.game = game
        job = self.job = QProcess(self)
        process_env = QProcessEnvironment()
        for key,value in env.items():
            process_env.insert(key,value)
        job.setProcessEnvironment(process_env)
        job.setWorkingDirectory(str(core.ROOT))
        job.setProcessChannelMode(QProcess.MergedChannels)
        self.tail = bytearray()
        job.readyReadStandardOutput.connect(self.read)
        job.errorOccurred.connect(self.error)
        job.finished.connect(self.finished)
        for b in self.buttons:
            b.setEnabled(False)
        self.status.setText('Uruchamianie gry…' if game else 'Uruchamianie edytora…')
        job.started.connect(self.started)
        job.start(args[0],args[1:])

    def started(self):
        self.status.setText('Gra jest uruchomiona.' if self.game else 'Edytor jest uruchomiony.')
        self.showMinimized()

    def read(self):
        self.tail.extend(bytes(self.job.readAllStandardOutput()))
        del self.tail[:-4096]

    def error(self,kind):
        if kind==QProcess.FailedToStart:
            self.tail.extend(self.job.errorString().encode())
            self.finished(1,QProcess.CrashExit)

    def finished(self,code,status):
        self.read()
        self.job.deleteLater()
        self.job = None
        for b in self.buttons:
            b.setEnabled(True)
        self.ready()
        self.showNormal()
        if code or status!=QProcess.NormalExit:
            box = QMessageBox(QMessageBox.Warning,'Big Scale Racing','Nie udało się uruchomić programu lub został on przerwany.',parent=self)
            box.setDetailedText(self.tail.decode('utf8','replace') or f'Kod zakończenia {code}')
            box.exec()

    def closeEvent(self,event):
        if self.job is not None:
            self.status.setText('Najpierw zamknij grę lub edytor.')
            event.ignore()
        else:
            event.accept()


if __name__=='__main__':
    app = QApplication([])
    app.setStyle('Fusion')
    app.setStyleSheet(STYLE)
    lock = QLockFile(str(core.LAB/'launcher.lock'))
    if not lock.tryLock(0):
        QMessageBox.information(None,'Big Scale Racing','Launcher jest już otwarty lub jego katalog jest niedostępny.')
        sys.exit(1)
    try:
        win = Launcher()
        win.show()
        sys.exit(app.exec())
    except Exception:
        QMessageBox.critical(None,'Big Scale Racing',traceback.format_exc())
