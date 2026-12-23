"""5V. Custom track menu cards with the 5U.3b weather and physics profiles."""
import json
import logging
import os
from pathlib import Path
import re
import sys
import tempfile
import zlib
from dataclasses import replace

TOOLS = Path(__file__).resolve().parents[2]
HERE = TOOLS.parent/'BSR_Diagnostics/5X2'
import loader

T = loader.T
P, S = T.P, T.S
R = S.race_weather
def bandit_profile(value):
    # B is the standard car. Named experiment starters retain their original profiles.
    return {'A': b'A', 'C': b'C', 'JUNIOR': b'1'}.get(value, b'B')

BUILD = '6f3d116277fee84c2afbb6eee6f88e440a9cd1dfe1cc1a7d1f7ebbdce8a5d86b'
stamp = HERE/'ea-build.sha256'
if stamp.is_file():
    BUILD = stamp.read_text('ascii').strip()
    if not re.fullmatch('[a-f0-9]{64}', BUILD):
        raise ValueError('Early Access build')
TAGS = {}
SEASONS = ('Wiosna','Lato','Jesień','Zima')
DAYS = ('Dzień','Wieczór')
WARM = ('Słońce','Lekkie obłoki','Zachmurzenie','Mgła','Mokry tor','Deszcz','Burza')
COLD = ('Mroźne słońce','Zimowe zachmurzenie','Śnieżna mgła','Mokry śnieg',
        'Lekki śnieg','Umiarkowany śnieg','Intensywny śnieg','Mokro i śnieg')


def options(tag):
    if not re.fullmatch(r'(?:[012][01][0-6]|3[01][0-7])',tag):
        raise ValueError(tag)
    s,d,w = map(int,tag)
    return SEASONS[s], DAYS[d], (COLD if s==3 else WARM)[w]


def defaults(e):
    if e.winter:
        return 3
    env = T.L.bsrmap.read_map(e.file)[1].get('environment.json',b'{}')
    return {'Wiosna':0,'Jesień':2,'Zima':3}.get(json.loads(env).get('settings',{}).get('season'),1)


def initial(e):
    for suffix in ('.u2','.txt'):
        try:
            values = (P.GAME/'Conditions'/(e.uid+suffix)).read_text('ascii').split()
            if len(values)==4 and all(len(v)==1 and '0'<=v<=hi for v,hi in zip(values,'3167')):
                return ''.join(values[:2])+values[3 if values[0]=='3' else 2]
        except (OSError, UnicodeError):
            pass
    s = defaults(e)
    return '305' if s==3 else f'{s}00'


def weather(e):
    if e.uid not in TAGS:
        TAGS[e.uid] = initial(e)
    return options(TAGS[e.uid])


def migrate(folder):
    # Keep every original 5W.2 time. Import only improvements.
    for src in folder.glob('*-w???.ms'):
        match = re.fullmatch(r'([a-f0-9]{64}-c[0-9]+-d[0-3])-w([0-9]{3})[.]ms',src.name)
        if not match:
            continue
        base,tag=match.groups()
        try:
            values=grip(options(tag))
            group={100:'dry',78:'wet',80:'snow',60:'slush',69:'slush',56:'snow',49:'slush'}[values[0]]
            value=int(src.read_bytes())
            dst=folder/f'{base}-{group}.ms'
            if 3000<=value<=3600000 and (not dst.exists() or int(dst.read_bytes())>value):
                P.write(dst,(str(value)+chr(10)).encode('ascii'))
                logging.info('5W3 imported %s %d',dst.name,value)
        except (ValueError,KeyError):
            logging.warning('Invalid record %s',src.name)

def cone_gates(m):
    from bsr_track_gen import CONE_OFFSET, seg6
    import math
    for i in m.find("gate"):
        if not re.fullmatch(r".*checkpoint(?:0[2-9]|1[01])",m.names()[i],re.I):
            continue
        a,b=m.verts(i)[::3]
        half=CONE_OFFSET/math.dist(a[:2],b[:2])
        dx,dy=((a[j]-b[j])*half for j in (0,1))
        m.set_verts(i,seg6((a[0]+dx,a[1]+dy,a[2]),(b[0]-dx,b[1]-dy,b[2])))


def practice_grid(stage,k):
    from bsr_fso_meta import MetaFso
    for suffix in ('_meta.fso','_meta_rev.fso'):
        path=stage/'Tracks'/(k+suffix)
        m=MetaFso.load(path)
        cone_gates(m)
        names={name.lower():i for i,name in enumerate(m.names())}
        pits=[(name,i) for name,i in names.items() if re.search(r'pitpos[0-9]+$',name)]
        for name,i in pits:
            j=names[name.replace('pitpos','gridpos')]
            if m.nv(i)!=6 or m.nv(j)!=6:
                raise ValueError(name)
            m.set_verts(i,m.verts(j))
        path.write_bytes(m.serialize())
        logging.info('5W3 %s pit slots=%d',path.name,len(pits))

def ensure_brakes(k,tag,info):
    import race_ai
    mu=grip(options(tag))
    sources=[P.DATA/'Tracks'/(k+s) for s in ('_meta.fso','_meta_rev.fso')]
    targets=[P.JOBS/f'{k}-{tag}-{i}.brake' for i in range(2)]
    signature=['BRK1-6C',tag,list(mu),*[T.L.digest(p) for p in sources]]
    if all(p.is_file() for p in targets) and info.get('ai6f8')==signature+[T.L.digest(p) for p in targets]:
        return False
    pair=[race_ai.braking(p,mu) for p in sources]
    if any(not b.startswith(b'BRK1') or not 128<=len(b)-4<=131072 or (len(b)-4)%16 for b in pair):
        raise ValueError('Invalid AI path '+k)
    for path,data in zip(targets,pair):
        P.write(path,data)
    info['ai6f8']=signature+[T.L.digest(p) for p in targets]
    return True


def restore_ai(k,tag,info):
    if ensure_brakes(k,tag,info):
        P.write(P.JOBS/(k+'.json'),json.dumps(info).encode())
        logging.info('6F8 restored %s %s',k,tag)


def setup(entries,rows):
    if not (P.GAME/'e4.lab').is_file() or len({r['uid'] for r in rows})!=len(rows):
        raise ValueError('5W.3 wymaga osobnej kopii i unikalnych UID')
    original_setup(entries,rows)
    (P.GAME/'Records').mkdir(exist_ok=True)
    migrate(P.GAME/'Records')
    import track_cards_5v as cards
    cards.publish(P,entries,rows)
    (P.GAME/'Conditions').mkdir(exist_ok=True)
    lines = []
    for e,row in zip(entries,rows,strict=True):
        (P.GAME/'Conditions'/(e.uid+'.u2')).touch(exist_ok=True)
        lines.append(f"{e.uid}\t{defaults(e)} 0 0 5\n")
        marker = P.JOBS/(row['key']+'.ready')
        if marker.exists():
            k=row['key']
            restore_ai(k,TAGS[e.uid],json.loads((P.JOBS/(k+'.json')).read_bytes()))
            P.write(marker,TAGS[e.uid].encode())
    P.write(P.GAME/'climate.tsv',''.join(lines).encode('ascii'))


def validate(stage,k,tag):
    folder = stage/'Tracks'
    private = folder/k
    data,info = R.record(options(tag))
    for slot in R.SLOTS:
        if (folder/f'{k}_weather_{slot}.bin').read_bytes()!=R.slot_record(data,slot):
            raise ValueError('Niezgodny profil '+slot)
    expected = f"{info['snow']} {int(info['native'] in ('wet','rain'))}"
    if (private/'world_climate.txt').read_text('ascii').strip()!=expected:
        raise ValueError('Niezgodne opady')
    buf=(private/'world_grip.bin').read_bytes()
    n=int.from_bytes(buf[16:20],'little')
    expected_grip=grip(options(tag))
    if (buf[:8]!=b'BSRGRIP1' or tuple(buf[8:13])!=expected_grip or
        not n or len(buf)!=20+37*n or max(buf[56::37])>4 or (private/'world_fx.bin').exists()):
        raise ValueError('Niezgodna mapa przyczepności '+k)
    info['grip']=list(expected_grip)
    return info


def remember(db,row,files,size,stage):
    # Reuse the source store's eviction budget. Only converted files without
    # a source blob need extra storage. Donor textures stay on disk.
    world = row['world']
    con = db.db
    if not con.execute('SELECT 1 FROM maps WHERE id=?',(world,)).fetchone():
        return
    text = json.dumps([files,size])
    with con:
        con.execute('DELETE FROM packages WHERE world NOT IN (SELECT id FROM maps)')
        con.execute('REPLACE INTO packages VALUES(?,?,?,?)',
                    (world,row['key'],text,S.sha(text.encode())))
        for rel,h in files.items():
            if not rel.endswith('.fso') and 'class_AI_' not in rel:
                continue
            con.execute('INSERT OR IGNORE INTO refs VALUES(?,?)',(world,h))
            if not con.execute('SELECT 1 FROM blobs WHERE id=?',(h,)).fetchone():
                con.execute('INSERT INTO blobs VALUES(?,?)',(h,zlib.compress((stage/rel).read_bytes(),1)))
    db.trim()


def delta(db,row,old,folder):
    con = db.db
    con.execute('CREATE TABLE IF NOT EXISTS packages(world TEXT PRIMARY KEY,slot TEXT,info TEXT,checksum TEXT)')
    if not old or not old['complete']:
        return None
    hit = con.execute('SELECT info,checksum FROM packages WHERE world=? AND slot=? AND world IN (SELECT id FROM maps)',
                      (row['world'],row['key'])).fetchone()
    if not hit or S.sha(hit[0].encode())!=hit[1]:
        return None
    files,size = json.loads(hit[0])
    check = T.checked_batch()
    for rel,h in files.items():
        check(row['key'],rel)
        if old['files'].get(rel)==h:
            continue
        blob = con.execute('SELECT payload FROM blobs WHERE id=?',(h,)).fetchone()
        if blob:
            try:
                data = zlib.decompress(blob[0])
            except zlib.error:
                return None
        else:
            # Summer restores the original leaf textures, absent from the source cache.
            part = Path(rel)
            if part.parts[0] not in ('Maps_high','Maps_low'):
                return None
            donor = P.ROOT/'Data'/part.parts[0]/'real80'/part.name
            if not donor.is_file():
                return None
            data = donor.read_bytes()
        if S.sha(data)!=h:
            return None
        path = folder/rel
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_bytes(data)
    db.touch(row['world'])
    return files,size


def progress(k,tag,step):
    if not serving:
        return
    try:
        P.write(P.JOBS/(k+'.stage'),f'{tag}{step}'.encode('ascii'))
    except OSError as exc:
        logging.warning('Stage unavailable %s',exc)


def publish(db,e,row):
    tag = TAGS[e.uid]
    k = row['key']
    marker = P.JOBS/(k+'.ready')
    record = P.JOBS/(k+'.json')
    old = json.loads(record.read_bytes()) if record.exists() else None
    if old and old['complete'] and old['row']==row and marker.exists() and marker.read_bytes()==tag.encode():
        restore_ai(k,tag,old)
        return 'READY'
    start = T.clock()
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        folder = Path(tmp)
        stage = folder/'delta'
        progress(k,tag,2)
        hit = delta(db,row,old,stage)
        if hit:
            files,size = hit
            middle,mode = T.clock(),'DELTA'
        else:
            source,mode = T.prepare_source(db,e,row,folder)
            middle = T.clock()
            progress(k,tag,3)
            stage = folder/'stage'
            P.package(stage,source,row)
            practice_grid(stage,k)
            import race_ai
            race_ai.tune(stage,k,grip(options(tag)))
            files = {f.relative_to(stage).as_posix():T.L.digest(f) for f in stage.rglob('*') if f.is_file()}
            size = sum((stage/rel).stat().st_size for rel in files)
        progress(k,tag,4)
        if size>db.live or T.L.digest(e.file)!=e.archive or S.dependencies(P.ROOT)!=row['deps']:
            raise RuntimeError('Sprawdź budżet lub zmiany w zasobach i uruchom starter ponownie.')
        if mode=='BUILD':
            db.put(row['world'],source,json.loads((source/'world.json').read_bytes()))
        if not hit:
            remember(db,row,files,size,stage)
        check = T.checked_batch()
        previous = old['files'] if old else {}
        paths = {rel:check(k,rel) for rel in set(previous)|set(files)}
        for rel,h in previous.items():
            if T.L.digest(paths[rel])!=h:
                raise ValueError('Zmieniony plik '+rel)
        changed = [rel for rel in paths if previous.get(rel)!=files.get(rel)]
        for dst in set(p.parent for p in paths.values()):
            dst.mkdir(parents=True,exist_ok=True)
        # Keep the previous world intact until the new package passes all checks.
        # Roll back only touched files on a sharing violation or failed commit.
        backup = folder/'backup'
        saved, installed = [], []
        before = marker.read_bytes() if marker.exists() else None
        info = dict(row=row,files=files,size=size,complete=False,variant=tag)
        progress(k,tag,5)
        marker.unlink(missing_ok=True)
        try:
            T.trim_live(db.live-size)
            P.write(record,json.dumps(info).encode())
            for rel in changed:
                dst = paths[rel]
                if dst.exists():
                    (backup/rel).parent.mkdir(parents=True,exist_ok=True)
                    os.replace(dst,backup/rel)
                    saved.append(rel)
                if rel in files:
                    os.replace(stage/rel,dst)
                    installed.append(rel)
            profile = validate(P.DATA,k,tag)
            ensure_brakes(k,tag,info)
            info.update(complete=True,climate=profile)
            P.write(record,json.dumps(info).encode())
            P.write(marker,tag.encode())
        except Exception:
            for rel in reversed(installed):
                os.replace(paths[rel],stage/rel)
            for rel in reversed(saved):
                os.replace(backup/rel,paths[rel])
            if old:
                P.write(record,json.dumps(old).encode())
            else:
                record.unlink(missing_ok=True)
            if before is not None:
                P.write(marker,before)
            raise
    logging.info('%s %s variant=%s profile=%s changed=%d/%d source=%.3f total=%.3f',
                 mode,k,tag,profile,len(changed),len(files),middle-start,T.clock()-start)
    return mode


read_errors = 0
serving = False


def serve(db,choices):
    global read_errors,serving
    request = P.JOBS/'request'
    try:
        raw = request.read_bytes()
        if len(raw)<10:
            read_errors=0
            return
        request.write_bytes(b'')
        read_errors=0
    except OSError as exc:
        read_errors+=1
        if read_errors in (1,10) or read_errors%200==0:
            logging.error('MAILBOX %s attempt=%d %s',request,read_errors,exc)
        if read_errors==10:
            print('Brak dostępu do Jobs/request. Zamknij grę i uruchom ponownie BSR Racing 5Z4.cmd.',flush=True)
        return
    k = raw[:6].decode('ascii','replace')
    if k not in choices:
        logging.warning('Unknown key %r',raw[:6])
        return
    try:
        if len(raw)!=10 or raw[6]!=32:
            raise ValueError('request')
        tag = raw[7:].decode('ascii')
        options(tag)
        logging.info('ACCEPT %s variant=%s',k,tag)
        serving=True
        progress(k,tag,1)
        e,row = choices[k]
        TAGS[e.uid] = tag
        variant = dict(row,world=S.identity(e,row['deps']))
        print('Przygotowuję',e.project,*options(tag),flush=True)
        mode = publish(db,e,variant)
        print(e.project,mode,'Gotowe.',flush=True)
    except Exception:
        logging.exception('BUILD ERROR %s',k)
        P.write(P.JOBS/(k+'.error'),b'ERROR')
    finally:
        serving=False
        try:
            (P.JOBS/(k+'.stage')).unlink(missing_ok=True)
        except OSError:
            logging.warning('Stage cleanup %s',k)


original_setup = P.setup
base_settings = R.settings
base_identity = S.identity


def grip(conditions):
    wet=R.resolve(conditions)[1] in ('wet','rain')
    if conditions[0]==SEASONS[3]:
        return (69,71,58,64,55) if wet else (80,72,58,66,55)
    return R.env.GRIP_PRESETS['Mokro' if wet else 'Sucho']


def settings(base,conditions):
    env = base_settings(base,conditions)
    env = replace(env,physics=True,**dict(zip(R.env.GRIP,grip(conditions))))
    if conditions[2]==COLD[-1]:
        # A low, dense sky over the wet road. Keep snowy wheel effects.
        return replace(env,sky='I' if conditions[1]==DAYS[0] else 'I2',
                       fog=59,clouds=74,power=round(env.power*.90))
    return env


def identity(e,deps):
    key = S.sha((base_identity(e,deps)+'-6C-apex-'+str(grip(weather(e)))).encode())
    if weather(e)[2]==COLD[-1]:
        return S.sha((key+'-wet-snow-sky-v2').encode())
    return key


def starter_message(*args,**kwargs):
    if args and 'Po BUILDING...' in str(args[0]):
        print('Zostaw starter otwarty. Naciśnij GO raz i pozostań w menu do startu.',flush=True)
    else:
        print(*args,**kwargs)


def check_lab():
    # A provisioned lab only. The stock E4 installer insists on the original 24-slot Real80.
    if P.GAME!=HERE/'Game' or (P.GAME/'e4.lab').read_text()!='5S4E4':
        raise ValueError('5W4 lab')
    for item in (P.GAME,P.DATA,P.JOBS,P.DATA/'Tracks',P.DATA/'Maps_high',P.DATA/'Maps_low'):
        T.L.M.plain(item)
    if T.L.digest(P.GAME/'bamms.dll')!=BUILD:
        raise ValueError('5W4 DLL')
    for rel in (P.EXE,'bamms_orig.dll','Data/Tracks/real80.bin','Data/Tracks/menutrack_real80.fso'):
        if T.L.digest(P.GAME/rel)!=T.L.digest(P.ROOT/rel):
            raise ValueError(rel)
    manifest=json.loads((HERE/'grids.json').read_bytes())
    if len(manifest)!=16 or 'real80_meta.fso' not in manifest:
        raise ValueError('5W4 grid manifest')
    for name,digest in manifest.items():
        if not re.fullmatch(r'[A-Za-z0-9_]+_meta(_rev)?[.]fso',name) or T.L.digest(P.DATA/'Tracks'/name)!=digest:
            raise ValueError(name)

def install():
    loader.install()
    T.LAB = HERE
    T.configure(HERE)
    P.DLL = TOOLS/'modmenu/target/i686-pc-windows-msvc/release/bamms.dll'
    P.BUILD = BUILD
    R.WINTER['Mokry śnieg'] = (*R.WINTER['Mokry śnieg'][:4],1)
    R.WINTER[COLD[-1]] = (*R.WINTER['Mokry śnieg'][:4],2)
    S.weather = weather
    S.identity = identity
    R.settings = settings
    # ShellExecuteEx may start the game without the starter environment.
    original_run=P.run_game
    def run_with_traffic(db,choices):
        import oem_weather
        oem=os.environ.get('BSR_5Z2')=='1'
        visual=P.JOBS/'5z3.enabled'
        visual.unlink(missing_ok=True)
        seasonal=oem and os.environ.get('BSR_5Z3')=='1'
        fix=P.JOBS/'5z3a.enabled'
        fix.unlink(missing_ok=True)
        improved=seasonal and os.environ.get('BSR_5Z3A')=='1'
        all_gate=P.JOBS/'5z4.enabled'
        all_gate.unlink(missing_ok=True)
        expanded=improved and os.environ.get('BSR_5Z4')=='1'
        if seasonal:
            import oem_seasons
            oem_seasons.prepare(P.GAME,R,SEASONS,P.write,improved,expanded)
        gate=P.JOBS/'5z2.enabled'
        gate.unlink(missing_ok=True)
        if oem:
            oem_weather.prepare(P.GAME,R,options,P.write,expanded)
        drive=P.JOBS/'7c.enabled'
        shadow=P.JOBS/'8b1.enabled'
        shadow.unlink(missing_ok=True)
        drive.unlink(missing_ok=True)
        garage=P.JOBS/'7b.enabled'
        garage.unlink(missing_ok=True)
        extra=P.JOBS/'6f.mode'
        extra.unlink(missing_ok=True)
        pilot=P.JOBS/'6e1.mode'
        pilot.unlink(missing_ok=True)
        trace=P.JOBS/'trace6.enabled'
        trace.unlink(missing_ok=True)
        record=os.environ.get('BSR_TRACE6')=='1'
        flag=P.JOBS/'traffic.enabled'
        mode=os.environ.get('BSR_TRAFFIC','0')
        mode=mode if mode in ('1','2','3','4','5') else '0'
        P.write(flag,mode.encode('ascii'))
        logging.info('5X5b traffic_mode=%s',mode)
        try:
            if oem:
                P.write(gate,b'1')
            if seasonal:
                P.write(visual,b'1')
            if improved:
                P.write(fix,b'1')
            if expanded:
                P.write(all_gate,b'1')
            if expanded and os.environ.get('BSR_GARAGE')=='1':
                import garage7
                if garage7.prepare(P):
                    P.write(garage,b'1')
                    if os.environ.get('BSR_BANDIT')=='1':
                        import hashlib
                        manifest=P.GAME/'Garage7B/manifest8db.json'
                        raw=manifest.read_bytes()
                        if hashlib.sha256(raw).hexdigest()!='d955f855846872020e38e1753b27b0a783b85eaaa25bc64a31d665d081f44b27':raise ValueError('8D.1 manifest')
                        for key,expected in json.loads(raw).items():
                            if hashlib.sha256((P.GAME/key).read_bytes()).hexdigest()!=expected:
                                raise ValueError('8D.1 file mismatch '+key)
                        P.write(drive,bandit_profile(os.environ.get('BSR_EXPERT_PROFILE')))
                        if os.environ.get('BSR_SHADOW8')=='1':
                            P.write(shadow,b'1')
            requested=os.environ.get('BSR_PILOT','')
            if mode=='5' and (requested in ('all','oem','queue') or (not requested and not record)):
                if expanded and requested!='all':
                    import oem_ai
                    oem_ai.prepare(P)
                    P.write(extra,b'oem' if requested=='oem' else b'queue')
                    logging.info('Official + Custom Quick Race AI=%s',requested or 'queue')
                else:
                    P.write(extra,b'all')
                    logging.info('6F8 Custom Quick Race')
            if record:
                P.write(trace,b'1')
                if os.environ.get('BSR_TRACE6F')=='1' and requested in ('native','battle','hybrid','smart','tempo','group','bridge','handoff','skill') and mode=='5':
                    P.write(extra,requested.encode('ascii'))
                    P.write(pilot,requested.encode('ascii'))
                    print('6F.7 Oval_01:' if requested=='skill' else '6F.6a Oval_01:' if requested=='handoff' else '6F.6 Oval_01:' if requested=='bridge' else '6F.5 Oval_01:' if requested=='group' else '6F.4 Oval_01:' if requested=='tempo' else '6F.3 Oval_01:' if requested=='smart' else '6F.2 Oval_01:',requested,flush=True)
                elif requested in ('shadow','drive','avoid','duel','battle') and mode=='5':
                    P.write(pilot,requested.encode('ascii'))
                    print('6E.1 Oval_01:',requested,flush=True)
                print('6A: telemetry ->',P.GAME/'Telemetry6A',flush=True)
            direct = P.JOBS/'9b1.direct'
            direct.unlink(missing_ok=True)
            if os.environ.get('BSR_DIRECT_PLAY')=='1' and (P.GAME/'Config.ini').is_file():
                P.write(direct,b'1')
                logging.info('9B.1 direct play requested')
            return original_run(db,choices)
        finally:
            (P.JOBS/'9b1.direct').unlink(missing_ok=True)
            extra.unlink(missing_ok=True)
            shadow.unlink(missing_ok=True)
            drive.unlink(missing_ok=True)
            garage.unlink(missing_ok=True)
            pilot.unlink(missing_ok=True)
            trace.unlink(missing_ok=True)
            gate.unlink(missing_ok=True)
            all_gate.unlink(missing_ok=True)
            fix.unlink(missing_ok=True)
            visual.unlink(missing_ok=True)
            flag.unlink(missing_ok=True)
            if oem:
                oem_weather.report(P.GAME)
    P.run_game=run_with_traffic
    P.initialize = check_lab
    P.setup = setup
    P.serve_one = serve
    P.print = starter_message
    T.publish = publish


if __name__=='__main__':
    install()
    T.main()
