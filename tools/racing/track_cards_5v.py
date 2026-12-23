"""Compact menu geometry only. No terrain build or dependency on a published world."""
from bisect import bisect_right
from pathlib import Path
import tempfile, json, unicodedata, logging

def card(P,e):
    scene=P.L.bsrmap.scene
    meta,files=P.L.bsrmap.read_map(e.file)
    raw=files['layout.json']
    d=json.loads(raw)
    with tempfile.TemporaryDirectory(dir=P.GAME.parent) as tmp:
        path=Path(tmp)/'layout.json'
        path.write_bytes(raw)
        layout=scene.road_profile.adapt(scene.v1.Layout.from_json(path),d)
    axis=scene.v2.Fillets(layout,layout.effective(d['editor_radius']))
    assert 0<axis.length<=4000
    author=str(meta.get('info',{}).get('author') or '').upper().replace('Ł','L')
    author=unicodedata.normalize('NFKD',author).encode('ascii','ignore').decode()
    author=' '.join(''.join(c for c in author if c.isalnum() or c in ' -_.').split())[:24]
    pts=[]
    for i in range(256):
        s=i*axis.length/256
        j=bisect_right(axis.knot_s,s)-1
        pts.append((*axis.pos(s),('asphalt','gravel','grass','sand').index(layout.material(j))))
    xs,ys,_=zip(*pts)
    scale=1000/max(max(xs)-min(xs),max(ys)-min(ys))
    def coord(v,series):
        return round(500+(v-(max(series)+min(series))/2)*scale)
    line=' '.join(f'{coord(x,xs)},{coord(y,ys)},{t}' for x,y,t in pts)
    return f'{axis.length:.1f}\t{author}\t{line}'

def publish(P,entries,rows):
    cache=P.GAME/'cards.json'
    try:
        old=json.loads(cache.read_bytes())
    except (OSError,ValueError):
        old={}
    lines=[]
    fresh={}
    for e,row in zip(entries,rows,strict=True):
        try:
            token=row['archive']
            data=old.get(token) or card(P,e)
            fresh[token]=data
            lines.append(row['key']+'\t'+data+'\n')
        except Exception:
            logging.exception('5V missing preview %s',row['key'])
    P.write(P.GAME/'cards.tsv',''.join(lines).encode('ascii'))
    P.write(cache,json.dumps(fresh).encode())
    logging.info('5V cards=%d/%d',len(lines),len(entries))
