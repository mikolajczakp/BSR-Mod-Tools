"""Run the World V2 exporter in a separate OpenGL process."""
from pathlib import Path
import sys
from PySide6.QtCore import QProcess, Qt
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QProgressBar, QVBoxLayout


class ExportDialog(QDialog):
    def __init__(self,parent,project,label,update,review=False):
        super().__init__(parent)
        self.review = review
        self.setWindowTitle(('Raport trasy · ' if review else 'Eksport do gry · ')+label)
        self.setMinimumWidth(440)
        layout = QVBoxLayout(self)
        self.info = QLabel('Sprawdzanie kolizji i obliczanie cieni…' if review else 'Uruchamianie eksportu…')
        self.info.setTextFormat(Qt.PlainText)
        self.info.setWordWrap(True)
        self.info.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.info)
        self.bar = QProgressBar()
        self.bar.setRange(0,0)
        layout.addWidget(self.bar)
        self.done_button = QPushButton('Zamknij')
        self.done_button.setEnabled(False)
        self.done_button.clicked.connect(self.reject if review else self.accept)
        layout.addWidget(self.done_button)
        if review:
            self.proceed = QPushButton('Dalej · wybierz nazwę toru')
            self.proceed.clicked.connect(self.accept)
            self.proceed.setEnabled(False)
            layout.addWidget(self.proceed)
        self.output = bytearray()
        self.ok = False
        self.job = QProcess(self)
        self.job.setProcessChannelMode(QProcess.MergedChannels)
        self.job.readyReadStandardOutput.connect(self.read)
        self.job.finished.connect(self.finished_job)
        self.job.errorOccurred.connect(self.error)
        args = ['-B','-X','utf8',str(Path(__file__).with_name('game_export.py'))]
        if update:
            args.append('--update')
        if review:
            args = ['-B','-X','utf8',str(Path(__file__).with_name('world_quality.py')),project]
        else:
            args += ['--',project,label]
        self.job.start(sys.executable,args)

    def reject(self):
        if self.done_button.isEnabled():
            super().reject()

    def read(self):
        self.output.extend(bytes(self.job.readAllStandardOutput()))
        if self.review:
            return
        lines = self.output.decode('utf8','replace').splitlines()
        if lines:
            self.info.setText(lines[-1])

    def error(self,kind):
        if kind==QProcess.FailedToStart:
            self.output.extend(self.job.errorString().encode())
            self.finished_job(-1,QProcess.CrashExit)

    def finished_job(self,code,status):
        self.read()
        self.ok = code==0 and status==QProcess.NormalExit
        msg = self.output.decode('utf8','replace').strip()
        if self.ok and self.review:
            import json
            try:
                msg = self.show_report(json.loads(msg.splitlines()[-1]))
                self.proceed.setEnabled(True)
            except Exception as exc:
                self.ok = False
                msg = 'Raport niedostępny · '+str(exc)
        elif self.ok:
            msg = msg[msg.rfind('Zainstalowano '):]
        else:
            msg = 'Eksport nieudany.\n'+'\n'.join(msg.splitlines()[-2:])
        self.info.setText(msg)
        self.bar.hide()
        self.done_button.setEnabled(True)

    def show_report(self,q):
        import base64
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QImage,QPixmap,QPainter,QPen,QColor,QPolygonF
        n = q['n']
        pixels = base64.b64decode(q['mask'])
        if len(pixels)!=n*n:
            raise ValueError('Błędny rozmiar maski')
        img = QImage(pixels,n,n,n,QImage.Format_Grayscale8).convertToFormat(QImage.Format_RGB32)
        img.invertPixels()
        img = img.mirrored(False,True)
        painter = QPainter(img)
        painter.setRenderHint(QPainter.Antialiasing)
        points = QPolygonF([QPointF(x,n-y) for x,y in q['line']])
        painter.setPen(QPen(QColor('#008c93'),n/280))
        painter.drawPolyline(QPolygonF(list(points)+[points[0]]))
        painter.setPen(QPen(QColor('#d84b27'),n/55,Qt.SolidLine,Qt.RoundCap))
        painter.drawPoint(points[0])
        painter.end()
        view = QLabel()
        view.setAlignment(Qt.AlignCenter)
        size = min(320,max(128,self.screen().availableGeometry().height()-410))
        view.setPixmap(QPixmap.fromImage(img).scaledToWidth(size,Qt.SmoothTransformation))
        self.layout().insertWidget(0,view)
        self.setMinimumWidth(510)
        stats = q['collision']
        rows = [f"Maska auta {q['car']}% · podłoże {q['ground']}% · start na czerwono",
                "Ciemniejsze pola oznaczają silniejszy cień. Turkusowa linia to oś toru.",
                f"Tor {q['length']:.1f} m · jezdnia {q['width']:.2f} m · korytarz AI {q['ai_width']:.2f} m",
                f"Obiekty {q['objects']} · trójkąty kolizji {stats['triangles']} · testy FST {stats['queries']}",
                "Malowanie terenu zmienia wygląd."]
        if q.get('grip'):
            rows.append('Gracz · '+ ' · '.join(f'{name} {v}%' for name,v in
                        zip(('Asfalt','Szuter','Trawa','Piasek','Poza'),q['grip'].values())))
        else:
            rows.append('5Q wyłączone · trawa i pobocza mają indeks 18.')
        if q['clearance'] is not None:
            rows.append(f"Most · podpory {q['piers']} · prześwit {q['clearance']:.2f} m")
        rows.extend('• '+s for s in q['warnings'][:4])
        return '\n'.join(rows)
