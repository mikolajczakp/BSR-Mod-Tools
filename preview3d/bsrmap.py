"""BSR Map v1. Share projects, never executable content or game assets."""
import hashlib
import json
from pathlib import Path
import tempfile
import zipfile

from PySide6.QtCore import QBuffer, QIODevice, QPointF, Qt
from PySide6.QtGui import QImage, QImageReader, QPainter, QPen, QColor, QPolygonF
import environment
import placements
import route
import scene
import sculpt
import scenery
import asset_library

FORMAT = 'BSR.map/1'
LEGACY = 'World V2/5S.2'
ENGINE = 'World V2/5S.2C'
LAYERS = ('layout.json','objects.json','environment.json','terrain.json')
LIMITS = dict(zip(LAYERS,(1024,4096,64,16384)))
LIMITS.update({'manifest.json':128,'preview.jpg':256})
META = 'map.info.json'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def encode(value):
    return json.dumps(value,ensure_ascii=False,allow_nan=False,indent=1).encode('utf8')


def decode(raw):
    def pairs(items):
        result = dict(items)
        require(len(result)==len(items),'Powtórzone pole JSON')
        return result
    obj = json.loads(raw.decode('utf8'),object_pairs_hook=pairs)
    require(isinstance(obj,dict),'Oczekiwano obiektu JSON')
    encode(obj)  # Reject non-finite numbers and invalid unicode.
    return obj


def metadata(title,author='',description='',version='1.0'):
    fields = dict(title=title,author=author,description=description,version=version)
    for k,n in [('title',96),('author',96),('description',2048),('version',32)]:
        s = fields[k]
        require(isinstance(s,str) and len(s)<=n and '\0' not in s,
                f'Nieprawidłowe pole {k}, maks. {n} znaków')
    require(title.strip() and version.strip(),'Podaj tytuł i wersję trasy')
    return fields


def info(path):
    side = path.with_name(META)
    return metadata(**decode(side.read_bytes())) if side.is_file() else metadata(path.parent.name)


def thumbnail(world):
    axis = world.axis
    pts = [axis.pos(i*axis.length/1024) for i in range(1024)]
    xs,ys = zip(*pts)
    scale = min(564/max(1,max(xs)-min(xs)),292/max(1,max(ys)-min(ys)))
    cx,cy = (min(xs)+max(xs))/2,(min(ys)+max(ys))/2
    line = QPolygonF([QPointF(320+(x-cx)*scale,
                              180-(y-cy)*scale) for x,y in pts])
    image = QImage(640,360,QImage.Format_RGB32)
    image.fill(QColor('#101e2b'))
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QPen(QColor('#1b3040'),1))
        for x in range(0,641,32):
            painter.drawLine(x,0,x,360)
        for y in range(0,361,32):
            painter.drawLine(0,y,640,y)
        for width,color in ((19,'#09141f'),(14,'#72dfcb'),(8,'#285565')):
            painter.setPen(QPen(QColor(color),width,Qt.SolidLine,Qt.RoundCap,Qt.RoundJoin))
            painter.drawPolygon(line)
        painter.setPen(QPen(QColor('#101e2b'),3))
        painter.setBrush(QColor('#ffbc60'))
        painter.drawEllipse(line[0],8.,8.)
    finally:
        painter.end()
    out = QBuffer()
    out.open(QIODevice.WriteOnly)
    require(image.save(out,'JPEG',88),'Błąd kodowania miniatury')
    return bytes(out.data())


def checksums(parts):
    return {k:hashlib.sha256(v).hexdigest() for k,v in parts.items()}


def validate(path):
    layout = decode(path.read_bytes())
    radius = layout['editor_radius']
    require(type(radius) in (float,int) and .1<=radius<=500,'Błędny promień trasy')
    require(layout.get('donor','real80')=='real80','Wymagany donor Real80')
    gates = layout.get('gates',11)
    require(4<=len(layout['ctrl'])<=500 and type(gates)==int and 4<=gates<=16,'Błędne dane trasy')
    objects,env,terrain = route.paths(path,path.parent.name)
    doc = placements.Document(objects)
    settings = environment.Settings(env).value
    models = sorted({item.model for item in doc.items})
    missing = set(models)-placements.MODELS.keys()
    require(not missing,'Brak modeli '+', '.join(sorted(missing)))
    tracks = sorted({'real80'} | {placements.landscape.track_props.ASSETS[k].track
                    for k in models if k in placements.landscape.track_props.ASSETS})
    required = [scenery.DATA/'Tracks'/(t+'_high.fso') for t in tracks]
    required.append(scenery.DATA/'Tracks'/'real80_meta.fso')
    if settings.enabled:
        required.extend(environment.index.SOURCE/f'do_{sky}_512.fsp' for sky in (settings.sky,'C2'))
    for f in required:
        require(f.is_file(),f'Brak zasobu BSR {f.name}')
    world = scene.load(path,2,radius)
    sculpt.Terrain(world,terrain)
    return world,radius,dict(models=models,tracks=tracks,sky=settings.sky,
                             library=asset_library.describe(world,doc.items,settings))


def layers(path):
    return dict(zip(LAYERS,(path,*route.paths(path,path.parent.name))))


def export_map(path,target,details):
    require(target.suffix.lower()=='.bsrmap','Wymagane rozszerzenie .bsrmap')
    name = path.parent.name
    require(route.destination(name)==path,'Zapisz projekt V2 przed eksportem')
    parts = {k:f.read_bytes() for k,f in layers(path).items() if f.is_file()}
    world,_,deps = validate(path)
    require(parts=={k:f.read_bytes() for k,f in layers(path).items() if f.is_file()},
            'Projekt zmienił się podczas eksportu')
    parts['preview.jpg'] = thumbnail(world)
    parts['manifest.json'] = encode(dict(format=FORMAT,generator=ENGINE,project=name,
        info=metadata(**details),requires=deps,sha256=checksums(parts)))
    for k,v in parts.items():
        require(len(v)<=LIMITS[k]*1024,f'Za duży plik {k}')
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        temp = Path(tmp)/'map.zip'
        with zipfile.ZipFile(temp,'w',zipfile.ZIP_DEFLATED,compresslevel=9) as archive:
            for k,v in parts.items():
                archive.writestr(k,v)
        read_map(temp)
        temp.replace(target)
    return target.stat().st_size


def read_map(file):
    require(file.stat().st_size<=24*1024**2,'Za duże archiwum')
    parts = {}
    with zipfile.ZipFile(file) as archive:
        for entry in archive.infolist():
            k = entry.filename
            require(k in LIMITS and k==entry.orig_filename and k not in parts,
                    'Nieznany lub powtórzony plik w paczce')
            require(entry.compress_type in (zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED)
                    and not entry.flag_bits & 1 and entry.file_size<=LIMITS[k]*1024,
                    f'Nieobsługiwany lub za duży plik {k}')
            parts[k] = archive.read(entry)
    require({'manifest.json','layout.json','preview.jpg'}<=parts.keys(),'Niepełna paczka')
    manifest = decode(parts.pop('manifest.json'))
    require(manifest.get('format')==FORMAT,'Nieobsługiwana wersja .bsrmap')
    require(manifest.get('generator') in (ENGINE,LEGACY),'Nieobsługiwana wersja generatora')
    if manifest['generator']==ENGINE:
        require('library' in manifest['requires'],'Brak wykazu biblioteki')
    require(manifest['sha256']==checksums(parts),'Niezgodne sumy kontrolne plików')
    buf = QBuffer()
    buf.setData(parts['preview.jpg'])
    buf.open(QIODevice.ReadOnly)
    reader = QImageReader(buf,b'jpeg')
    reader.setAutoDetectImageFormat(False)
    require(reader.size().toTuple()==(640,360) and not reader.read().isNull(),
            'Wymagana miniatura JPEG 640 × 360')
    route.destination(manifest['project'])
    manifest['info'] = metadata(**manifest['info'])
    for k in parts.keys()-{'preview.jpg'}:
        decode(parts[k])
    return manifest,parts


def import_map(package,name,*,private_root=None):
    manifest,parts = package
    require(checksums(parts)==manifest['sha256'],'Uszkodzona paczka')
    dest = route.destination(name)
    if private_root is not None:
        dest = private_root/name/'layout.json'
    require(not dest.parent.exists(),'Projekt już istnieje. Wybierz inną nazwę.')
    dest.parent.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=dest.parent.parent) as tmp:
        path = Path(tmp)/name/'layout.json'
        path.parent.mkdir()
        for k,f in layers(path).items():
            if k in parts:
                f.write_bytes(parts[k])
        if name!=manifest['project']:
            layout = decode(path.read_bytes())
            layout['name'] = name
            path.write_bytes(encode(layout))
        path.with_name(META).write_bytes(encode(manifest['info']))
        world,radius,deps = validate(path)
        expected = dict(manifest['requires'])
        actual = deps.pop('library')
        if manifest['generator']==ENGINE or 'library' in expected:
            asset_library.compare(expected.pop('library'),actual)
        require(deps==expected,'Niezgodny wykaz wymaganych zasobów')
        require(not dest.parent.exists(),'Projekt już istnieje')
        path.parent.rename(dest.parent)
    return dest,radius,world
