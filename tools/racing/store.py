"""5T3 offline source cache. SQLite owns compressed content, never links live files."""
import hashlib, json, os, re, sqlite3, time, zlib
from pathlib import Path
import logging
import map_builder, fast_fsp, race_weather
from world_assets import digest, verify

HERE=Path(__file__).resolve().parent
def sha(data):
    return hashlib.sha256(data).hexdigest()

def dependencies(root):
    # scandir plus a fresh content check, no trust in timestamp-only caches.
    h=hashlib.sha256(b'5T3-world-v1')
    def include(folder,ext):
        for f in sorted(os.scandir(folder),key=lambda e:e.name):
            if f.is_dir(follow_symlinks=False):
                include(f.path,ext)
            elif f.name.lower().endswith(ext):
                path=Path(f.path)
                h.update(path.relative_to(root).as_posix().encode()+b'\0')
                with open(f.path,'rb') as stream:
                    h.update(hashlib.file_digest(stream,'sha256').digest())
    for sub in ('preview3d','tools'):
        include(root/'BSR_ModTools'/sub,'.py')
    for sub in ('Tracks','Maps_high','Maps_low','AI_Presets'):
        include(root/'Data'/sub,('.fsp','.fst','.fso','.bin'))
    for f in [root/'BSR_ModTools/track_library.py',HERE/'prepare.py',
              HERE/'fast_fsp.py',HERE/'store.py',HERE/'start.py',root/'Data/class_AI_real80.bin']:
        if f.exists():h.update(bytes.fromhex(digest(f)))
    return h.hexdigest()

def weather(entry):
    return ('Zima','Dzień','Umiarkowany śnieg') if entry.winter else None

def identity(entry,deps):
    conditions=weather(entry)
    return sha(json.dumps([deps,entry.uid,entry.project,conditions,
                 sha(race_weather.record(conditions)[0]) if conditions else None]).encode())

class Store:
    def close(self):
        self.db.close()
    def __init__(self,path,limit):
        self.db=sqlite3.connect(path)
        self.limit=limit
        self.db.executescript("""
        PRAGMA auto_vacuum=FULL;
        CREATE TABLE IF NOT EXISTS blobs(id TEXT PRIMARY KEY, payload BLOB NOT NULL);
        CREATE TABLE IF NOT EXISTS maps(id TEXT PRIMARY KEY, info TEXT, checksum TEXT, recent INTEGER);
        CREATE TABLE IF NOT EXISTS refs(owner TEXT, blob TEXT, PRIMARY KEY(owner,blob));
        """)
    def touch(self,key):
        with self.db:
            self.db.execute('UPDATE maps SET recent=? WHERE id=?',(time.time_ns(),key))
    def size(self):
        return self.db.execute('SELECT coalesce(sum(length(payload)),0) FROM blobs').fetchone()[0]
    def trim(self):
        with self.db:
            while self.size()>self.limit:
                old=self.db.execute('SELECT id FROM maps ORDER BY recent LIMIT 1').fetchone()
                if not old:break
                self.db.execute('DELETE FROM maps WHERE id=?',old)
                self.db.execute('DELETE FROM refs WHERE owner=?',old)
                self.db.execute('DELETE FROM blobs WHERE id NOT IN (SELECT blob FROM refs)')
    def put(self,key,folder,report):
        info=json.dumps(report,sort_keys=True)
        with self.db:
            self.db.execute('REPLACE INTO maps VALUES(?,?,?,?)',(key,info,sha(info.encode()),time.time_ns()))
            self.db.execute('DELETE FROM refs WHERE owner=?',(key,))
            for rel,h in report['assets']['files'].items():
                if self.db.execute('SELECT 1 FROM refs WHERE owner=? AND blob=?',(key,h)).fetchone():
                    continue
                self.db.execute('INSERT INTO refs VALUES(?,?)',(key,h))
                prev=self.db.execute('SELECT payload FROM blobs WHERE id=?',(h,)).fetchone()
                if prev:
                    try:
                        if sha(zlib.decompress(prev[0]))==h:continue
                    except zlib.error:pass
                raw=(folder/rel).read_bytes()
                if sha(raw)!=h:raise ValueError(rel)
                self.db.execute('REPLACE INTO blobs VALUES(?,?)',(h,zlib.compress(raw,1)))
            self.db.execute('DELETE FROM blobs WHERE id NOT IN (SELECT blob FROM refs)')
        self.trim()
    def restore(self,key,dest):
        row=self.db.execute('SELECT info,checksum FROM maps WHERE id=?',(key,)).fetchone()
        if not row:return False
        try:
            if sha(row[0].encode())!=row[1]:raise ValueError('manifest')
            info=json.loads(row[0])
            if info['map_cache']!=key:raise ValueError('key')
            dest.mkdir()
            for rel,h in info['assets']['files'].items():
                if not re.fullmatch(r'(?:(?:Maps_high|Maps_low)/real80/)?[^/\\:]+',rel) or rel in ('.','..'):
                    raise ValueError(rel)
                data=self.db.execute('SELECT payload FROM blobs WHERE id=?',(h,)).fetchone()
                if not data:raise ValueError(h)
                raw=zlib.decompress(data[0])
                if sha(raw)!=h:raise ValueError(h)
                f=dest/rel
                f.parent.mkdir(parents=True,exist_ok=True)
                f.write_bytes(raw)
            (dest/'world.json').write_text(row[0],'utf8')
            verify(dest,info)
        except (ValueError,TypeError,KeyError,zlib.error) as exc:
            logging.warning('Invalid cache %s: %s',key,exc)
            return False
        self.touch(key)
        return True
