"""Managed Real80 packages. The game reads ordinary files, never a partial build."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import logging
import msvcrt
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from uuid import uuid4

import game_export
import world_assets

ROOT = Path(__file__).resolve().parents[2]
LABEL = re.compile(r'ZZMap_[0-9a-f]{16}')
CUSTOM = re.compile(rb'(?mi)^custom=([A-Za-z0-9_-]{0,24})(?=\r?$)')
KEEP = 3


def plain(path):
    if path.is_symlink() or (path.exists() and path.stat().st_file_attributes & 1024):
        raise ValueError(f'Niedozwolone dowiązanie katalogu lub pliku {path}')


def write(path, data):
    tmp = path.with_name(uuid4().hex+'.tmp')
    with tmp.open('xb') as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,path)


def signature(root, archive, conditions=None):
    # Include the source archive, generator implementation and BSR donor data.
    h = hashlib.sha256(b'BSR-cache/1-D1')
    h.update(bytes.fromhex(archive))
    if conditions:
        import race_weather
        h.update(json.dumps(conditions).encode())
        h.update(race_weather.record(conditions)[0])
    for sub,pattern in (('BSR_ModTools/preview3d','*.py'),('BSR_ModTools/tools','*.py'),
                        ('Data/Tracks','*'),('Data/Maps_high','*'),('Data/Maps_low','*')):
        for f in sorted((root/sub).rglob(pattern)):
            if f.is_file() and (pattern=='*.py' or f.suffix.lower() in ('.fsp','.fso','.fst','.bin')):
                h.update(f.relative_to(root).as_posix().encode()+b'\0')
                h.update(bytes.fromhex(world_assets.digest(f)))
    return h.hexdigest()


def verified(folder, entry):
    try:
        if not LABEL.fullmatch(folder.name) or not folder.is_dir():
            return False
        plain(folder)
        for f in folder.rglob('*'):
            plain(f)
            if f.is_dir() and f.relative_to(folder).as_posix() not in (
                    'Maps_high','Maps_low','Maps_high/real80','Maps_low/real80'):
                return False
        f = folder/'world.json'
        if world_assets.digest(f)!=entry['report']:
            return False
        r = json.loads(f.read_bytes())
        if r['map_cache']!=entry['key'] or r['installed_as']!=folder.name:
            return False
        if not (folder/'real80_meta.fso').is_file() or not r.get('assets'):
            return False
        world_assets.verify(folder,r)
        return True
    except (OSError,ValueError,TypeError,KeyError):
        return False


class Cache:
    def __init__(self,root):
        self.root = root
        self.tracks = root/'CustomTracks'
        self.home = root/'BSR_MapCache'
        self.ini = root/'bsr_mod.ini'
        self.index = self.home/'index.json'
        for folder in (self.home,self.tracks):
            plain(folder)
            folder.mkdir(exist_ok=True)
        for f in (self.index,self.ini,self.home/'lock'):
            plain(f)

    @contextmanager
    def lock(self):
        with (self.home/'lock').open('a+b') as handle:
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(),msvcrt.LK_NBLCK,1)
            except OSError as exc:
                raise RuntimeError('Inny starter już przygotowuje mapę.') from exc
            try:
                yield
            finally:
                msvcrt.locking(handle.fileno(),msvcrt.LK_UNLCK,1)

    def save(self):
        write(self.index,json.dumps(self.state,ensure_ascii=False,indent=2).encode())

    def load(self):
        self.state = json.loads(self.index.read_bytes()) if self.index.exists() else dict(version=1,entries={})
        if self.state['version']!=1 or not all(LABEL.fullmatch(s) for s in self.state['entries']):
            raise ValueError('Nieznany indeks pamięci map.')
        self.entries = self.state['entries']
        self.before = self.ini.read_bytes()
        choices = CUSTOM.findall(self.before)
        if len(choices)!=1:
            raise ValueError('Oczekiwano jednego wpisu custom= w bsr_mod.ini.')
        self.selected = choices[0].decode('ascii')

    def switch(self,label):
        if not re.fullmatch('[A-Za-z0-9_-]{0,24}',label):
            raise ValueError('Błędna nazwa toru.')
        if label and not (self.tracks/label/'real80_meta.fso').is_file():
            raise ValueError('Brak trasy '+label)
        if self.ini.read_bytes()!=self.before:
            raise RuntimeError('Ustawienia zmieniły się podczas przygotowania mapy.')
        if label!=self.selected:
            if not (self.home/'initial.ini').exists():
                with (self.home/'initial.ini').open('xb') as backup:
                    backup.write(self.before)
            write(self.ini,CUSTOM.sub(b'custom='+label.encode('ascii'),self.before))
        self.selected = label

    def prune(self):
        # Never act on unregistered directories or any changed package.
        ordered = sorted(self.entries,key=lambda n:self.entries[n]['used'])
        for label in ordered:
            if len(self.entries)<=KEEP:
                break
            if label.lower()==self.selected.lower():
                continue
            folder = self.tracks/label
            if folder.exists():
                if not verified(folder,self.entries[label]):
                    logging.warning('Pozostawiono zmieniony folder %s',label)
                    del self.entries[label]
                    continue
                with tempfile.TemporaryDirectory(dir=self.home) as tmp:
                    folder.rename(Path(tmp)/label)
                logging.info('Zwolniono pakiet %s',label)
            del self.entries[label]
        self.save()

    def prepare(self,file,activate=True,conditions=None):
        import bsrmap
        if file.suffix.lower()!='.bsrmap':
            raise ValueError('Wybierz plik .bsrmap.')
        self.load()
        archive = world_assets.digest(file) if file.stat().st_size<=24*1024**2 else None
        package = bsrmap.read_map(file)
        if archive!=world_assets.digest(file):
            raise ValueError('Mapa została zmieniona.')
        key = signature(self.root,archive,conditions)
        label = None
        for name,entry in list(self.entries.items()):
            if entry['key']==key:
                if verified(self.tracks/name,entry):
                    label = name
                    break
                logging.warning('Pakiet zmieniony lub niekompletny, pomijam %s',name)
                del self.entries[name]
        hit = label is not None
        if not hit:
            from map_builder import build
            label = 'ZZMap_'+uuid4().hex[:16]
            print('Pierwsze przygotowanie lub zmiana danych. Buduję świat i sprawdzam zasoby…',flush=True)
            with tempfile.TemporaryDirectory(dir=self.home) as tmp:
                stage = Path(tmp)/label
                report = build(package,stage,label,key,conditions=conditions)
                entry = dict(key=key,archive=archive,project=report['name'],used=time.time_ns(),
                             report=world_assets.digest(stage/'world.json'))
                if not verified(stage,entry) or signature(self.root,archive,conditions)!=key:
                    raise RuntimeError('Zmiana generatora lub zasobów podczas budowania.')
                self.entries[label] = entry
                self.save()
                stage.rename(self.tracks/label)
        if world_assets.digest(file)!=archive:
            raise RuntimeError('Mapa zmieniła się podczas przygotowania.')
        self.entries[label]['used'] = time.time_ns()
        if activate:
            game_export.check_game_closed()
            if self.selected not in self.entries and not LABEL.fullmatch(self.selected):
                self.state['previous'] = self.selected
            self.save()
            self.switch(label)
        self.prune()
        return label,hit


def choose():
    from PySide6.QtWidgets import QApplication,QFileDialog
    app = QApplication.instance() or QApplication([])
    name,_ = QFileDialog.getOpenFileName(None,'BSR · Wybierz mapę do jazdy',
                                         str(ROOT/'CustomTracks'),'Mapy BSR (*.bsrmap)')
    return Path(name) if name else None


def launch():
    exe = str(ROOT/'Big Scale Racing.exe')
    try:
        subprocess.Popen([exe],cwd=ROOT)
    except OSError as err:
        if err.winerror!=740:
            raise
        logging.info('WinError 740 · proszę Windows o potwierdzenie uruchomienia gry')
        os.startfile(exe,'runas',cwd=str(ROOT))


def main():
    parser = argparse.ArgumentParser(description='BSR · przygotowanie trasy Real80')
    parser.add_argument('map',type=Path,nargs='?')
    parser.add_argument('--conditions',nargs=3,metavar=('SEZON','PORA','POGODA'))
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--play',action='store_true',help='uruchom grę po aktywacji')
    mode.add_argument('--restore',action='store_true',help='wróć do poprzedniego wyboru')
    mode.add_argument('--warm',action='store_true',help='tylko przygotuj, bez zmiany INI')
    args = parser.parse_args()
    cache = Cache(ROOT)
    logging.basicConfig(filename=cache.home/'starter.log',encoding='utf8',level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(message)s')
    if not args.restore:
        file = args.map or choose()
        if not file:
            return
        if args.play and not args.conditions:
            from race_weather import dialog
            args.conditions = dialog()
            if args.conditions is False:
                return
    with cache.lock():
        game_export.check_game_closed()
        if args.restore:
            cache.load()
            if cache.selected not in cache.entries or 'previous' not in cache.state:
                raise RuntimeError('Brak aktywnego wyboru startera do cofnięcia.')
            cache.switch(cache.state['previous'])
            print('Przywrócono',cache.selected or 'Real80')
            logging.info('RESTORE custom=%s',cache.selected)
            return
        start = time.perf_counter()
        print('Sprawdzam mapę i bibliotekę BSR…',flush=True)
        logging.info('Wybór %s',args.conditions or 'według mapy')
        label,hit = cache.prepare(file,not args.warm,args.conditions)
        entry = cache.entries[label]
        elapsed = time.perf_counter()-start
        logging.info('%s project=%s folder=%s key=%s active=%s seconds=%.3f',
                     'HIT' if hit else 'BUILD',entry['project'],label,entry['key'],not args.warm,elapsed)
        print(entry['project'],'·','z pamięci' if hit else 'gotowa',f'· {elapsed:.2f} s · {label}')
        if not args.warm:
            print('Wybierz SINGLE-PLAYER → PRACTICE → Real80. Pozostaw CUSTOM TRACK bez zmian.')
        if args.play:
            try:
                launch()
            except OSError as err:
                logging.exception('Mapa gotowa, błąd startu gry')
                print('Mapa gotowa. Nie uruchomiono gry.',err)
                sys.exit(1)
            logging.info('Przekazano uruchomienie gry do Windows')


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        logging.exception('Nie udało się przygotować mapy')
        print('Błąd:',str(exc) or type(exc).__name__,file=sys.stderr)
        sys.exit(1)
