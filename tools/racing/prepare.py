"""Build a virtual catalogue with up to two native anchors in a separate lab."""
from pathlib import Path
import argparse
import hashlib
import json
import logging
import os
import shutil
import struct
import time
import re
import numpy as np
from PySide6.QtGui import QImage, QPainter, QPen, QPolygonF, QColor
from PySide6.QtCore import Qt, QPointF
import sys
import tempfile

LAB = Path(__file__).resolve().parents[3]/'BSR_Diagnostics/5X2'
sys.path.insert(0, str(LAB.parents[1]/'BSR_ModTools'))
import track_library as L
import bsr_fsp as F

ROOT = L.ROOT
NATIVE = 2
DLL = LAB/'modmenu/target/i686-pc-windows-msvc/release/bamms.dll'
BUILD = '9865cbd9f4f2d21a28ab6c52ef609f302d5911fcdc82e028c0ff9f3ec2d00459'
L.LAB = LAB
L.M.KEEP = 3
GAME = LAB/'Game'
L.GAME = GAME
write = L.M.write
WEATHER = ('sunny','rain','sunset','wet','cloudy')
EXE = 'Big Scale Racing.exe'


def crypt(data):
    return F.xor_transform(data, 0)


def roster(entries):
    if not 1<=len(entries)<=65535:
        raise ValueError('Katalog wymaga 1–65535 projektów')
    names = set()
    rows = []
    for i, entry in enumerate(entries, 1):
        name = entry.project[:15].encode('ascii', 'replace').replace(b'?', b'_').decode()
        name = ''.join(c if ' '<=c<='~' else '_' for c in name)
        if name.lower() in names:
            base = name[:5]
            suffix = 0
            while name.lower() in names:
                name = f'{i:04x}_{suffix:04x}_'+base
                suffix += 1
        names.add(name.lower())
        rows.append(dict(index=8+(i-1)%NATIVE, key=f'zz{i:04x}', name=name, uid=entry.uid,
                         archive=entry.archive))
    return rows


def language(rows):
    raw = crypt((ROOT/'Data/Languages/English.bin').read_bytes())
    if struct.unpack_from('<I', raw)[0] != 531:
        raise ValueError('Nieznany słownik')
    extra = b''.join(b'\xff'*4 + r['key'].encode()+b'\0'+r['name'].encode()+b'\0' for r in rows)
    return crypt(struct.pack('<I', 531+len(rows))+raw[4:]+extra)


def catalog_text(rows):
    return ''.join(f"{r['key']}\t{r['name']}\n" for r in rows).encode('ascii')


def visible_entries(entries, include_tests=False):
    # Keep the four lab fixtures available for regression tests.
    fixtures = {'Grip_100','Grip_5Q','Grip_Snow','Grip_Wet'}
    visible = [e for e in entries if include_tests or
               e.project not in fixtures or e.file != L.MAPS/'Library'/(e.project+'.bsrmap')]
    return visible



def preview(entry):
    # Use just the centreline. No terrain, texture atlas or scenery build.
    scene = L.bsrmap.scene
    raw = L.bsrmap.read_map(entry.file)[1]['layout.json']
    d = json.loads(raw)
    if not 4 <= len(d['ctrl']) <= 500 or not .1 <= d['editor_radius'] <= 500:
        raise ValueError('Nieprawidłowa trasa')
    with tempfile.TemporaryDirectory(dir=LAB) as tmp:
        path = Path(tmp)/'layout.json'
        path.write_bytes(raw)
        layout = scene.road_profile.adapt(scene.v1.Layout.from_json(path),d)
    radii = layout.effective(d['editor_radius']) if hasattr(layout,'effective') else d['editor_radius']
    axis = scene.v2.Fillets(layout,radii)
    if not 0 < axis.length <= 4000 or not 0 < layout.width <= 100:
        raise ValueError('Nieprawidłowe rozmiary')
    points = np.array([axis.pos(float(s)) for s in np.arange(0,axis.length,.25)])
    centre = (points.max(0)+points.min(0))/2
    scale = 445/(np.ptp(points,axis=0).max()+layout.width)
    def xy(p):
        return QPointF(*(256+(centre-p)*scale))
    line = QPolygonF([xy(p) for p in points])
    image = QImage(512,512,QImage.Format_ARGB32)
    image.fill(0)
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.Antialiasing)
        width = max(4.,layout.width*scale*.55)
        for grey,w in ((105,width+3.2),(250,width)):
            painter.setPen(QPen(QColor(grey,grey,grey),w,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            painter.drawPolygon(line)
        painter.setPen(QPen(QColor(10,10,10),2))
        painter.drawLine(xy(axis.offset(0,layout.width/2)),xy(axis.offset(0,-layout.width/2)))
    finally:
        painter.end()
    top = np.frombuffer(image.constBits(),dtype=np.uint8).reshape((-1,4)).copy()
    shadow = np.zeros_like(top)
    shadow[:,3] = top[:,3]//2
    return {'top':top,'shadow':shadow}


def encode(pixels,fmt):
    if fmt==11:
        raw = pixels.view('<u4').ravel()
    elif fmt==5:
        c = pixels.astype(np.uint16)>>4
        raw = (c[:,3]<<12)|(c[:,2]<<8)|(c[:,1]<<4)|c[:,0]
    else:
        raise ValueError('Format podglądu')
    # Split long runs in the same 128-pixel packets as the native FSP.
    cuts = np.flatnonzero(raw[1:]!=raw[:-1])+1
    bounds = np.r_[0,cuts,len(raw)]
    out = bytearray()
    for i,j in zip(bounds[:-1].tolist(),bounds[1:].tolist()):
        px = raw[i].tobytes()
        while i<j:
            n = min(j-i,128)
            out.append(127+n)
            out.extend(px)
            i += n
    blob = crypt(bytes(out))
    return struct.pack('<5I',512,512,fmt,1,len(blob))+blob


def files_for(entry,row):
    key = row['key']
    stem = 'menu'+key[2:]
    scene = (ROOT/'Data/Tracks/menutrack_real80.fso').read_bytes()
    prefix = 'menutrack' if int(key[2:],16)<=NATIVE else 'vpreview'
    result = {f'Tracks/{prefix}_{key}.fso':scene.replace(b'menureal',stem.encode())}
    for suffix,pixels in preview(entry).items():
        for q,fmt in [('Maps_low',5),('Maps_high',11)]:
            result[f'{q}/{key}/{stem}{suffix}.fsp'] = encode(pixels,fmt)
    return result


def sync_previews(data,entries,rows):
    state = data.parent/'previews.json'
    old = json.loads(state.read_bytes()) if state.exists() else {}
    new = {}
    misses = 0
    for entry,row in zip(entries,rows):
        k = row['key']
        info = old.get(k,{})
        if info.get('sha')==entry.archive and all(
                (data/f).is_file() and L.digest(data/f)==h for f,h in info['files'].items()):
            new[k]=info
            continue
        files = files_for(entry,row)
        for rel,blob in files.items():
            dest = data/rel
            dest.parent.mkdir(parents=True,exist_ok=True)
            write(dest,blob)
        new[k]=dict(sha=entry.archive,files={f:hashlib.sha256(v).hexdigest() for f,v in files.items()})
        misses += 1
    for k in old.keys()-new.keys():
        if not re.fullmatch('zz[0-9a-f]{4}',k):
            raise ValueError('Klucz')
        for rel,digest in old[k]['files'].items():
            if rel not in {f'Tracks/menutrack_{k}.fso',f'Tracks/vpreview_{k}.fso'} and rel not in {
                f'Maps_{q}/{k}/menu{k[2:]}{s}.fsp' for q in ('high','low') for s in ('top','shadow')}:
                raise ValueError(rel)
            p = data/rel
            if p.is_file() and L.digest(p)==digest:
                p.unlink()
    write(state,json.dumps(new).encode())
    return misses

DATA = GAME/'Data'
JOBS = GAME/'Jobs'


def initialize():
    if not GAME.exists():
        raise FileNotFoundError(GAME)
    for p in (GAME,DATA,JOBS,DATA/'Tracks',DATA/'Maps_high',DATA/'Maps_low'):
        L.M.plain(p)
    if (GAME/'e4.lab').read_text()!='5S4E4' or L.digest(GAME/'bamms.dll')!=BUILD:
        raise ValueError('Nieznana kopia E4')
    for rel in (EXE,'bamms_orig.dll','Data/Tracks/real80.bin',
                'Data/Tracks/real80_meta.fso','Data/Tracks/menutrack_real80.fso'):
        if L.digest(GAME/rel)!=L.digest(ROOT/rel):
            raise ValueError('Niezgodny plik '+rel)


def bin_data(raw,row):
    key = row['key'].encode()
    data = crypt(raw)
    if len(data)!=6900 or data[:4]!=bytes(4):
        raise ValueError('BIN')
    return crypt(struct.pack('<I',row['index'])+data[4:].replace(b'minimap_real80_',b'minimap_'+key+b'_'))


def anchor(row):
    # Registration reads just the BIN and weather table before the GO event.
    k = row['key']
    src = ROOT/'Data/Tracks'
    tracks = DATA/'Tracks'
    write(tracks/(k+'.bin'),bin_data((src/'real80.bin').read_bytes(),row))
    for w in WEATHER:
        write(tracks/f'{k}_weather_{w}.bin',(src/f'real80_weather_{w}.bin').read_bytes())


def package(stage,source,row):
    # Only generated names are published. Menu thumbnails stay resident.
    k = row['key']
    tracks = stage/'Tracks'
    private = tracks/k
    private.mkdir(parents=True)
    for p in source.iterdir():
        if not p.is_file():
            continue
        if p.name.startswith(('world_','bamms_')):
            shutil.copyfile(p,private/p.name)
        elif p.name.startswith('real80'):
            blob = p.read_bytes()
            if p.name=='real80.bin':
                blob = bin_data(blob,row)
            if p.suffix=='.fso':
                blob = re.sub(rb'(?i)(?<=\\)real80(?=\\)',k.encode(),blob)
            (tracks/p.name.replace('real80',k)).write_bytes(blob)
    shutil.copyfile(ROOT/'Data/Tracks/real80_cams.bin',tracks/f'{k}_cams.bin')
    for i,w in enumerate(WEATHER):
        dest = tracks/f'{k}_weather_{w}.bin'
        if not dest.exists():
            shutil.copyfile(ROOT/f'Data/Tracks/real80_weather_{w}.bin',dest)
        if struct.unpack_from('<I',crypt(dest.read_bytes()),4)[0]!=i:
            raise ValueError(w)
    for q in ('Maps_high','Maps_low'):
        out = stage/q/k
        out.mkdir(parents=True)
        for folder in (ROOT/'Data'/q/'real80',source/q/'real80'):
            for p in folder.iterdir():
                if p.is_file() and not p.name.lower().startswith('menureal'):
                    shutil.copyfile(p,out/p.name.replace('minimap_real80_',f'minimap_{k}_'))
        shutil.copyfile(ROOT/'Data'/q/'baanbreker/do_domereplace.fsp',out/'do_domereplace.fsp')
        for size in 'SML':
            if not (out/f'minimap_{k}_{size}.fsp').is_file():
                raise ValueError('Brak minimapy')
    for p in (ROOT/'Data').rglob('class_AI_real80.bin'):
        dest = stage/p.relative_to(ROOT/'Data').parent/f'class_AI_{k}.bin'
        dest.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(p,dest)
    for suffix in ('_meta.fso','_meta_rev.fso','_high.fso','_low.fso','_mid.fso',
                   '_high.fst','_low.fst','_mid.fst','.bin'):
        if not (tracks/(k+suffix)).is_file():
            raise ValueError(suffix)
    if not any((private/f'world_{kind}.bin').is_file() for kind in ('fx','grip')):
        raise ValueError('Brak danych nawierzchni')


def checked(k,rel):
    path = DATA/rel
    if not re.fullmatch('zz[0-9a-f]{4}',k) or not re.fullmatch(
            rf'(?:Tracks/{k}(?:[_.][\w.]+|/[\w.]+)|Maps_(?:high|low)/{k}/[^/\\:]+|'
            rf'(?:AI_Presets/[\w -]+/)?class_AI_{k}\.bin)',rel):
        raise ValueError('Poza katalogiem zasobów '+rel)
    if not path.resolve().is_relative_to(DATA.resolve()):
        raise ValueError(rel)
    for parent in (path,*path.parents):
        if parent==DATA:
            break
        L.M.plain(parent)
    return path


def discard(k,info):
    # Delete only unchanged output listed by this lab. Do not remove saves.
    (JOBS/(k+'.ready')).unlink(missing_ok=True)
    for rel,digest in info['files'].items():
        p = checked(k,rel)
        if p.exists():
            if L.digest(p)!=digest:
                raise ValueError('Zmieniony plik E4 '+str(p))
            p.unlink()
    (JOBS/(k+'.json')).unlink(missing_ok=True)
    logging.info('EVICT %s',k)


def setup(entries,rows):
    initialize()
    (JOBS/'request').write_bytes(b'')
    expected = {r['key']:r for r in rows}
    for path in JOBS.glob('zz*.ready'):
        if not path.with_suffix('.json').is_file():
            path.unlink()
    for path in JOBS.glob('zz*.error'):
        path.unlink()
    for path in JOBS.glob('zz*.json'):
        info = json.loads(path.read_bytes())
        k = path.stem
        if (info.get('complete') and info['row']==expected.get(k) and
                all(checked(k,f).is_file() and L.digest(DATA/f)==h for f,h in info['files'].items())):
            marker = JOBS/(k+'.ready')
            if not marker.exists():
                write(marker,b'OK')
        else:
            discard(k,info)
    misses = sync_previews(DATA,entries,rows)
    for r in rows[:NATIVE]:
        if not (JOBS/(r['key']+'.ready')).exists():
            anchor(r)
    write(DATA/'Languages/English.bin',language(rows[:NATIVE]))
    write(GAME/'library.tsv',catalog_text(rows))
    write(GAME/'roster.json',json.dumps(rows,indent=2).encode())
    before = L.TRACKS
    try:
        L.TRACKS = before[:8]+tuple(r['key'] for r in rows[:NATIVE])
        L.check_order(DATA/'Tracks')
    finally:
        L.TRACKS = before
    write(LAB/'active.json',json.dumps(dict(game=str(GAME),tracks=rows),indent=2).encode())
    logging.info('CATALOG count=%d previews_new=%d',len(rows),misses)
    print(f'Trasy: {len(rows)}, nowe podglądy: {misses}',flush=True)


def publish(cache,entry,row):
    k = row['key']
    ready = JOBS/(k+'.ready')
    record = JOBS/(k+'.json')
    if ready.is_file():
        return
    if record.is_file():
        discard(k,json.loads(record.read_bytes()))
    source,hit = L.warm(cache,entry)
    with tempfile.TemporaryDirectory(dir=LAB) as tmp:
        stage = Path(tmp)
        package(stage,source,row)
        files = {f.relative_to(stage).as_posix():L.digest(f) for f in stage.rglob('*') if f.is_file()}
        for rel in files:
            checked(k,rel)
        # No race can start on this key until the final ready marker.
        info = dict(row=row,files=files,complete=False)
        write(record,json.dumps(info).encode())
        for rel in files:
            dst = DATA/rel
            dst.parent.mkdir(parents=True,exist_ok=True)
            os.replace(stage/rel,dst)
        others = sorted(JOBS.glob('zz*.ready'),key=lambda p:p.stat().st_mtime_ns)
        while len(others)>=L.M.KEEP:
            old = others.pop(0).stem
            previous = json.loads((JOBS/(old+'.json')).read_bytes())
            discard(old,previous)
            if int(old[2:],16)<=NATIVE:
                anchor(previous['row'])
        info['complete']=True
        write(record,json.dumps(info).encode())
        write(ready,b'OK')
    logging.info('READY %s %s source_hit=%s',k,entry.project,hit)


def serve_one(cache,choices):
    request = JOBS/'request'
    try:
        raw = request.read_bytes()
    except PermissionError:
        return
    if len(raw)!=6:
        return
    try:
        request.write_bytes(b'')
    except PermissionError:
        return
    k = raw.decode('ascii','ignore')
    if k not in choices:
        logging.warning('Ignored unknown request %r',raw)
        return
    entry,row = choices[k]
    error = JOBS/(k+'.error')
    error.unlink(missing_ok=True)
    t = time.perf_counter()
    print('Przygotowuję',entry.project,flush=True)
    try:
        publish(cache,entry,row)
        logging.info('TIME %s %.2fs',k,time.perf_counter()-t)
        print('Gotowe. Naciśnij GO! ponownie.',flush=True)
    except Exception as exc:
        logging.exception('ERROR %s',k)
        write(error,b'ERROR')
        print('Błąd przygotowania',entry.project,exc,flush=True)


def run_game(cache,choices):
    # The compiler stays in the starter, never in the graphics thread.
    import ctypes as ct
    from ctypes import wintypes as w

    class ShellInfo(ct.Structure):
        _fields_ = [('size',w.DWORD),('flags',w.ULONG),('window',w.HWND),
                    ('verb',w.LPCWSTR),('file',w.LPCWSTR),('params',w.LPCWSTR),
                    ('cwd',w.LPCWSTR),('show',ct.c_int),('instance',w.HINSTANCE),
                    ('idlist',ct.c_void_p),('cls',w.LPCWSTR),('clskey',w.HKEY),
                    ('hotkey',w.DWORD),('icon',w.HANDLE),('process',w.HANDLE)]

    shell = ct.WinDLL('shell32',use_last_error=True)
    kernel = ct.WinDLL('kernel32',use_last_error=True)
    launch = shell.ShellExecuteExW
    launch.argtypes = [ct.POINTER(ShellInfo)]
    launch.restype = w.BOOL
    wait = kernel.WaitForSingleObject
    wait.argtypes = [w.HANDLE,w.DWORD]
    wait.restype = w.DWORD
    kernel.CloseHandle.argtypes = [w.HANDLE]
    info = ShellInfo(size=ct.sizeof(ShellInfo),flags=0x40|0x100,verb='open',
                     file=str(GAME/EXE),cwd=str(GAME),show=1)
    if not launch(ct.byref(info)) or not info.process:
        raise ct.WinError(ct.get_last_error())
    print('Nie zamykaj startera podczas gry. Po BUILDING... ponownie naciśnij GO!',flush=True)
    logging.info('START worker')
    try:
        while True:
            result = wait(info.process,150)
            if result==0:
                kernel.GetProcessId.argtypes = [w.HANDLE]
                kernel.GetProcessId.restype = w.DWORD
                code = w.DWORD()
                exit_code = kernel.GetExitCodeProcess
                exit_code.argtypes = [w.HANDLE,ct.POINTER(w.DWORD)]
                exit_code.restype = w.BOOL
                if exit_code(info.process,ct.byref(code)):
                    logging.info('GAME EXIT pid=%d code=0x%08X',kernel.GetProcessId(info.process),code.value)
                else:
                    logging.warning('GAME EXIT unknown Win32=%d',ct.get_last_error())
                break
            if result!=258:
                raise ct.WinError(ct.get_last_error())
            serve_one(cache,choices)
        # Some Windows launchers hand off to another instance of the same EXE.
        time.sleep(1)
        while True:
            try:
                L.M.game_export.check_game_closed()
                break
            except RuntimeError:
                for _ in range(20):
                    serve_one(cache,choices)
                    time.sleep(.15)
    finally:
        kernel.CloseHandle(info.process)
        logging.info('STOP worker')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--play',action='store_true')
    parser.add_argument('--tests',action='store_true')
    args=parser.parse_args()
    logging.basicConfig(filename=LAB/'library.log',level=logging.INFO,
                        format='%(asctime)s %(message)s')
    if L.digest(DLL)!=BUILD or L.digest(ROOT/EXE)!='97eacacb88f12d6cd88d827ebe626087b1b9d45eee20529103cdd89f2ed9f118':
        raise ValueError('Niezgodna wersja DLL lub BSR 1.11 B')
    cache=L.cache()
    with cache.lock():
        L.M.game_export.check_game_closed()
        entries,issues=L.catalog()
        for path,error in issues:
            print(path.name,error)
        entries=visible_entries(entries,args.tests)
        rows=roster(entries)
        setup(entries,rows)
        if args.play:
            run_game(cache,{r['key']:(e,r) for e,r in zip(entries,rows)})
