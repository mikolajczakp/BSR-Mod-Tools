"""BSR launcher. Only the active lab's two configuration files are editable."""
import ctypes as ct
from contextlib import contextmanager
import msvcrt
import os
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
TOOLS = ROOT/'BSR_ModTools'
LAB = ROOT/'BSR_Diagnostics/5X2'
GAME = LAB/'Game'
PY = TOOLS/'.venv/Scripts/python.exe'
EDITOR = ROOT/'BSR_Diagnostics/5T4/editor.py'
RACING = TOOLS/'tools/racing/launch.py'
ENV = dict(BSR_EXPERT_PROFILE='B', BSR_BANDIT='1', BSR_GARAGE='1', BSR_SHADOW8='0',
           BSR_5Z2='1', BSR_5Z3='1', BSR_5Z3A='1', BSR_5Z4='1', BSR_TRAFFIC='5')
FILES = {'Config.ini': ('horizontalresolution','verticalresolution','windowed','sound','high_remote_carmodels'),
         'bsr_mod.ini': ('ui_scale','ui_filter','lap_delta','grip_hud','track_info')}


def command(game):
    script = RACING if game else EDITOR
    if not game and not script.exists():
        script = TOOLS/'preview3d/preview.py'
    for f in [PY,script]+([GAME/'Big Scale Racing.exe',GAME/'bamms.dll',GAME/'e4.lab'] if game else []):
        if not f.is_file():
            raise FileNotFoundError(f'Brak pliku {f}')
    env = dict(os.environ,PYTHONUTF8='1')
    env.pop('BSR_DIRECT_PLAY', None)
    if game:
        env.update(ENV)
        if (LAB/'ea-build.sha256').is_file():
            env.update(BSR_GARAGE='0', BSR_BANDIT='0')
        try:
            values = Settings().values
        except (OSError, ValueError):
            pass  # Leave the native configuration dialog available.
        else:
            if all(0 < values[k] <= 16384 for k in ('horizontalresolution','verticalresolution')):
                env['BSR_DIRECT_PLAY'] = '1'
    return [str(PY),'-B',str(script)]+(['--play'] if game else []),env


def bitmap():
    # Read the original DIB resource as data, without executing the game.
    k = ct.WinDLL('kernel32')
    p = ct.c_void_p
    for func in (k.LoadLibraryExW,k.FindResourceW,k.LoadResource,k.LockResource):
        func.restype = p
    handle = p(k.LoadLibraryExW(str(ROOT/'Big Scale Racing.exe'),None,2))
    if not handle:
        return b''
    try:
        r = p(k.FindResourceW(handle,p(138),p(2)))
        if not r:
            return b''
        addr = k.LockResource(p(k.LoadResource(handle,r)))
        return ct.string_at(addr,k.SizeofResource(handle,r)) if addr else b''
    finally:
        k.FreeLibrary(handle)


def atomic(path,data):
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as out:
        tmp = Path(out.name)
        out.write(data)
    try:
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


@contextmanager
def exclusive(lab):
    # Same lock as the Racing starter and map compiler.
    with (lab/'BSR_MapCache/lock').open('a+b') as f:
        f.seek(0)
        try:
            msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        except OSError as exc:
            raise RuntimeError('Gra lub edytor przygotowuje trasę. Spróbuj ponownie za chwilę.') from exc
        try:
            if lab==LAB:
                ps = "Get-Process | Where-Object ProcessName -eq 'Big Scale Racing' | Select-Object -ExpandProperty Id"
                if subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',ps],
                                  capture_output=True,check=True,timeout=6,
                                  creationflags=subprocess.CREATE_NO_WINDOW).stdout.strip():
                    raise RuntimeError('Zamknij grę przed zmianą ustawień.')
            yield
        finally:
            f.seek(0)
            msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)


def field(key):
    return re.compile(rb'(?im)^[ \t]*'+key.encode()+rb'[ \t]*=[ \t]*(\d+)(?=[ \t]*(?:\r?$|//|;|#))')


class Settings:
    def __init__(self,lab=LAB):
        self.lab = lab
        self.raw,self.values = {},{}
        for name,keys in FILES.items():
            src = lab/'Game'/name
            raw = self.raw[src] = src.read_bytes()
            for key in keys:
                matches = field(key).findall(raw)
                if len(matches)!=1:
                    raise ValueError(f'Sprawdź {key} w {name}.')
                self.values[key] = int(matches[0])

    def save(self,values):
        changes = {}
        for src,raw in self.raw.items():
            data = raw
            for key in FILES[src.name]:
                v = values[key]
                if v==self.values[key]:
                    continue
                limit = 16384 if key.endswith('resolution') else 4 if key=='ui_scale' else 1
                if type(v)!=int or not (1 if limit>4 else 0)<=v<=limit:
                    raise ValueError(key)
                a,b = field(key).search(data).span(1)
                data = data[:a]+str(v).encode()+data[b:]
            if data!=raw:
                changes[src] = data
        if not changes:
            return
        with exclusive(self.lab):
            if any(src.read_bytes()!=raw for src,raw in self.raw.items()):
                raise RuntimeError('Konfiguracja się zmieniła. Otwórz ustawienia ponownie.')
            backup = self.lab/'LauncherBackup'
            backup.mkdir(exist_ok=True)
            written = []
            try:
                for src,data in changes.items():
                    atomic(backup/src.name,self.raw[src])
                    atomic(src,data)
                    written.append(src)
                    if src.read_bytes()!=data:
                        raise OSError(f'Błąd zapisu {src.name}')
            except Exception:
                for src in written:
                    atomic(src,self.raw[src])
                raise
            self.raw.update(changes)
            self.values.update(values)
