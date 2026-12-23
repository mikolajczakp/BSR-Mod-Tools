"""Full V2 checks outside the GUI process."""
import json
from pathlib import Path
import sys
from PySide6.QtCore import QProcess,Qt
from PySide6.QtWidgets import QDialog,QLabel,QProgressBar,QPushButton,QVBoxLayout,QPlainTextEdit


class Review(QDialog):
    def __init__(self,parent,src,action=None):
        super().__init__(parent)
        self.setWindowTitle('Kontrola trasy · '+src.parent.name)
        self.resize(490,330)
        layout = QVBoxLayout(self)
        self.title = QLabel('Wczytywanie projektu…')
        self.title.setTextFormat(Qt.PlainText)
        layout.addWidget(self.title)
        self.progress = QProgressBar()
        self.progress.setRange(0,0)
        layout.addWidget(self.progress)
        self.report = QPlainTextEdit()
        self.report.setReadOnly(True)
        layout.addWidget(self.report)
        self.go = QPushButton(action or 'Gotowe')
        self.go.setEnabled(False)
        self.go.clicked.connect(self.accept)
        layout.addWidget(self.go)
        self.cancel = QPushButton('Anuluj')
        self.cancel.clicked.connect(self.reject)
        layout.addWidget(self.cancel)
        self.result_data = None
        self.output = bytearray()
        self.job = QProcess(self)
        self.job.setProcessChannelMode(QProcess.MergedChannels)
        self.job.readyReadStandardOutput.connect(self.read)
        self.job.finished.connect(self.finish)
        self.job.errorOccurred.connect(self.failed)
        self.job.start(sys.executable,['-B','-X','utf8',str(Path(__file__).with_name('track_check.py')),str(src)])

    def reject(self):
        if self.job.state()!=QProcess.NotRunning:
            self.job.kill()
            self.job.waitForFinished()
        super().reject()

    def failed(self,kind):
        if kind==QProcess.FailedToStart:
            self.output.extend(self.job.errorString().encode())
            self.finish(1,QProcess.CrashExit)

    def read(self):
        self.output.extend(bytes(self.job.readAllStandardOutput()))
        for line in self.output.decode('utf8','replace').splitlines():
            if line.startswith('STEP '):
                self.title.setText(line[5:]+'…')

    def finish(self,code,status):
        self.read()
        self.progress.hide()
        self.cancel.setText('Zamknij')
        lines = self.output.decode('utf8','replace').splitlines()
        try:
            if code or status!=QProcess.NormalExit:
                raise ValueError()
            q = json.loads(next(s[7:] for s in lines if s.startswith('RESULT ')))
            warnings = q['warnings']
            self.report.setPlainText(f"Normal i Reverse   ·   po 32 pola startowe\n"
                f"Bramki ze startem   ·   {q['gates']} w każdym kierunku\n"
                f"Kolizje FST   ·   {q['triangles']} trójkątów, {q['queries']} testów\n\n"
                f"Ostrzeżenia   ·   {len(warnings)}\n"+'\n'.join('• '+s for s in warnings))
            self.title.setText('Można eksportować · '+('sprawdź ostrzeżenia' if warnings else 'bez uwag'))
            self.title.setStyleSheet('color:'+('#ffbd75' if warnings else '#7ae2c1'))
            self.result_data = q
            self.go.setEnabled(True)
        except (ValueError,StopIteration,KeyError,TypeError):
            self.title.setText('Eksport zablokowany')
            self.title.setStyleSheet('color:#ff8877')
            self.report.setPlainText('\n'.join(s.removeprefix('ERROR ') for s in lines[-6:] if not s.startswith('STEP '))
                                     or 'Proces kontroli nie zwrócił raportu.')


def review(parent,src,action=None):
    dialog = Review(parent,src,action)
    try:
        if dialog.exec():
            return dialog.result_data
    finally:
        dialog.deleteLater()
