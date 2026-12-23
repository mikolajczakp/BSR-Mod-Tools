"""World V2 asset indexing, lossless package compaction and optional variant store."""
from hashlib import sha256
import json
import os
from pathlib import Path
import sqlite3
import tempfile
from uuid import uuid4
import zlib


def digest(path):
    h = sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def inventory(folder):
    return {f.relative_to(folder).as_posix():digest(f) for f in sorted(folder.rglob('*'))
            if f.is_file() and f != folder/'world.json'}


def compact(folder):
    """Only call on a fresh, private staging directory. Never link to an installed track."""
    files = inventory(folder)
    first = {}
    linked = saved = total = fallback = 0
    for rel,key in files.items():
        file = folder/rel
        size = file.stat().st_size
        total += size
        if file.suffix.lower() not in ('.fsp','.fso','.fst'):
            continue
        src = first.setdefault(key,file)
        if src == file:
            continue
        tmp = file.with_name(uuid4().hex+'.link')
        try:
            os.link(src,tmp)
        except OSError:
            fallback += 1
            continue
        try:
            os.replace(tmp,file)
        finally:
            tmp.unlink(missing_ok=True)
        saved += size
        linked += 1
    return dict(version=1, files=files, logical=total, linked=linked,
                saved=saved, fallback=fallback, unique=len(set(files.values())))


def verify(folder, report):
    data = report.get('assets')
    if data is not None and (data['version']!=1 or inventory(folder)!=data['files']):
        raise ValueError('Niezgodność zasobów World V2')


def store(db, folder):
    """One transaction per profile. No replacement of old profiles or installed files."""
    report = json.loads((folder/'world.json').read_bytes())
    verify(folder,report)
    manifest = json.dumps(report,ensure_ascii=False,sort_keys=True)
    key = sha256(manifest.encode()).hexdigest()
    with db:
        db.execute('CREATE TABLE IF NOT EXISTS assets (hash TEXT PRIMARY KEY, payload BLOB NOT NULL)')
        db.execute('CREATE TABLE IF NOT EXISTS variants (id TEXT PRIMARY KEY, manifest TEXT NOT NULL)')
        for rel,h in report['assets']['files'].items():
            if db.execute('SELECT 1 FROM assets WHERE hash=?',(h,)).fetchone():
                continue
            raw = (folder/rel).read_bytes()
            if sha256(raw).hexdigest()!=h:
                raise ValueError(rel)
            db.execute('INSERT INTO assets VALUES (?,?)',(h,zlib.compress(raw,1)))
        db.execute('INSERT OR IGNORE INTO variants VALUES (?,?)',(key,manifest))
    return key


def restore(db,key,target):
    row = db.execute('SELECT manifest FROM variants WHERE id=?',(key,)).fetchone()
    if not row or sha256(row[0].encode()).hexdigest()!=key:
        raise ValueError('Brak lub uszkodzenie wariantu')
    report = json.loads(row[0])
    if target.exists():
        raise FileExistsError(target)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp)/'package'
        stage.mkdir()
        for rel,h in report['assets']['files'].items():
            path = Path(rel)
            if (path.anchor or '..' in path.parts or ':' in rel or path.as_posix()!=rel
                    or path.is_reserved() or path.suffix.lower() not in ('.fsp','.fso','.fst','.bin','.txt')):
                raise ValueError(rel)
            raw = zlib.decompress(db.execute('SELECT payload FROM assets WHERE hash=?',(h,)).fetchone()[0])
            if sha256(raw).hexdigest()!=h:
                raise ValueError(rel)
            file = stage/path
            file.parent.mkdir(parents=True,exist_ok=True)
            with file.open('xb') as f:
                f.write(raw)
        report['assets'] = compact(stage)
        (stage/'world.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),'utf8')
        stage.rename(target)


def build_variant(db,project,season=None,daytime=None,weather=None):
    import export_world as E
    import check_game_package
    if not __debug__:
        raise RuntimeError('Wymagana walidacja bez -O')
    source = next(p for n,p,_ in E.route.catalogue() if n==project)
    env = E.environment.Settings(E.route.paths(source,project)[1]).value
    if season or daytime or weather:
        if weather and weather not in E.environment.weathers_for(season or env.season):
            raise ValueError(weather)
        env = E.environment.apply_structured(env,season=season,daytime=daytime,weather_name=weather)
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)/'package'
        E.build(project,stage,env)
        check_game_package.check(stage,env)
        return store(db,stage)


if __name__=='__main__':
    import argparse
    from contextlib import closing
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('library',type=Path)
    commands = parser.add_subparsers(dest='operation',required=True)
    add = commands.add_parser('add')
    add.add_argument('project')
    for field in ('season','daytime','weather'):
        add.add_argument('--'+field)
    commands.add_parser('list')
    get = commands.add_parser('restore')
    get.add_argument('key')
    get.add_argument('target',type=Path)
    args = parser.parse_args()
    if args.operation!='add' and not args.library.is_file():
        parser.error('Brak biblioteki')
    with closing(sqlite3.connect(args.library)) as db:
        if args.operation=='add':
            print(build_variant(db,args.project,args.season,args.daytime,args.weather))
        elif args.operation=='restore':
            restore(db,args.key,args.target)
        else:
            for key,manifest in db.execute('SELECT id,manifest FROM variants'):
                data = json.loads(manifest)
                env = data['environment']
                print(key,data['name'],env['season'],env['daytime'],env['weather_name'],env['sky'])
