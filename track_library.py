"""5S.4D. A catalog of projects, one independent native slot, offline swaps only."""
from dataclasses import dataclass
from pathlib import Path
import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
from uuid import uuid4

TOOLS = Path(__file__).resolve().parent
sys.path.insert(0,str(TOOLS/'preview3d'))
import map_cache as M
import bsrmap
from world_assets import digest

ROOT = TOOLS.parent
TRACK_TYPES = os.environ.get('BSR_LIBRARY_LAB')=='5S4E1'
LAB = ROOT/'BSR_Diagnostics'/('5S4E1' if TRACK_TYPES else '5S4D')
GAME = LAB/'Game'
MAPS = ROOT/'CustomTracks'
SAVES = LAB/'Profiles'
ACTIVE = LAB/'active.json'
PENDING = LAB/'switch.json'
SLOT = 'zzov01'  # same key as the tested 5S.4C DLL
TRACKS = ('real80','velodrome','de_sluis','mach','baanbreker','evmc','kzs','zwolle',SLOT)


@dataclass(frozen=True)
class Project:
    file: Path
    uid: str
    title: str
    project: str
    version: str
    author: str
    archive: str
    winter: bool


def inspect_map(path):
    M.plain(path)
    if path.stat().st_size>24*1024**2:
        raise ValueError('Za duże archiwum')
    archive=digest(path)
    manifest,parts = bsrmap.read_map(path)
    if digest(path)!=archive:
        raise ValueError('Mapa uległa zmianie podczas odczytu')
    # Ignore ZIP metadata, preview, filename and display-only edits. A different
    # driving layout or ruleset must never silently inherit an earlier best.
    h = hashlib.sha256(b'bsr-library-v1')
    for name in bsrmap.LAYERS:
        h.update(name.encode())
        if name in parts:
            obj = bsrmap.decode(parts[name])
            h.update(json.dumps(obj,sort_keys=True,allow_nan=False).encode())
    info = manifest['info']
    env = json.loads(parts.get('environment.json',b'{}')).get('settings',{})
    return Project(path,h.hexdigest(),info['title'],manifest['project'],
                   info['version'],info['author'],archive,
                   env.get('theme')=='Zima' or env.get('season')=='Zima')


def catalog(folder=MAPS):
    found,problems = {},[]
    for directory in (folder,folder/'Library'):
        M.plain(directory)
        for file in sorted(directory.glob('*.bsrmap')):
            try:
                entry=inspect_map(file)
                if entry.uid in found:
                    problems.append((file,'Kopia '+found[entry.uid].file.name))
                else:
                    found[entry.uid]=entry
            except Exception as exc:
                problems.append((file,str(exc) or type(exc).__name__))
    return sorted(found.values(),key=lambda e:(e.title.casefold(),e.uid)),problems


def cache():
    LAB.mkdir(parents=True,exist_ok=True)
    M.plain(LAB)
    c=M.Cache(LAB)
    # Only dependencies are read from the installation. Cache, LRU index
    # and inert INI are private. Never call switch() on the game installation.
    c.root=ROOT
    if not c.ini.exists():
        M.write(c.ini,b'custom=\r\n')
    return c


def warm(c,entry):
    if digest(entry.file)!=entry.archive:
        raise ValueError('Mapa uległa zmianie. Odśwież listę.')
    conditions=('Zima','Dzień','Umiarkowany śnieg') if entry.winter else None
    label,hit=c.prepare(entry.file,activate=False,conditions=conditions)
    if c.entries[label]['archive']!=entry.archive:
        raise RuntimeError('Plik mapy zmieniono podczas kompilacji.')
    logging.info('%s %s %s %s','HIT' if hit else 'MISS',entry.project,entry.uid,label)
    return c.tracks/label,hit


def initialize():
    dll=LAB.parent/'5S4C/Game/bamms.dll'
    expected='2f55fd6a56b956dd4e3544fd40d213e9678e38a4033dba60d8bb6a0a68cd046f'
    if TRACK_TYPES:
        dll=LAB/'modmenu/target/i686-pc-windows-msvc/release/bamms.dll'
        expected='bfe02d48142d543376ecb572a9fb8fcfeae794b74dd75587b3ee70c175b28b05'
    if GAME.exists():
        if not (GAME/'library-v1').is_file():
            raise RuntimeError('Nieznany katalog gry. Nie zmieniono plików.')
        if TRACK_TYPES and digest(GAME/'bamms.dll')!=expected:
            raise RuntimeError('Nieoczekiwana wersja DLL menu 5S.4E.1.')
        return
    if digest(dll)!=expected:
        raise ValueError('Brak właściwej DLL laboratorium.')
    with tempfile.TemporaryDirectory(dir=LAB) as tmp:
        stage=Path(tmp)/'Game'
        stage.mkdir()
        for p in ROOT.iterdir():
            if p.name in ('Big Scale Racing.exe','dgVoodoo.conf') or (p.suffix.lower()=='.dll' and p.name.lower()!='bamms.dll'):
                shutil.copyfile(p,stage/p.name)
        shutil.copyfile(dll,stage/dll.name)
        if TRACK_TYPES:
            for name in ('bsr_debug.log','bsr_watchdog.log','bsrlog.txt','bsr_modmenu.log'):
                (stage/name).touch()
        def exclude(folder,names):
            return {'Tracks','Players','Times'} if Path(folder)==ROOT/'Data' else set()
        data=stage/'Data'
        shutil.copytree(ROOT/'Data',data,ignore=exclude,copy_function=shutil.copyfile)
        for src in list(data.rglob('class_AI_real80.bin')):
            shutil.copyfile(src,src.with_name('class_AI_'+SLOT+'.bin'))
        # New projects always start from the same independent snapshot.
        seed=stage/'Seed'
        for name in ('Players','Times'):
            shutil.copytree(ROOT/'Data'/name,seed/'Data'/name,copy_function=shutil.copyfile)
        shutil.copyfile(ROOT/'Config.ini',seed/'Config.ini')
        blank,n=M.CUSTOM.subn(b'custom=',(ROOT/'bsr_mod.ini').read_bytes())
        if n!=1:
            raise ValueError('Niepoprawny bsr_mod.ini')
        (seed/'bsr_mod.ini').write_bytes(blank)
        (stage/'library-v1').write_text('5S.4D','ascii')
        stage.rename(GAME)


def preview(entry,source):
    import export_world as E
    import bsr_minimap as MM
    import numpy as np
    raw=bsrmap.read_map(entry.file)[1]['layout.json']
    with tempfile.TemporaryDirectory(dir=LAB) as tmp:
        layout=Path(tmp)/'layout.json'
        layout.write_bytes(raw)
        d=json.loads(raw)
        axis=E.scene.load(layout,2,d['editor_radius']).axis
    if abs(axis.length-json.loads((source/'world.json').read_bytes())['length'])>.01:
        raise ValueError('Niezgodność osi trasy i pakietu.')
    points=[axis.pos(float(s)) for s in np.arange(0,axis.length,.25)]
    a=np.array(points)
    x,y=(a.max(0)+a.min(0))/2
    width=d.get('width',3.75)
    scale=445/(np.ptp(a,axis=0).max()+width)
    spec=MM.MapSpec('menu',512,512,scale,257+scale*x,258+scale*y)
    half=width/2
    pixels=MM.render(spec,points,width,(axis.offset(0,half),axis.offset(0,-half)))
    top=np.frombuffer(pixels,dtype=np.uint8).reshape((512,512,4))
    shadow=np.zeros_like(top)
    shadow[:,:,3]=top[:,:,3]//2
    return {'top':pixels,'shadow':shadow.tobytes()}


def build_slot(stage,entry,source):
    import bsr_fsp as F
    import bsr_minimap as MM
    import struct
    crypt=lambda x:F.xor_transform(x,0)
    images=preview(entry,source)
    data=stage/'Data'
    tracks=data/'Tracks'
    shutil.copytree(ROOT/'Data/Tracks',tracks,copy_function=shutil.copyfile)
    if any(tracks.glob('zzov01*')) or (tracks/'menutrack_zzov01.fso').exists():
        raise ValueError('Miejsce testowe jest już zajęte.')
    for p in source.iterdir():
        if not p.is_file() or p.name=='world.json':
            continue
        dest=tracks/p.name.replace('real80',SLOT)
        if dest.exists():
            raise ValueError('Konflikt z plikiem '+dest.name)
        blob=p.read_bytes()
        if p.name=='real80.bin':
            raw=crypt(blob)
            if raw[:4]!=bytes(4) or len(raw)!=6900:
                raise ValueError('Nieznany format BIN')
            blob=crypt(struct.pack('<I',8)+raw[4:].replace(b'minimap_real80_',b'minimap_zzov01_'))
        elif p.suffix=='.fso':
            blob=re.sub(rb'(?i)(?<=\\)real80(?=\\)',b'zzov01',blob)
        dest.write_bytes(blob)
    shutil.copyfile(tracks/'real80_cams.bin',tracks/'zzov01_cams.bin')
    for i,slot in enumerate(('sunny','rain','sunset','wet','cloudy')):
        out=tracks/f'zzov01_weather_{slot}.bin'
        if not out.exists():
            shutil.copyfile(tracks/f'real80_weather_{slot}.bin',out)
        if struct.unpack_from('<I',crypt(out.read_bytes()),4)[0]!=i:
            raise ValueError('Błędna tabela pogody '+slot)
    for quality in ('Maps_high','Maps_low'):
        dst=data/quality/SLOT
        dst.mkdir(parents=True)
        for folder in (GAME/'Data'/quality/'real80',source/quality/'real80'):
            for p in folder.iterdir():
                if p.is_file() and not p.name.lower().startswith('menureal'):
                    shutil.copyfile(p,dst/p.name.replace('minimap_real80_', 'minimap_zzov01_'))
        shutil.copyfile(GAME/'Data'/quality/'baanbreker/do_domereplace.fsp',dst/'do_domereplace.fsp')
        for label,rgba in images.items():
            ref=GAME/'Data'/quality/'real80'/('menureal'+label+'.fsp')
            w,h,fmt,flags,_=struct.unpack_from('<5I',ref.read_bytes())
            if (w,h)!=(512,512):
                raise ValueError('Format podglądu')
            (dst/('menuov01'+label+'.fsp')).write_bytes(MM.encode_fsp(w,h,fmt,flags,rgba))
    # Keep the native name short and printable even with a Unicode library title.
    lang=data/'Languages/English.bin'
    lang.parent.mkdir()
    original=crypt((ROOT/'Data/Languages/English.bin').read_bytes())
    n,=struct.unpack_from('<I',original)
    if n!=531 or b'zzov01' in original:
        raise ValueError('Nieznana wersja słownika gry')
    name=entry.project[:15].encode('ascii','replace').replace(b'?',b'_')
    lang.write_bytes(crypt(struct.pack('<I',n+1)+original[4:]+b'\xff'*4+b'zzov01\0'+name+b'\0'))
    menu=(tracks/'menutrack_real80.fso').read_bytes()
    if menu.count(b'menureal')!=2:
        raise ValueError('Nieznany format podglądu')
    (tracks/'menutrack_zzov01.fso').write_bytes(menu.replace(b'menureal',b'menuov01'))
    check_order(tracks)


def check_order(tracks):
    import bsr_fsp as F
    slots={}
    extra=6
    for p in tracks.glob('menutrack_*.fso'):
        k=p.stem[10:]
        idx=int.from_bytes(F.xor_transform((tracks/(k+'.bin')).read_bytes(),0)[:4],'little')
        if idx>=6:
            idx=extra
            extra+=1
        if idx in slots:
            raise ValueError('Powtórzony numer trasy')
        slots[idx]=k.lower()
    if slots!=dict(enumerate(TRACKS)):
        raise ValueError(f'Nieoczekiwana kolejność tras {slots}')


PERSONAL=('Data/Players','Data/Times','Config.ini','bsr_mod.ini')
RESOURCES=('Data/Tracks','Data/Maps_high/zzov01','Data/Maps_low/zzov01',
           'Data/Languages/English.bin')
PARTS=RESOURCES+PERSONAL
TX=LAB/'Transaction'


def snapshot_files(folder):
    for rel in PERSONAL:
        path=folder/rel
        M.plain(path)
        if path.is_dir():
            for child in sorted(path.rglob('*')):
                M.plain(child)
                if child.is_file():
                    yield child
        elif path.is_file():
            yield path
        else:
            raise FileNotFoundError(path)


def copy_personal(src,dst):
    for name in ('Players','Times'):
        (dst/'Data'/name).mkdir(parents=True,exist_ok=True)
    for f in snapshot_files(src):
        copy=dst/f.relative_to(src)
        copy.parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(f,copy)


def state_hash(folder):
    h=hashlib.sha256()
    for f in snapshot_files(folder):
        h.update(f.relative_to(folder).as_posix().encode()+b'\0'+bytes.fromhex(digest(f)))
    return h.hexdigest()


def resource_hash(folder):
    h=hashlib.sha256()
    for rel in RESOURCES:
        p=folder/rel
        M.plain(p)
        for f in (sorted(p.rglob('*')) if p.is_dir() else [p]):
            M.plain(f)
            if f.is_file():
                h.update(f.relative_to(folder).as_posix().encode()+b'\0'+bytes.fromhex(digest(f)))
    return h.hexdigest()


def profile_dir(uid):
    if not re.fullmatch('[a-f0-9]{64}',uid):
        raise ValueError('Błędny identyfikator mapy')
    folder=SAVES/uid
    M.plain(SAVES)
    M.plain(folder)
    return folder


def save_profile(uid):
    folder=profile_dir(uid)
    folder.mkdir(parents=True,exist_ok=True)
    stamp=state_hash(GAME)
    target=folder/stamp
    M.plain(target)
    if not target.exists():
        with tempfile.TemporaryDirectory(dir=folder) as tmp:
            stage=Path(tmp)/'snapshot'
            copy_personal(GAME,stage)
            if state_hash(stage)!=stamp:
                raise RuntimeError('Zapisy zmieniły się podczas kopiowania')
            stage.rename(target)
    if state_hash(target)!=stamp:
        raise ValueError('Uszkodzona kopia profilu')
    M.write(folder/'latest',stamp.encode())


def restore_profile(uid,stage):
    folder=profile_dir(uid)
    if (folder/'latest').exists():
        stamp=(folder/'latest').read_text('ascii')
        if not re.fullmatch('[a-f0-9]{64}',stamp) or state_hash(folder/stamp)!=stamp:
            raise ValueError('Nieprawidłowa kopia profilu')
        src=folder/stamp
    else:
        src=GAME/'Seed'
    copy_personal(src,stage)


def current():
    return json.loads(ACTIVE.read_bytes()) if ACTIVE.exists() else {}


def recover():
    # active.json is the commit point. If interrupted earlier, undo the
    # renames in reverse order. No user save is removed to perform a swap.
    if PENDING.exists():
        tx=json.loads(PENDING.read_bytes())
        if current().get('commit')!=tx['commit']:
            logging.warning('Wycofanie transakcji %s',tx['commit'])
            for rel in reversed(PARTS):
                live,old,new=GAME/rel,TX/'old'/rel,TX/'new'/rel
                if not new.exists() and live.exists() and (old.exists() or rel not in tx['existed']):
                    live.rename(new)
                if old.exists():
                    old.rename(live)
        PENDING.unlink()
    if TX.exists():
        M.plain(TX)
        if not (TX/'managed-5S4D').is_file():
            raise RuntimeError('Nieznany katalog transakcji')
        with tempfile.TemporaryDirectory(dir=LAB) as tmp:
            TX.rename(Path(tmp)/'finished')


def publish(stage,entry,label):
    old=current()
    if old:
        save_profile(old['uid'])
    restore_profile(entry.uid,stage)
    expected_profile=state_hash(stage)
    commit=uuid4().hex
    details=dict(uid=entry.uid,archive=entry.archive,project=entry.project,
                 title=entry.title,commit=commit,cache=label,resources=resource_hash(stage))
    existed=[rel for rel in PARTS if (GAME/rel).exists()]
    for rel in PARTS:
        M.plain(GAME/rel)
        M.plain((GAME/rel).parent)
        if not (stage/rel).exists():
            raise FileNotFoundError(stage/rel)
    TX.mkdir()
    (TX/'managed-5S4D').touch()
    stage.rename(TX/'new')
    M.write(PENDING,json.dumps(dict(commit=commit,existed=existed)).encode())
    try:
        for rel in PARTS:
            live=GAME/rel
            if rel in existed:
                backup=TX/'old'/rel
                backup.parent.mkdir(parents=True,exist_ok=True)
                live.rename(backup)
            (TX/'new'/rel).rename(live)
        check_order(GAME/'Data/Tracks')
        if state_hash(GAME)!=expected_profile:
            raise RuntimeError('Niezgodny profil po przełączeniu')
        M.write(ACTIVE,json.dumps(details,ensure_ascii=False,indent=2).encode())
    finally:
        recover()
    logging.info('ACTIVE %s %s slot=8 %s',entry.project,entry.uid,commit)


def activate(c,entry):
    M.game_export.check_game_closed()
    initialize()
    recover()
    source,hit=warm(c,entry)
    active=current()
    if (hit and active.get('uid')==entry.uid and active.get('archive')==entry.archive
            and active.get('cache')==source.name and active.get('resources')
            and active['resources']==resource_hash(GAME)):
        check_order(GAME/'Data/Tracks')
        M.game_export.check_game_closed()
        logging.info('REUSE %s slot=8',entry.project)
        return True
    with tempfile.TemporaryDirectory(dir=LAB) as tmp:
        stage=Path(tmp)/'stage'
        build_slot(stage,entry,source)
        if digest(entry.file)!=entry.archive:
            raise ValueError('Mapa została zmieniona')
        M.game_export.check_game_closed()
        publish(stage,entry,source.name)
    return hit


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--play',action='store_true')
    parser.add_argument('--id')
    parser.add_argument('--archive')
    args=parser.parse_args()
    c=cache()
    logging.basicConfig(filename=LAB/'library.log',encoding='utf8',level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(message)s')
    entries,issues=catalog()
    for path,error in issues:
        logging.warning('%s %s',path,error)
    if not args.id and not args.play:
        for item in entries:
            print(item.uid,item.title)
        return
    entry=next((x for x in entries if x.uid==args.id),None)
    if not entry or (args.archive and args.archive!=entry.archive):
        raise ValueError('Wybrana mapa zniknęła lub została zmieniona. Odśwież listę.')
    with c.lock():
        logging.info('REQUEST %s %s %s',entry.file.name,entry.project,entry.uid)
        hit=activate(c,entry)
        print('HIT' if hit else 'MISS',entry.project,flush=True)
        if args.play:
            exe=str(GAME/'Big Scale Racing.exe')
            try:
                subprocess.Popen([exe],cwd=GAME,stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            except OSError as err:
                if err.winerror!=740:
                    raise
                os.startfile(exe,'runas',cwd=str(GAME))


if __name__=='__main__':
    try:
        main()
    except Exception as exc:
        logging.exception('Nie udało się przygotować jazdy')
        print(str(exc) or type(exc).__name__,file=sys.stderr)
        sys.exit(1)
