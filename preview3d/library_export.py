"""Transactional export to the two directories read by the game launcher."""
from pathlib import Path
import sys
import tempfile
import bsrmap as M
from bsrmap import require
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import track_library as L


def entries(root):
    for directory in (root,root/'Library'):
        L.M.plain(directory)
        for file in directory.glob('*.bsrmap'):
            L.M.plain(file)
            try:
                yield L.inspect_map(file)
            except Exception as exc:
                raise ValueError(f'Nie można sprawdzić {file.name} · {exc}') from exc


def destination(root,name,requested=None):
    existing = [e for e in entries(root) if e.project.casefold()==name.casefold()]
    require(len(existing)<=1,'Kilka map o tej nazwie w bibliotece · usuń konflikt przed eksportem.')
    previous = existing[0] if existing else None
    target = previous.file if previous else root/(name+'.bsrmap')
    if requested is not None:
        require(requested.parent in (root,root/'Library'),'Nieprawidłowy katalog')
        require(not previous or previous.file==requested,f'Projekt jest już w bibliotece · {target.name}')
        target = requested
    L.M.plain(target)
    require(previous or not target.exists(),f'Nazwa zajęta przez inny projekt · {target.name}')
    require(not (target.parent==root/'Library' and name in ('Grip_100','Grip_5Q','Grip_Snow','Grip_Wet')
                 and target.stem==name),'To ukryta mapa testowa. Zapisz projekt pod nową nazwą.')
    return target,previous.archive if previous else None


def install(src,details,root,plan,snapshot):
    if root==L.ROOT/'CustomTracks':
        # The racing starter holds this same lock while using the catalogue.
        try:
            with L.M.Cache(L.ROOT/'BSR_Diagnostics/5X2').lock():
                return commit(src,details,root,plan,snapshot)
        except RuntimeError as exc:
            raise ValueError('Zamknij grę lub poczekaj na zakończenie przygotowania poprzedniej mapy.') from exc
    return commit(src,details,root,plan,snapshot)


def commit(src,details,root,plan,snapshot):
    target,prior = plan
    root.mkdir(exist_ok=True)
    require(destination(root,src.parent.name,target)==plan,'Biblioteka zmieniła się od potwierdzenia.')
    target.parent.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp)/target.name
        size = M.export_map(src,staged,details)
        new = L.inspect_map(staged)
        _,parts = M.read_map(staged)
        require(M.checksums({k:v for k,v in parts.items() if k in M.LAYERS})==snapshot,
                'Projekt zmienił się po kontroli. Sprawdź ponownie.')
        for e in entries(root):
            if e.file!=target:
                require(e.uid!=new.uid,f'Identyczna trasa już istnieje · {e.file.name}')
                require(e.title.strip().casefold()!=new.title.strip().casefold(),
                        f'Tytuł zajęty · {e.file.name}. Zmień tytuł.')
        require(destination(root,new.project,target)==plan,'Zmieniono plik docelowy. Ponów eksport.')
        # Keep the old archive available until the real launcher catalogue agrees.
        backup = Path(tmp)/'previous.bin'
        if prior:
            backup.write_bytes(target.read_bytes())
            require(L.digest(backup)==prior,'Zmieniono poprzednią mapę.')
            staged.replace(target)
        else:
            staged.rename(target)  # Windows refuses to overwrite a newly created file
        try:
            catalog,problems = L.catalog(root)
            hits = [e for e in catalog if e.project.casefold()==new.project.casefold() or e.uid==new.uid]
            require(not problems and len(hits)==1 and hits[0].file==target and hits[0].archive==new.archive,
                    'Biblioteka nie potwierdziła jednoznacznego wpisu.')
        except Exception:
            if target.is_file() and L.digest(target)==new.archive:
                if prior:
                    backup.replace(target)
                else:
                    target.unlink()
            raise
        return size
