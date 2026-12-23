"""5T.3 private BSR lab. No --play means offline preparation only."""
from pathlib import Path
import logging, sys, json, os, time, argparse, tempfile, re
from unittest.mock import patch
from contextlib import closing
import prepare as P
LAB=P.LAB
import store as S
L=P.L
clock=time.perf_counter
MiB=1024**2

def configure(folder):
    P.LAB=L.LAB=folder
    P.GAME=L.GAME=folder/'Game'
    P.DATA=P.GAME/'Data'
    P.JOBS=P.GAME/'Jobs'

def checked_batch():
    # Keep E4's namespace policy. Validate shared ancestors once per offline batch.
    parents=set()
    def checked(k,rel):
        if not re.fullmatch('zz[0-9a-f]{4}',k) or not re.fullmatch(
                rf'(?:Tracks/{k}(?:[_.][\w.]+|/[\w.]+)|Maps_(?:high|low)/{k}/[^/\\:]+|'
                rf'(?:AI_Presets/[\w -]+/)?class_AI_{k}\.bin)',rel):
            raise ValueError(rel)
        if any(s in ('.','..') or s.endswith((' ','.')) for s in rel.split('/')):
            raise ValueError(rel)
        path=P.DATA/rel
        if path.parent not in parents:
            if not path.parent.resolve().is_relative_to(P.DATA.resolve()):
                raise ValueError(rel)
            for parent in path.parents:
                L.M.plain(parent)
                if parent==P.DATA:break
            parents.add(path.parent)
        L.M.plain(path)
        return path
    return checked

def stable(entries,previous):
    # Rust expects contiguous keys. Keep surviving positions where possible.
    rank={r['uid']:i for i,r in enumerate(previous)}
    slots=[None]*len(entries)
    tail=[]
    for e in entries:
        i=rank.get(e.uid,len(entries))
        if i<len(entries):slots[i]=e
        else:tail.append(e)
    fill=iter(tail)
    return [x or next(fill) for x in slots]

def prepare_source(db,e,row,tmp):
    key=row['world']
    if L.digest(e.file)!=e.archive:raise ValueError('Odśwież zmienioną mapę.')
    if db.restore(key,tmp/'restored'):
        return tmp/'restored','RESTORE'
    target=tmp/'world'
    with S.fast_fsp.compiler(S.map_builder.d1.E):
        report=S.map_builder.build(L.bsrmap.read_map(e.file),target,'ZZMap_'+key[:16],key,S.weather(e))
    return target,'BUILD'

def publish(db,e,row):
    k=row['key']
    marker=P.JOBS/(k+'.ready')
    if marker.is_file():return 'READY'
    start=clock()
    record=P.JOBS/(k+'.json')
    if record.exists():P.discard(k,json.loads(record.read_bytes()))
    with tempfile.TemporaryDirectory(dir=P.LAB) as tmp:
        folder=Path(tmp)
        source,mode=prepare_source(db,e,row,folder)
        middle=clock()
        stage=folder/'stage'
        P.package(stage,source,row)
        files={f.relative_to(stage).as_posix():L.digest(f) for f in stage.rglob('*') if f.is_file()}
        check=checked_batch()
        for rel in files:check(k,rel)
        size=sum((stage/rel).stat().st_size for rel in files)
        if size>db.live:raise RuntimeError('Zwiększ --live-mib dla tej mapy.')
        if L.digest(e.file)!=e.archive:raise ValueError('Zmieniono projekt')
        # Check again after packaging (includes the donor assets).
        if S.dependencies(P.ROOT)!=row['deps']:raise RuntimeError('Zmieniono zasoby. Uruchom ponownie.')
        if mode=='BUILD':
            db.put(row['world'],source,json.loads((source/'world.json').read_bytes()))
        info=dict(row=row,files=files,size=size,complete=False)
        P.write(record,json.dumps(info).encode())
        for directory in {(P.DATA/rel).parent for rel in files}:
            directory.mkdir(parents=True,exist_ok=True)
        for rel in files:
            dst=P.DATA/rel
            os.replace(stage/rel,dst)
        trim_live(db.live-size)
        info['complete']=True
        P.write(record,json.dumps(info).encode())
        P.write(marker,b'OK')
    logging.info('%s %s source=%.3f publish=%.3f total=%.3f',mode,k,middle-start,clock()-middle,clock()-start)
    return mode

def trim_live(limit):
    used=0
    for marker in sorted(P.JOBS.glob('zz*.ready'),key=lambda f:f.stat().st_mtime_ns,reverse=True):
        info=json.loads(marker.with_suffix('.json').read_bytes())
        if used+info['size']<=limit:
            used+=info['size']
            continue
        P.discard(marker.stem,info)
        if int(marker.stem[2:],16)<=P.NATIVE:P.anchor(info['row'])

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--play',action='store_true')
    parser.add_argument('--tests',action='store_true')
    parser.add_argument('--import-all',action='store_true')
    parser.add_argument('--map',action='append',default=[])
    parser.add_argument('--cache-mib',type=int,default=1024)
    parser.add_argument('--live-mib',type=int,default=1024)
    args=parser.parse_args()
    if min(args.cache_mib,args.live_mib)<1:parser.error('Budżet musi być dodatni')
    logging.basicConfig(filename=LAB/'library.log',level=logging.INFO,format='%(asctime)s %(message)s')
    configure(LAB)
    if L.digest(P.DLL)!=P.BUILD or L.digest(P.ROOT/P.EXE) not in ('97eacacb88f12d6cd88d827ebe626087b1b9d45eee20529103cdd89f2ed9f118','80896593e00be6147208f5a8995a06a1da1e2651761126c18c841a8c1132bbc7'):
        raise ValueError('Niezgodna wersja DLL lub EXE')
    lock=L.cache()
    with lock.lock(),closing(S.Store(LAB/'worlds.sqlite',args.cache_mib*MiB)) as db:
        L.M.game_export.check_game_closed()
        db.live=args.live_mib*MiB
        db.trim()
        start=clock()
        entries,issues=L.catalog()
        for path,error in issues:print(path.name,error)
        old=P.GAME/'roster.json'
        entries=stable(P.visible_entries(entries,args.tests),json.loads(old.read_bytes()) if old.exists() else [])
        deps=S.dependencies(P.ROOT)
        rows=[dict(r,world=S.identity(e,deps),deps=deps) for e,r in zip(entries,P.roster(entries))]
        if set(args.map)-{e.project for e in entries}:parser.error('Brak mapy w katalogu')
        with patch.object(P,'checked',checked_batch()):
            P.setup(entries,rows)
            trim_live(db.live)
        choices={r['key']:(e,r) for e,r in zip(entries,rows)}
        logging.info('SETUP count=%d seconds=%.3f',len(entries),clock()-start)
        # Never build a large library synchronously just to browse it.
        for e,r in choices.values():
            if args.import_all or e.project in args.map or (not args.play and not args.map and len(entries)<=4):
                t=clock()
                print('Sprawdzam',e.project,flush=True)
                status=publish(db,e,r)
                print(e.project,status,round(clock()-t,3),'s',flush=True)
        print('Gotowe do jazdy:',len(list(P.JOBS.glob('zz*.ready'))),'/',len(entries),flush=True)
        logging.info('STARTUP %.3fs cache_bytes=%d',clock()-start,db.size())
        if args.play:
            P.publish=publish
            P.run_game(db,choices)
