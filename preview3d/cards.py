"""5H.1 cutouts. Stable names keep projects independent of later favorite changes."""
from dataclasses import dataclass
from functools import lru_cache
import math
import numpy as np
import texture_index as index

CUT = .35


@dataclass(frozen=True)
class Card:
    slug: str
    label: str
    path: str
    width: float
    height: float
    tris = ((0,1,2),(0,2,3))

    @property
    def bounds(self):
        return self.width,0.,self.height

    @lru_cache(maxsize=None)
    def pixels(self):
        w,h,_,rgba = index.decode((index.SOURCE/self.path).read_bytes())
        return rgba.reshape(h,w,4)

    @lru_cache(maxsize=None)
    def base(self):
        if not self.slug.startswith('tent_'):
            return 0.
        mask = self.pixels()[:,:,3]>=255*CUT
        # Ignore transparent padding and isolated guy ropes.
        rows = mask[:,mask.any(0)].argmax(axis=0)
        return (np.median(rows)+1)/len(mask) if rows.size else 0.

    def mesh(self,item,camera=None):
        # UV origin at the base of the FSP. Mirror the GL pose for picking.
        uv = np.array([(0,0),(1,0),(1,1),(0,0),(1,1),(0,1)],dtype='f4')
        x = (uv[:,0]-.5)*self.width*item.scale
        z = (uv[:,1]-self.base())*self.height*item.scale
        a = math.radians(item.angle)
        right = np.array([math.cos(a),math.sin(a),0])
        up = np.array([0.,0.,1.])
        if camera is not None:
            if item.facing:
                right = camera.right
            if camera.top:
                up = np.array([-right[1],right[0],0.])
            elif item.facing:
                up = np.cross(right,camera.forward)
        result = np.zeros((6,9),dtype='f4')
        result[:,5:8] = (item.x,item.y,item.z)
        result[:,8] = x
        result[:,3:5] = uv
        result[:,:3] = result[:,5:8]+x[:,None]*right+z[:,None]*up
        if camera is not None and camera.top:
            result[:,2] += .04
        return result

    def opaque(self,mesh,point):
        u,v = mesh[1,:3]-mesh[0,:3],mesh[5,:3]-mesh[0,:3]
        delta = point-mesh[0,:3]
        rgba = self.pixels()
        h,w = rgba.shape[:2]
        x = int(np.clip(w*(delta@u)/(u@u),0,w-1))
        y = int(np.clip(h*(delta@v)/(v@v),0,h-1))
        return rgba[y,x,3]>=255*CUT


CARDS = {}
for name in ('Adelaar','Blizzard','DesertSunrise','Ferret','Mountain','Utah4'):
    key = 'tent_'+name.lower()
    CARDS[key] = Card(key,'Namiot · '+name,'baanbreker/GE_'+key+'.fsp',3.6,1.8)
CARDS['tree_mbc'] = Card('tree_mbc','Drzewo · MBC','de_sluis/BO_mbc_A.fsp',4.,8.)
CARDS['tree_oak'] = Card('tree_oak','Dąb · Real80','real80/BO_eik_6mx6m_B[h99anxxxxxx.fsp',6.,6.)
