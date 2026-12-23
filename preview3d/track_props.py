"""Static props assembled from local HIGH scenes, with track-scoped materials."""
from dataclasses import dataclass
from functools import lru_cache
import re
import numpy as np
import scenery as S


@dataclass(frozen=True)
class Asset:
    slug: str
    label: str
    track: str
    nodes: tuple
    group: int

    @property
    def bounds(self):
        return load(self.slug)[1]


GROUPS = ('Tory BSR · Padok','Tory BSR · Zabudowa','Tory BSR · Przemysł')
ASSETS = {}


def register(group,track,key,label,*nodes):
    slug = 'bsr_'+key
    ASSETS[slug] = Asset(slug,label,track,nodes,group)


register(0,'mach','podium','Podium zawodników','podium_C')
register(0,'de_sluis','car','Samochód RC · MBC','autoMBC')
register(0,'de_sluis','arcade','Automat do gier','arcadecabinet')
register(0,'Velodrome','pit','Boksy serwisowe','pit_trackside_base','pit_trackside_top')
register(0,'Velodrome','tower','Wieża sędziowska','torenvis_base','torenvis_top')
register(0,'Velodrome','drum','Beczka','oliedrum01')
register(0,'evmc','snacks','Bar z frytkami','patatkraam')
register(1,'real80','camp','Domek kempingowy','stacaravan')
register(1,'mach','shed','Szopa','schuurtje')
register(1,'mach','club','Klub torowy','kantine')
register(1,'KZS','hut','Pawilon','HU_arcadekantoor00')
register(2,'KZS','warehouse','Hala magazynowa','HU_loods_B')
register(2,'KZS','tank','Czerwony zbiornik','TO_opslagtank01')
register(2,'KZS','tanks','Zespół zbiorników','TO_gastanks')
register(2,'KZS','cabin','Kontener piętrowy','TO_containerhuis01')
register(2,'de_sluis','container','Kontener','container')


@lru_cache(maxsize=2)
def source(track):
    return S.G.GeomFso.load(S.DATA/'Tracks'/(track+'_high.fso'))


def material(footer,track,name):
    # Old exporters stored absolute paths, bare filenames or "maps KZS".
    # Only use the basename and the known track directory.
    for m in re.finditer(re.escape(name.encode('latin1')+b'\0'),footer):
        if m.start()%4:
            continue
        start = (m.end()+3)&~3
        path = footer[start:start+400].split(b'\0',1)[0].decode('latin1')
        leaf = path.replace('\\','/').split('/')[-1]
        if leaf.lower().endswith('.tga') and ':' not in leaf:
            return track+'/'+leaf[:-4]+'.fsp'
    raise ValueError(f'{track} · brak tekstury {name}')


@lru_cache(maxsize=48)
def texture(key):
    if key=='panel/graphite':
        return 1,1,bytes((44,47,63,255)),key
    w,h,_,raw = S.FSP.decode_fsp_to_rgba(S.DATA/'Maps_high'/key)
    return w,h,raw,key


def finish(slug,parts):
    # Original cameras could never see some rear faces. Recover those
    # surfaces locally, without modifying a source mesh or material.
    key,data = parts[0]
    faces = data.reshape(-1,3,9)
    if slug in ('bsr_club','bsr_container'):
        axis = 0 if slug=='bsr_club' else 1
        mask = np.ptp(faces[:,:,1-axis],axis=1)>2
        mask &= faces[:,:,axis].min(axis=1)>=-.001
        back = faces[mask,::-1].copy()
        back[:,:,axis] *= -1
        parts[0] = key,np.concatenate((data,back.reshape(-1,9)))
    elif slug=='bsr_car':
        # Drop the flat black base that sat on the original display pole.
        parts[0] = key,faces[faces[:,:,2].max(axis=1)>.01].reshape(-1,9)
    elif slug=='bsr_arcade':
        # Back of the cabinet follows the two edges of the side panels.
        rear = np.zeros((6,9),dtype='f4')
        rear[:,:3] = [(x,y,z) for y,z in ((.5041,0),(.5041,1.6),(.4268,1.95)) for x in (-.4,.4)]
        parts.append(('panel/graphite',rear[[0,2,1,1,2,3,2,4,3,3,4,5]]))
    # Undo the original track placement so edges align at zero rotation.
    angle = {'bsr_snacks':30,'bsr_shed':25}.get(slug,0)
    if angle:
        c,s = np.cos(np.radians(angle)),np.sin(np.radians(angle))
        for _,a in parts:
            a[:,:2] = a[:,:2]@np.array([[c,s],[-s,c]])


@lru_cache(maxsize=None)
def load(slug):
    asset = ASSETS[slug]
    g = source(asset.track)
    groups = {}
    pack = S.Pack()
    for node in asset.nodes:
        j = g.mesh_of(g.find('m_'+node))
        if j>=len(g.meshes) or j>=len(g.mats):
            raise ValueError(f'{asset.track} · brak siatki {node}')
        for name,part in S.part_data(g.meshes[j],g.mats[j],pack):
            if not np.isfinite(part).all() or part[:,5:].any() or pack.fixes['uv']:
                raise ValueError(f'{asset.track} · nieobsługiwana siatka {node}')
            key = material(g.footer,asset.track,name)
            texture(key)
            groups.setdefault(key,[]).append(part)
    parts = [(key,np.concatenate(rows)) for key,rows in groups.items()]
    xyz = np.concatenate([a[:,:3] for _,a in parts])
    lo,hi = xyz.min(0),xyz.max(0)
    anchor = (lo+hi)*.5
    anchor[2] = lo[2]
    for _,a in parts:
        a[:,:3] -= anchor
    finish(slug,parts)
    return parts,tuple(map(float,np.ptp(np.concatenate([a[:,:3] for _,a in parts]),axis=0)))
