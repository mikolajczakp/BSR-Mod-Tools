"""Shared pre-export measurements and mask inspection for World V2."""
import base64
import json
import numpy as np
import scene
import track_details

T = scene.v1


def quality(world,stats):
    axis = world.axis
    cor = axis.corridor
    half,limit = T.ai_widths(axis)
    warnings = [s for s,_ in world.warnings]
    piers = len(list(track_details.piers(world)))
    if axis.bridge_zones and not piers:
        warnings.append('Brak miejsca na podpory poza dolną drogą.')
    if world.gap is not None and world.gap<.55:
        warnings.append('Prześwit mostu poniżej 55 cm.')
    if not stats['physics'] and (stats['gravel_as_road'] or stats['sand_as_road']):
        materials = ' i '.join(name for name,key in [('szuter','gravel_as_road'),('piasek','sand_as_road')] if stats[key])
        warnings.append(f'Klasyczny eksport bez fizyki nawierzchni · {materials} jak asfalt (FST 3).')
    return dict(width=cor.half*2,ai_width=half*2,ai_limit=limit,piers=piers,
                clearance=None if world.gap is None else float(world.gap)-min(.14,max(0.,world.gap-.55)),
                warnings=warnings)


def review(name):
    import export_world as E
    import bake_world
    import environment as settings
    path,radius = next((p,r) for n,p,r in E.route.catalogue() if n==name)
    objects,environment,terrain = E.route.paths(path,name)
    world = E.sculpt.Terrain(scene.load(path,2,radius),terrain).world
    items = E.P.Document(objects).items
    env = settings.Settings(environment).value
    _,stats = E.export_collision.build(world,items,env.physics)
    q = quality(world,stats)
    mask = bake_world.scale_car_mask(bake_world.bake(world,items,env,{},{},mask_only=True),env.car_shadow)
    n,scale,x,y = T.shadow_frame(world.axis,world.axis.corridor.layout)
    xy = np.array([world.axis.pos(s)[:2] for s in world.axis.corridor.stations])
    line = (xy*scale+[x+.5,y+.5]).round(2).tolist()
    q.update(length=world.axis.length,objects=len(items),collision=stats,car=env.car_shadow,
             grip=E.surface_grip.values(env),
             ground=env.ground_shadow,n=n,mask=base64.b64encode(mask).decode(),line=line)
    return q


if __name__=='__main__':
    import sys
    print(json.dumps(review(sys.argv[1])))
