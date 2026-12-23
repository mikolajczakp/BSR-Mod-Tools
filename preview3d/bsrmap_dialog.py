"""Editor actions for .bsrmap projects."""
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QDialog,QDialogButtonBox,QFormLayout,QLabel,QLineEdit,
                               QPlainTextEdit,QFileDialog,QMessageBox,QApplication)
import bsrmap as M
import route


def form(parent,details,package=None,library=False):
    dialog = QDialog(parent)
    dialog.setWindowTitle('Import .bsrmap' if package else 'Eksport .bsrmap')
    layout = QFormLayout(dialog)
    dialog.setMinimumWidth(420)
    fields = {}
    if package:
        manifest,parts = package
        preview = QLabel()
        pix = QPixmap()
        if not pix.loadFromData(parts['preview.jpg'],'JPEG'):
            raise ValueError('Uszkodzona miniatura')
        preview.setPixmap(pix.scaledToWidth(400,Qt.SmoothTransformation))
        layout.addRow(preview)
    for k,label in [('title','Tytuł'),('author','Autor'),('version','Wersja trasy'),('description','Opis')]:
        if k=='description':
            edit = QPlainTextEdit(details[k])
            edit.setMaximumHeight(90)
        else:
            edit = QLineEdit(details[k])
            edit.setMaxLength(32 if k=='version' else 96)
        edit.setReadOnly(package is not None)
        layout.addRow(label,edit)
        fields[k] = edit
    if package:
        deps = manifest['requires']
        if 'library' in deps:
            count = len(deps['library']['sha256'])
            models = len(deps['models'])
            layout.addRow('Biblioteka',QLabel(f'Modele {models} · materiały {count-models}'))
        else:
            layout.addRow('Biblioteka',QLabel('Starsza mapa · kontrola bez skrótów zasobów'))
        name = manifest['project']
        if route.destination(name).parent.exists():
            name = route.available(name)
            layout.addRow(QLabel('Projekt już istnieje. Import utworzy osobną kopię.'))
        dest = QLineEdit(name)
        dest.setMaxLength(48)
        layout.addRow('Nazwa projektu',dest)
    tip = QLabel('Otwiera projekt do edycji. Aby pojeździć, wykonaj osobny eksport do gry.'
                 if package else 'Mapa pojawi się w Custom po ponownym uruchomieniu startera.' if library else 'Plik zawiera projekt i miniaturę. Do otwarcia potrzebny jest edytor z zasobami BSR.')
    tip.setWordWrap(True)
    layout.addRow(tip)
    buttons = QDialogButtonBox(QDialogButtonBox.Ok|QDialogButtonBox.Cancel)
    buttons.button(QDialogButtonBox.Ok).setText('Importuj' if package else 'Sprawdź i dodaj…' if library else 'Zapisz jako…')
    buttons.button(QDialogButtonBox.Cancel).setText('Anuluj')
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addRow(buttons)
    if not dialog.exec():
        return None
    if package:
        return dest.text().strip()
    return M.metadata(**{k:(edit.toPlainText() if k=='description' else edit.text()).strip()
                         for k,edit in fields.items()})


def queue_cache(parent,target):
    # The standard World 3D starter installs the background cache callback.
    parent.status.setText(f'Zapisano {target.name} · uruchom ponownie starter gry.')


def run(parent,file=None,*,library=False,check_only=False):
    if parent.worker:
        return
    try:
        plan = None
        if file:
            package = M.read_map(file)
            name = form(parent,package[0]['info'],package)
            if name is None:
                return
            if route.destination(name).parent.exists():
                raise ValueError('Wybierz wolną nazwę projektu.')
        else:
            i,version,radius = parent.active
            name,src,_ = parent.options[i]
            saved = next((r for n,p,r in route.catalogue() if n==name and p==src),None)
            if version!=2 or saved is None or abs(saved-radius)>.005 or parent.radius.value()!=radius:
                raise ValueError('Zapisz trasę V2 wraz z jej promieniem przed eksportem.')
            if not check_only:
                from library_export import L,destination
                details = form(parent,M.info(src),library=library)
                if details is None:
                    return
                if library:
                    plan = destination(L.MAPS,name)
                    target = plan[0]
                else:
                    path,_ = QFileDialog.getSaveFileName(parent,'Zapisz mapę',name+'.bsrmap','Mapa BSR (*.bsrmap)')
                    if not path:
                        return
                    target = Path(path)
                    if target.is_symlink():
                        raise ValueError('Wybierz zwykły plik docelowy.')
                    target = target.resolve()
                    if target.suffix.lower()!='.bsrmap':
                        target = Path(path+'.bsrmap')
                        if target.exists():
                            raise ValueError('Plik już istnieje. Wybierz inną nazwę.')
                    if target.parent in (L.MAPS,L.MAPS/'Library'):
                        plan = destination(L.MAPS,name,target)
                if plan and plan[1]:
                    b = QMessageBox.StandardButton
                    if QMessageBox.question(parent,'Aktualizacja biblioteki',
                            f'Zastąpić {target}? Zmiana warstw może utworzyć osobny zestaw rekordów.',
                            b.Yes|b.No,b.No)!=b.Yes:
                        return
        dirty = parent.changed_layers()
        if dirty:
            b = QMessageBox.StandardButton
            if QMessageBox.question(parent,'Projekt','Zapisać zmienione warstwy przed kontynuowaniem?',
                                    b.Save|b.Cancel,b.Save)!=b.Save or not all(p.save() for p in dirty):
                return
        if plan or check_only:
            from review_dialog import review
            result = review(parent,src,None if check_only else 'Aktualizuj trasę' if plan[1] else 'Dodaj do gry')
            if not result or check_only:
                return
            if abs(result['radius']-radius)>.005:
                raise ValueError('Zmieniono promień projektu. Wczytaj trasę ponownie.')
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            if file:
                parent.show_route(*M.import_map(package,name))
                parent.status.setText(f'Zaimportowano {name} · projekt V2')
            else:
                if plan:
                    from library_export import install
                    size = install(src,details,L.MAPS,plan,result['snapshot'])
                else:
                    size = M.export_map(src,target,details)
                parent.status.setText(f'Zapisano {target} · {size/1024:.1f} KiB')
        finally:
            QApplication.restoreOverrideCursor()
        if plan:
            queue_cache(parent,target)
    except Exception as exc:
        parent.error(f'Mapa BSR · {exc}')
