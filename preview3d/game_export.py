"""Publish checked World V2 packages without editing game settings."""
import argparse
import hashlib
import json
import re
import subprocess
from uuid import uuid4

import scene
import route


def destination(root, project, label, update):
    if (not re.fullmatch('[a-zA-Z0-9_-]{1,24}',label)
            or re.fullmatch('CON|PRN|AUX|NUL|COM[0-9]|LPT[0-9]',label,re.I)):
        raise ValueError('Nazwa toru wymaga 1–24 znaków A–Z, a–z, 0–9, _ lub -.')
    target = root/label
    for p in (root,target):
        if p.is_symlink() or (p.exists() and getattr(p.stat(),'st_file_attributes',0)&1024):
            raise ValueError('Eksport przez dowiązanie jest wyłączony.')
    if update:
        if not (target/'world.json').is_file():
            raise ValueError('Brak metadanych projektu. Wybierz inną nazwę.')
        old = json.loads((target/'world.json').read_bytes())
        if old.get('name')!=project or old.get('installed_as',project)!=label:
            raise ValueError('Ten folder nie jest eksportem tego projektu. Wybierz inną nazwę.')
    elif target.exists():
        raise FileExistsError(target)
    elif root.exists() and sum((d/'real80_meta.fso').is_file() for d in root.iterdir()
                               if re.fullmatch('[a-zA-Z0-9_-]{1,24}',d.name))>=8:
        raise ValueError('Wykorzystano 8 miejsc Custom Track. Zaktualizuj istniejący eksport.')
    return target


def check_game_closed():
    result = subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',
                             "Get-Process -ErrorAction Stop | Where-Object ProcessName -eq 'Big Scale Racing' | Select-Object -ExpandProperty Id"],
                            capture_output=True,check=True,creationflags=subprocess.CREATE_NO_WINDOW)
    if result.stdout.strip():
        raise RuntimeError('Zamknij Big Scale Racing przed eksportem.')


def publish(project,label,update=False):
    import export_world
    import check_game_package
    if not __debug__:
        raise RuntimeError('Wymagana walidacja bez opcji -O.')
    source = next((p for n,p,_ in route.catalogue() if n==project),None)
    if not source:
        raise ValueError('Zapisz projekt trasy V2.')
    def snapshot():
        return [hashlib.sha256(p.read_bytes()).digest() if p.exists() else None
                for p in (source,*route.paths(source,project))]
    root = scene.ROOT/'CustomTracks'
    target = destination(root,project,label,update)
    check_game_closed()
    before = snapshot()
    work = scene.ROOT/'BSR_Diagnostics'/'5o8'/uuid4().hex
    stage = work/'package'
    print('Budowanie świata, kolizji i oświetlenia…',flush=True)
    report = export_world.build(project,stage)
    report['installed_as'] = label
    (stage/'world.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),'utf8')
    print('Sprawdzanie geometrii, tekstur i masek…',flush=True)
    check_game_package.check(stage)
    check_game_closed()
    if snapshot()!=before:
        raise RuntimeError('Projekt zmienił się w czasie eksportu. Ponów eksport.')
    destination(root,project,label,update)
    root.mkdir(exist_ok=True)
    if update:
        target.rename(work/'previous')
    try:
        stage.rename(target)
    except OSError:
        if update:
            (work/'previous').rename(target)
        raise
    print(f'Zainstalowano {label} · {report["length"]:.1f} m · obiekty {report["objects"]}')
    assets = report['assets']
    print(f"Zasoby · {(assets['logical']-assets['saved'])/1048576:.1f} MiB · "
          f"współdzielone pliki {assets['linked']} · osobne kopie awaryjne {assets['fallback']}")
    if report['warnings']:
        print('Uwagi · '+' / '.join(report['warnings'][:4]))
    if update:
        print('Poprzednia wersja · '+str(work/'previous'))
    print('OPTIONS → DISPLAY → CUSTOM TRACK → '+label+' · REAL80')


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('project')
    parser.add_argument('label')
    parser.add_argument('--update',action='store_true')
    args = parser.parse_args()
    publish(args.project,args.label,args.update)
