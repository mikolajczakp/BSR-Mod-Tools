"""Warm only the world cache used by BSR Racing. Never run setup or play."""
from contextlib import closing
import json
from pathlib import Path
import sys
import tempfile
import launch

T,S,L = launch.T,launch.S,launch.T.L


def warm(path):
    if path.parent not in (L.MAPS,L.MAPS/'Library'):
        raise ValueError(path)
    with L.M.Cache(T.LAB).lock():
        entry = L.inspect_map(path)
        matches = [e for e in T.P.visible_entries(L.catalog(L.MAPS)[0])
                   if e.project.casefold()==entry.project.casefold()]
        if matches!=[entry]:
            raise ValueError('Nie znaleziono jednoznacznego wpisu')
        deps = S.dependencies(L.ROOT)
        key = S.identity(entry,deps)
        with closing(S.Store(T.LAB/'worlds.sqlite',1024*T.MiB)) as db, tempfile.TemporaryDirectory(dir=T.LAB) as tmp:
            source,mode = T.prepare_source(db,entry,dict(world=key),Path(tmp))
            if L.digest(path)!=entry.archive or S.dependencies(L.ROOT)!=deps:
                raise ValueError('Zmiana zasobów podczas przygotowania')
            if mode=='BUILD':
                db.put(key,source,json.loads((source/'world.json').read_bytes()))
            return mode


if __name__=='__main__':
    launch.install()
    print(warm(Path(sys.argv[1]).resolve()))
