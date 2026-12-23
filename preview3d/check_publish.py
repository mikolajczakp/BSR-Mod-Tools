"""Headless checks. Never install a track."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import QEventLoop,QTimer
import game_export as E
from bake_world import scale_car_mask
from export_dialog import ExportDialog


def blocked(root,label,update=False):
    try:
        E.destination(root,'Oval_01',label,update)
    except (ValueError,FileExistsError):
        return
    raise AssertionError(label)


if __name__=='__main__':
    mask = bytes(range(106))
    assert scale_car_mask(mask,0)==bytes(106)
    assert scale_car_mask(mask,100)==mask
    assert scale_car_mask(mask,130)[-1]==137
    assert scale_car_mask(mask,200)[-1]==210
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        for label in ('','../test','NUL','A'*25,'track.txt'):
            blocked(root,label)
        for label in ('Oval_01','Oval_01_TEST','Alias'):
            d = E.destination(root,'Oval_01',label,False)
            d.mkdir()
            info = dict(name='Oval_01')
            if label=='Alias':
                info.update(installed_as=label)
            (d/'world.json').write_text(json.dumps(info))
            blocked(root,label)
        blocked(root,'Oval_01_TEST',True)
        for label in ('Oval_01','Alias'):
            assert E.destination(root,'Oval_01',label,True)==root/label
        for i in range(8):
            (root/str(i)).mkdir()
            (root/str(i)/'real80_meta.fso').touch()
        blocked(root,'New')
    app = QApplication([])
    dialog = ExportDialog(None,'__missing__','invalid.name',False)
    loop = QEventLoop()
    dialog.job.finished.connect(loop.quit)
    QTimer.singleShot(15000,loop.quit)
    loop.exec()
    assert dialog.done_button.isEnabled() and not dialog.ok and b'ValueError' in dialog.output,dialog.output
    print('Publish guards, mask scaling and child process OK')
