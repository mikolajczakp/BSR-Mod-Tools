"""Opt-in experiment. Never publish or replace an installed map here."""
import argparse
from pathlib import Path
import json
from time import perf_counter
import numpy as np
import export_world as E
import check_game_package

FIELD = 'field_detail'
MASK = 'SG_schoorsteen_A[h38nnxxxxxx'
ORIGINAL = 'FX_realschaduw_A[ha9nnxxxxxx'


class TerrainPass:
    """One tiled high frequency layer multiplied by a unique colour/lighting layer."""
    write_strip = staticmethod(E.texture)
    write_mask = staticmethod(E.atlas)

    def grain_texture(self,grain):
        return np.clip(np.rint(239+9*grain),205,255).astype('u1')

    def bake(self,tile,field,lo,hi,groups,maps,size):
        # Keep a generous spare margin and a fixed swatch for the distant apron.
        self.origin = lo
        self.scale = .95/(hi-lo)
        xy = field[:,:,:2].astype(float)
        tile(FIELD,field,self.project(xy),slice(None))
        self.mask = maps.pop(FIELD)
        if self.mask.shape!=(size,size,4):
            raise ValueError('Field shape')
        # A low-contrast periodic variation from the existing turf. Its neutral
        # chroma keeps snow, painted ground and unpainted turf on a single mesh.
        turf = E.pixels(E.S.texture(E.S.GRASS))[:,:,:3].astype('f4')
        grain = turf.mean(2)
        grain = (grain-grain.mean())/max(1.,grain.std())
        detail = self.grain_texture(grain)
        rgba = np.full((*detail.shape,4),255,'u1')
        rgba[:,:,:3] = detail[:,:,None]
        maps[FIELD] = rgba
        # Compensate for the mean attenuation of the modulating texture.
        rgb = self.mask[:,:,:3]
        rgb[:] = np.minimum(255,np.rint(rgb.astype('f4')*(255/detail.mean()))).astype('u1')
        edge = np.concatenate((rgb[55:60,60:-60].reshape(-1,3),rgb[-60:-55,60:-60].reshape(-1,3)))
        rgb[:40,:40] = np.median(edge,axis=0)
        data = groups[FIELD][0]
        x,y = data[:,0].copy(),data[:,1].copy()
        data[:,3] = (x+y)*.2357+2.03
        data[:,4] = (y-x)*.2357+3.68

    def project(self,xy):
        return .025+(xy-self.origin)*self.scale

    def uv2(self,key,xy):
        if key!=FIELD:
            return [E.T.LIT_UV]*len(xy)
        return self.project(xy).tolist()

    def bind(self,g,out,used,reserved,special,diffuse):
        # Only the experimental copy of the grass material changes. The path
        # length, material structure and every road/curb weather reference stay fixed.
        slot = E.S.GRASS
        if any(slot in E.G.mat_names(r) for r in g.mats):
            raise ValueError('Grass still used by a donor node')
        stem = diffuse(slot)
        if not stem or any(diffuse(n)==stem for n in used-{slot} if E.G.padded(n) in g.footer):
            raise ValueError('Grass slot collision')
        if MASK.lower() in reserved or diffuse('schoorsteen')!=MASK.lower():
            raise ValueError('Occupied secondary slot')
        for level in ('Maps_high','Maps_low'):
            for name in (stem,MASK):
                if not (E.scene.ROOT/'Data'/level/'real80'/(name+'.fsp')).is_file():
                    raise ValueError(name)
        token = E.G.padded(slot)
        start = g.footer.index(token)+len(token)
        old,new = ORIGINAL.encode(),MASK.encode()
        offset = g.footer.index(old,start,start+200)
        if len(old)!=len(new) or g.footer.count(token)!=1:
            raise ValueError('Unexpected donor footer')
        g.footer = g.footer[:offset]+new+g.footer[offset+len(old):]
        reserved.discard(stem)
        reserved.add(MASK.lower())
        special[FIELD] = slot
        self.write_mask(out,MASK,self.mask)
        del self.mask

    def info(self):
        return dict(version='5S.2D',mask=MASK,origin=self.origin.tolist(),scale=self.scale.tolist())


def build(name,target,variant,env=None):
    start = perf_counter()
    report = E.build(name,target,env,terrain_pass=TerrainPass() if variant=='detail' else None)
    middle = perf_counter()
    check_game_package.check(target,env)
    done = perf_counter()
    files = report['assets']['files']
    sizes = {k:(target/k).stat().st_size for k in files}
    bindings = report['visuals']['bindings']
    fields = {v[1].lower() for k,v in bindings.items() if k.startswith('field_')}
    if variant=='detail':
        fields.add(MASK.lower())
    row = dict(build_s=round(middle-start,3),check_s=round(done-middle,3),
               logical=sum(sizes.values()),unique=sum({files[k]:v for k,v in sizes.items()}.values()),
               field=sum(v for k,v in sizes.items() if Path(k).stem.lower() in fields),
               files=len(files),links=report['assets']['linked'])
    (target.parent/(variant+'.json')).write_text(json.dumps(row,indent=2),'utf8')
    print(variant,row)


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('variant',choices=['baseline','detail'])
    parser.add_argument('target',type=Path)
    parser.add_argument('--project',default='Oval_01')
    args = parser.parse_args()
    build(args.project,args.target/args.variant,args.variant)
