"""Editor-only V2 fields. Classic Layout and V1 files remain usable."""
from dataclasses import dataclass,replace
import math
import bsr_track_gen as T


@dataclass
class RoadLayout(T.Layout):
    left: float = 3.6
    right: float = 3.6
    radii: tuple = ()
    gaps: tuple = (None,None)
    fences: tuple = ()
    verges: tuple = ()
    surface: str = 'asphalt'
    fence_style: str = 'classic'
    fence_height: float = 1.2
    surfaces: tuple = ()
    fence_styles: tuple = ()
    fence_posts: bool = True

    def material(self,i):
        return self.surfaces[i] or self.surface

    def max_verges(self):
        return tuple(max([v]+[row[k] or v for row in self.verges])
                     for k,v in enumerate((self.left,self.right)))

    def gap(self,k):
        width = (self.left,self.right)[k]
        return self.gaps[k] if self.gaps[k] is not None else max(width*.8,width-T.SHOULDER_EXTRA)

    def corridor(self,axis,stations):
        from corridor import Corridor
        return Corridor(self,axis,stations)

    def effective(self,default):
        return [default if r is None else r for r in self.radii]

    def side_layouts(self):
        # Keep the original .6 m margin behind the fence. On very narrow
        # verges leave most of the available space between road and fence.
        return {sign:replace(self,fence_gap=self.gap(k)) for k,sign in enumerate((1,-1))}


def adapt(layout,metadata):
    default = T.deck_half(layout)-layout.width/2
    params = metadata.get('editor_profile',{})
    if not isinstance(params,dict):
        raise ValueError('Nieprawidłowy profil V2.')
    left,right = params.get('left',default),params.get('right',default)
    radii = params.get('radii',[None]*len(layout.ctrl))
    if not all(type(v) in (float,int) and math.isfinite(v) and 0<v<=100 for v in (left,right)):
        raise ValueError('Nieprawidłowe szerokości poboczy.')
    if not isinstance(radii,list) or len(radii)!=len(layout.ctrl) or not all(
            r is None or (type(r) in (float,int) and .1<=r<=500) for r in radii):
        raise ValueError('Sprawdź promienie V2 i liczbę punktów.')
    gaps = params.get('gaps',[None,None])
    surface = params.get('surface','asphalt')
    surfaces = params.get('surfaces',[None]*len(radii))
    style = params.get('fence_style','classic')
    height = params.get('fence_height',1.2)
    if type(height) not in (int,float) or not .3<=height<=4:
        raise ValueError('Wysokość płotu musi wynosić od 0,30 do 4 m')
    options = ('classic','timber','rail','stripe','ranch','mesh')
    styles = params.get('fence_styles',[[None,None] for _ in radii])
    posts = params.get('fence_posts',True)
    if not (isinstance(posts,bool) and isinstance(styles,list) and len(styles)==len(radii)
            and all(isinstance(pair,list) and len(pair)==2 and
                    all(x is None or x in options for x in pair) for pair in styles)):
        raise ValueError('Nieprawidłowe ogrodzenia odcinków')
    if style not in options:
        raise ValueError('Nieznany typ ogrodzenia')
    if not (surface in ('asphalt','gravel','grass','sand') and isinstance(surfaces,list) and len(surfaces)==len(radii)
            and all(s in (None,'asphalt','gravel','grass','sand') for s in surfaces)):
        raise ValueError('Sprawdź nawierzchnie odcinków V2.')
    verges = params.get('verges',[[None]*4]*len(radii))
    if not (isinstance(verges,list) and len(verges)==len(radii) and
            all(isinstance(row,list) and len(row)==4 and all(v is None or
                (type(v) in (float,int) and (.1 if k<2 else .02)<=v<=100)
                for k,v in enumerate(row)) for row in verges)):
        raise ValueError('Nieprawidłowe ustawienia poboczy przy punktach.')
    for row in layout.crossings:
        if not isinstance(row,dict) or any(type(row.get(k)) is not int for k in ('a','b')):
            raise ValueError('Nieprawidłowe punkty przecięcia.')
        for key,lo,hi in [('clearance',.8,10),('ramp',0,90)]:
            if key in row and not (type(row[key]) in (int,float) and lo<=row[key]<=hi):
                raise ValueError('Nieprawidłowe parametry mostu.')
    fences = params.get('fences',[[None,None,True,True]]*len(radii))
    def valid(v):
        return v is None or (type(v) in (float,int) and .05<=v<=100)
    if not (isinstance(gaps,list) and len(gaps)==2 and all(map(valid,gaps)) and
            isinstance(fences,list) and len(fences)==len(radii) and
            all(isinstance(row,list) and len(row)==4 and all(map(valid,row[:2]))
                and all(type(b) is bool for b in row[2:]) for row in fences)):
        raise ValueError('Sprawdź odległości płotów i liczbę odcinków.')
    return RoadLayout(**vars(layout),left=round(left,6),right=round(right,6),radii=tuple(radii),
                      gaps=tuple(gaps),fences=tuple(map(tuple,fences)),verges=tuple(map(tuple,verges)),
                      surface=surface,surfaces=tuple(surfaces),fence_style=style,fence_height=height,
                      fence_styles=tuple(map(tuple,styles)),fence_posts=posts)
