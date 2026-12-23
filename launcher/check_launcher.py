"""Private Qt and INI tests. No game, editor or visible windows."""
from tempfile import TemporaryDirectory
from unittest.mock import patch
from pathlib import Path
import re
import core
import main


def rejected(fn):
    try:
        fn()
    except (RuntimeError,ValueError,OSError):
        return
    raise AssertionError('Expected rejection')


def run():
    app = main.QApplication([])
    app.setStyle('Fusion')
    app.setStyleSheet(main.STYLE)
    win = main.Launcher()
    assert not win.art.image.isNull()
    real = core.Settings()
    with TemporaryDirectory() as tmp:
        lab = Path(tmp)
        game = lab/'Game'
        game.mkdir()
        (lab/'BSR_MapCache').mkdir()
        for src,raw in real.raw.items():
            (game/src.name).write_bytes(raw+b'\r\n// preserve \xff\r\n')
        cfg = core.Settings(lab)
        dialog = main.Preferences(win,cfg)
        for w in (win,dialog):
            w.ensurePolished()
            pix = main.QPixmap(w.size())
            w.render(pix)
            assert not w.isVisible()
        dialog.flags['lap_delta'].toggle()
        dialog.mode.setCurrentIndex(1-cfg.values['windowed'])
        dialog.scale.setCurrentIndex(2)
        dialog.res.setCurrentIndex(1)
        with patch.object(main.QMessageBox,'warning',side_effect=AssertionError):
            dialog.save()
        assert dialog.result()==1
        after = core.Settings(lab)
        assert after.values==cfg.values and after.values['ui_scale']==2
        assert after.values['lap_delta']!=real.values['lap_delta']
        assert all(data.endswith(b'// preserve \xff\r\n') for data in after.raw.values())
        assert all((lab/'LauncherBackup'/src.name).exists() for src in after.raw)
        with core.exclusive(lab):
            rejected(lambda:after.save(real.values))
        atomic = core.atomic
        def fail(path,data):
            if path==game/'bsr_mod.ini':
                raise OSError('Injected failure')
            atomic(path,data)
        with patch.object(core,'atomic',fail):
            rejected(lambda:after.save(real.values))
        assert core.Settings(lab).raw==after.raw
        (game/'Config.ini').write_bytes(b'changed')
        rejected(lambda:after.save(real.values))
    for game in (True,False):
        args,env = core.command(game)
        assert env.get('BSR_DIRECT_PLAY') == ('1' if game else None)
        with patch.object(core,'Settings',side_effect=FileNotFoundError):
            assert 'BSR_DIRECT_PLAY' not in core.command(game)[1]
        with patch.object(main.QProcess,'start') as start:
            win.buttons[int(not game)].click()
            assert not any(b.isEnabled() for b in win.buttons)
            start.assert_called_once_with(args[0],args[1:])
            assert win.job.workingDirectory()==str(core.ROOT)
            win.job = None
            for b in win.buttons:
                b.setEnabled(True)
        if game:
            assert args[-1]=='--play'
            for cmd in ('BSR Racing.cmd','BSR Racing 5Z4.cmd'):
                for k,v in re.findall(r'set "?(BSR_\w+)=([\w]+)',(core.ROOT/cmd).read_text()):
                    assert env[k]==v
        else:
            assert args[-1]==str(core.EDITOR)
    assert real.raw==core.Settings().raw
    print('OK · private renders, settings, lock, rollback, stale write, game/editor commands')


if __name__=='__main__':
    run()
