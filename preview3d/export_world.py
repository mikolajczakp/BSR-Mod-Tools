"""5O.2 – stage and validate one saved World V2 project for Custom Track."""
from collections import Counter,defaultdict
from dataclasses import replace,asdict
import world_assets
import argparse
import json
import re
import struct
from uuid import uuid4

import numpy as np
import scene
import scenery as S
import route
import sculpt
import placements as P
import asset_library as assets
import landscape as L
import export_collision
import track_details
import world_quality
import surface_grip
import native_wet_lab as wet
import environment
import bsr_fsp as FSP
import bsr_reverse

T,G = scene.v1,S.G
BASE = scene.ROOT/'!Backup_oem'/'Data'/'Tracks'


def pixels(tex):
    w,h,raw,_ = tex
    return np.frombuffer(raw,'u1').reshape(h,w,4)


def resize(image,h,w):
    y,x = image.shape[:2]
    return image[(np.arange(h)*y//h)[:,None],np.arange(w)*x//w]


def atlas_packets(raw,bpp=4):
    """Pack 128-pixel blocks independently, keeping the DX7 FSP packet format."""
    data = np.frombuffer(raw, f'V{bpp}').reshape(-1,128)
    result = bytearray()
    for offset in range(0,len(data),1024):
        x = data[offset:offset+1024]
        same = x[:,1:] == x[:,:-1]
        # A run starts at its first equal pair. Literals resume after its last pixel.
        heads = np.ones(x.shape, dtype=bool)
        heads[:,1:-1] = ~same[:,:-1] & (same[:,1:] | np.pad(same[:,:-2],((0,0),(1,0))))
        heads[:,-1] = ~same[:,-1] & same[:,-2]
        start = np.flatnonzero(heads)
        lengths = np.diff(np.append(start,x.size))
        repeat = np.pad(same,((0,0),(0,1))).ravel()[start]
        sizes = np.where(repeat,1,lengths)*bpp
        end = np.cumsum(sizes+1)
        out = np.empty(end[-1],dtype='u1')
        header = end-sizes-1
        out[header] = (lengths-1) | (repeat.astype('u1')<<7)
        payload = np.ones(out.size,dtype=bool)
        payload[header] = False
        out[payload] = x[np.pad(~same,((0,0),(1,0)),constant_values=True)].view('u1')
        result.extend(out)
    return result


def atlas(out,stem,image):
    from bsr_crypto import BSR_XOR_KEY
    for level in ('Maps_high','Maps_low'):
        if level=='Maps_low':
            image = image.reshape(1024,2,1024,2,4).mean(axis=(1,3),dtype='f4').astype('u1')
        h,w = image.shape[:2]
        raw = image[:,:,[2,1,0,3]].tobytes()
        packets = np.frombuffer(atlas_packets(raw),'u1')
        def transform(a):
            n = len(a)//16*16
            key = np.frombuffer(BSR_XOR_KEY,'u1')
            a[:n].reshape(-1,16)[:] ^= key
            a[n:] ^= key[:len(a)-n]
        transform(packets)
        file = out/level/'real80'/(stem+'.fsp')
        file.parent.mkdir(exist_ok=True,parents=True)
        file.write_bytes(struct.pack('<5I',w,h,11,1,packets.size)+packets.tobytes())
        check = np.fromfile(file,dtype='u1',offset=20)
        transform(check)
        if FSP._rle_decode(check.tobytes(),4,w*h)!=raw:
            raise ValueError(stem)


def texture(out,stem,image):
    # DX7 texture sizes, row zero corresponds to V=0.
    h,w = [max(4,1<<(n-1).bit_length()) for n in image.shape[:2]]
    if (h,w)==(2048,2048):
        atlas(out,stem,image)
        return
    rgba = resize(image,h,w)
    raw = rgba[:,:,[2,1,0,3]].tobytes()
    data = assets.encoded.encode(w,h,raw)
    for level in ('Maps_high','Maps_low'):
        file = out/level/'real80'/(stem+'.fsp')
        file.parent.mkdir(exist_ok=True,parents=True)
        file.write_bytes(data)
    if FSP.decode_fsp_to_rgba(file)!=(w,h,11,rgba.tobytes()):
        raise ValueError(stem)


def rail_core(mesh):
    """Opaque inner band writes depth. The whole fence retains its cutout edges."""
    quads = mesh.reshape(-1,6,9)
    top = quads[:,[0,1],:5]
    bottom = quads[:,[5,2],:5]
    # Rail texture covers columns 16..137 of 192. Skip cropped bridge spans.
    keep = (top[:,:,3]<19/192).all(axis=1)
    top,bottom = top[keep],bottom[keep]
    def at(u):
        return top+(bottom-top)*((u-top[:,:,3:4])/(1-top[:,:,3:4]))
    return np.concatenate((at(19/192),at(135/192)),axis=1)[:,[0,1,3,0,3,2]].reshape(-1,5)


def batches(world,items,env,terrain_pass=None):
    from bake_world import bake
    groups = defaultdict(list)
    maps = {}
    paint = world.paint
    car = bake(world,items,env,groups,maps,terrain_pass=terrain_pass)
    if paint.water.any():
        # Limit the surface to painted runs even on drivers without alpha testing.
        n = np.random.default_rng(7).normal(0,5,(128,128,1))
        maps['water'] = np.clip(n+[62,135,155,300],0,255).astype('u1')
        for y,row in enumerate(paint.water[:,:,0]>46):
            edges = np.flatnonzero(np.diff(np.r_[False,row,False]))
            for a,b in edges.reshape(-1,2):
                xy = np.array([(a,y),(b,y),(b,y+1),(a,y),(b,y+1),(a,y+1)])*paint.step+paint.origin
                groups['water'].append(np.column_stack((xy,np.full(6,paint.level),xy/5)))
    for (_,key),mesh in world.pack.groups.items():
        groups[key].append(mesh[:,:5])
        if key=='barrier/rail':
            groups['rail_core'].append(rail_core(mesh))
        if key.startswith('barrier/') or key=='post':
            maps[key] = pixels(assets.material(assets.surface_id(key)))
    surface = P.Surface(world)
    axis = world.axis
    road = np.array([axis.pos(t) for t in np.arange(0,axis.length,.5)])
    for item in items:
        item = surface.ground(item)
        model = item.model
        if item.facing:
            delta = road-[item.x,item.y]
            x,y = delta[np.argmin((delta**2).sum(1))]
            item = replace(item,angle=float(np.degrees(np.arctan2(x,-y))))
        mesh = assets.mesh(item)
        if model in L.STATIC:
            first = 0
            for asset_id,key,part in assets.slots(model,item.sponsor):
                chunk = mesh[first:first+len(part)]
                first += len(part)
                if key.startswith('kruin') or key=='needles':
                    # Crossed crowns remain visible side-on without the editor shader.
                    other = chunk.copy()
                    dx,dy = (chunk[:,:2]-chunk[:,5:7]).T
                    other[:,:2] = chunk[:,5:7]+np.column_stack((-dy,dx))
                    groups[key].append(other[:,:5])
                groups[key].append(chunk[:,:5])
                if key in maps or key in ('stam','lantaren','kruin3','kruin4'):
                    continue
                maps[key] = pixels(assets.material(asset_id))
        else:
            groups[model].append(mesh[:,:5])
            if model not in maps:
                maps[model] = pixels(assets.material(next(assets.slots(model))[0]))
    return groups,maps,car

def check_surface(world,g):
    """Compare decoded visual triangles, including repeats, against the FST input."""
    def key(tri):
        return tuple(sorted(map(tuple,tri)))
    need = Counter(key(t) for t in world.data[:,:,:3])
    for (layer,material),vals in world.pack.groups.items():
        if layer=='fence' and material!='post':
            need.update(key(t) for t in vals[:,:3].reshape(-1,3,3))
    for rec in g.meshes:
        m = G.decode_mesh(rec)
        if len(m['tris']):
            need.subtract(key(t) for t in np.array(m['pos'])[m['tris']])
    if +need:
        raise ValueError('FSO nie zawiera całej geometrii podłoża i płotów')




def geometry(world,items,out,env,terrain_pass=None):
    groups,maps,car = batches(world,items,env,terrain_pass)
    thickness = track_details.deck(world,groups,maps)
    track_details.panorama(world,env,groups,maps)
    g = G.GeomFso.load(BASE/'real80_high.fso')
    node,template,record = T._template(g,T.FENCE_NODES)
    names = {name for rec in g.mats for name in G.mat_names(rec)}
    g.remove([nm for i,nm in enumerate(g.names())
              if G.node_type(g.nodes[i])==6 and nm not in T.PROTECTED])
    # Reuse only unused diffuse slots. Preserve sizes, offsets and material names.
    pool = ('dennis_m esger_m jeroen_m joea_m joeb_m joec_m kaspar_m marcel_m marcus_m '
            'mattijs_m michiel_m miriam_m nico_m olaf_m olivier_m patrick_m rik_m vincent_m wart_m '
            'golfplaat schutting stoep_m strook_m tafel torenre80 voetpad_m '
            'stoelmat schoorsteen torenpaal podium plank_m lantaarnpaalLO buckett HWingangmat '
            'EikA mast mastlijnen overgang_m 0401 0402 0403 0404').split()
    pool += ['Material #'+str(i) for i in (1,103,161,162,169,170,171,2)]
    used = set(groups)|{n for rec in g.mats for n in G.mat_names(rec)}
    # Keep stock resource paths. New basenames never reached the game's file
    # redirector in 5O.2. Also exclude shared paths still in use by another mesh.
    def diffuse(name):
        token = G.padded(name)
        if token not in g.footer:
            return None
        path = g.footer.split(token,1)[1].split(b'\0',1)[0].lower()
        if b'\\real80\\' in path and path.endswith(b'.tga'):
            return path.split(b'\\')[-1][:-4].decode('ascii')

    # Reserve both dual-texture materials for the wet road and shoulders.
    # The curb itself gets a separate diffuse slot before optional details.
    used.discard('curb_m')
    special = {'needles':'kruin1','mountains':'0403','forest':'0404',
               'road':S.ROAD,'verge':'curb_m'}
    reserved = {diffuse(n) for n in names & used}
    if terrain_pass is not None:
        terrain_pass.bind(g,out,used,reserved,special,diffuse)
    if getattr(terrain_pass,'seasonal',False):
        from race_weather import foliage
        season = 'Zima' if env.is_winter else env.season
        for key in ('needles','forest'):
            if key in maps:
                maps[key] = foliage(maps[key],season,key=='needles')
        if season!='Lato':
            for key in ('kruin3','kruin4'):
                if key in groups:
                    stem = diffuse(key)
                    if not stem or stem!=S.texture(key)[3].lower().removesuffix('.fsp'):
                        raise ValueError('Niezgodny materiał drzewa '+key)
                    texture(out,stem,foliage(pixels(S.texture(key)),season))
                    reserved.add(stem)
    for key,n in special.items():
        if key in maps:
            stem = diffuse(n)
            if not stem or stem in reserved:
                raise ValueError(f'Zajęty materiał {n}')
            reserved.add(stem)
    def candidates():
        for n in pool:
            if n not in names or n in used:
                continue
            stem = diffuse(n)
            if not stem or stem in reserved:
                continue
            if all((scene.ROOT/'Data'/level/'real80'/(stem+'.fsp')).is_file()
                   for level in ('Maps_high','Maps_low')):
                reserved.add(stem)
                yield n,stem

    slots = iter(list(candidates()))
    assigned = {}
    for key,image in maps.items():
        if key in special:
            slot = special[key]
            stem = diffuse(slot)
        else:
            slot,stem = next(slots,(None,None))
        if not slot:
            raise ValueError('Za dużo różnych tekstur dla REAL80')
        assigned[key] = (slot,stem)
        if terrain_pass is not None and key in ('road','verge'):
            terrain_pass.write_strip(out,stem,image)
        else:
            texture(out,stem,image)
    # Spare diffuse slots avoid the donor's additional weather shadow pass.
    for key in ('curb_m','pilon','paal','stoponder_m'):
        if key not in groups or key in assigned:
            continue
        slot,stem = next(slots,(None,None))
        if not slot:
            if key=='curb_m':
                raise ValueError('Brak wolnego materiału krawężnika')
            break
        image = pixels(assets.material(assets.surface_id(key))).copy()
        rgb = image[:,:,:3].astype('f4')/255.
        image[:,:,:3] = np.rint(255.*np.power(rgb,.82)).astype('u1')
        assigned[key] = (slot,stem)
        texture(out,stem,image)
    lm = T.lightmap_uv_fn(world.axis.corridor.layout,world.axis)
    reflected={}
    total = 0
    def is_fence(key):
        return key=='hekwerkfull' or key.startswith('barrier/')

    for key in sorted(groups,key=is_fence):
        parts = groups[key]
        source = 'barrier/rail' if key=='rail_core' else key
        name = assigned.get(source,(source,None))[0]
        if name not in names:
            raise ValueError(key)
        faces = np.concatenate(parts).reshape(-1,3,5)
        if not np.isfinite(faces).all():
            raise ValueError(key)
        for start in range(0,len(faces),9000):
            tri = faces[start:start+9000]
            a,b,c = tri[:,:,:3].transpose(1,0,2)
            norm = np.cross(b-a,c-a)
            length = np.linalg.norm(norm,axis=1)
            valid = length>1e-10
            if not valid.any():
                continue
            norm = norm[valid]/length[valid,None]
            if key=='curb_m':
                norm[norm[:,2]<0] *= -1
            elif key in ('pilon','post','paal','stoponder_m'):
                norm[:,2] = np.maximum(.55,norm[:,2])
                norm /= np.linalg.norm(norm,axis=1)[:,None]
            flat = tri[valid].reshape(-1,5)
            pos = flat[:,:3].tolist()
            uv2 = [lm(x,y) for x,y,z in pos] if name in (S.ROAD,'curb_m') else None
            if name==S.GRASS:
                uv2 = ([T.LIT_UV]*len(pos) if terrain_pass is None
                       else terrain_pass.uv2(key,flat[:,:2]))
            indices = [(j,j+1,j+2) for j in range(0,len(pos),3)]
            if not key.startswith('field_') and key not in ('road','verge',S.ROAD,'gravel','water','curb_m','mat_alutapecheck','mat_startstreep'):
                indices += [(c,b,a) for a,b,c in indices]
            mesh = G.build_mesh(template,pos,np.repeat(norm,3,axis=0).tolist(),flat[:,3:5].tolist(),uv2,indices)
            if is_fence(key) and T.FENCE_NO_ZWRITE:
                mesh = G.with_flags(mesh,set_bits=G.MESH_NO_ZWRITE)
            if not key.startswith('field_') and key not in ('road','verge',S.ROAD,S.GRASS,
                    'water','curb_m','mat_alutapecheck','mat_startstreep','concrete','wild'):
                reflected[len(g.meshes)]=key
            g.add(f'm_v2_{len(g.meshes):04}',mesh,G.mat_record([name],record),node)
            total += len(indices)
    count,extra=wet.reflect(g,reflected,world.data[world.data[:,0,3]<.5,:,:3])
    total+=extra
    raw = g.serialize()
    parsed = G.GeomFso.parse(raw)
    if G.check(parsed) or parsed.serialize()!=raw:
        raise ValueError(G.check(parsed))
    check_surface(world,parsed)
    for lod in T.LODS:
        (out/f'real80_{lod}.fso').write_bytes(raw)
    return dict(triangles=total,meshes=len(g.meshes),textures=len(maps),bindings=assigned,native_reflections=count,
                deck_thickness=thickness,piers=len(list(track_details.piers(world)))),car


def export_sky_domes(out,env):
    """Export the chosen sky texture (color-graded for season, daytime, clouds, storm) into real80 sky dome slots."""
    if not env.enabled:
        return
    def load_dome(code):
        img = assets.backdrop(f'do_{code}_512.fsp').astype('f4')
        h,w = img.shape[:2]
        if (h,w)==(512,512):
            img = img.reshape(256,2,256,2,4).mean(axis=(1,3))
        return img
    base = load_dome(env.sky)
    clouds = load_dome('C2')
    tint,_ = env.colors()
    tint_arr = np.array(tint,dtype='f4')

    def grade(cloud_mix):
        rgb = (base[:,:,:3]*(1.-cloud_mix)+clouds[:,:,:3]*cloud_mix)*tint_arr
        if env.sky in ('E2B2','E2B'):
            rgb *= np.array([.48,.53,.62],dtype='f4')
        out_rgba = np.empty((base.shape[0],base.shape[1],4),dtype='u1')
        out_rgba[:,:,:3] = np.clip(np.rint(rgb),0,255).astype('u1')
        out_rgba[:,:,3] = 255
        return out_rgba

    main_dome = grade(env.clouds/100.)
    cloudy_dome = grade(max(env.clouds/100.,.62))
    texture(out,'DO_dome02',main_dome)
    texture(out,'DO_dome07_A[haannxxxxxx',main_dome)
    texture(out,'DO_dome03_A[haannxxxxxx',cloudy_dome)


def build(name,out,env=None,*,terrain_pass=None,source=None):
    path,radius = source or next((p,r) for n,p,r in route.catalogue() if n==name)
    files = route.paths(path,name)
    world = sculpt.Terrain(scene.load(path,2,radius),files[2]).world
    items = P.Document(files[0]).items
    axis = world.axis
    layout = axis.corridor.layout
    if layout.donor!='real80':
        raise ValueError(layout.donor)
    out.mkdir(parents=True)
    if env is None:
        env = environment.Settings(files[1]).value
    raw,stats = export_collision.build(world,items,env.physics)
    grip = surface_grip.encode(world,env)
    wheels = surface_grip.wheel_effects(env)
    if wheels is not None:
        (out/surface_grip.WHEELS).write_bytes(wheels)
    if grip is not None:
        (out/surface_grip.FILE).write_bytes(grip)
    else:
        (out/'world_fx.bin').write_bytes(surface_grip.fx_map(world))
    dust = surface_grip.dust_map(world,env)
    if dust is not None:
        (out/surface_grip.DUST).write_bytes(dust)
    for lod in T.LODS:
        (out/f'real80_{lod}.fst').write_bytes(raw)
    if axis.bridge_zones:
        (out/'bamms_ground3d.txt').write_text('V2 bridge\n',encoding='ascii')
    T.set_gates(layout.gates)
    T.GATE_SHIFT = T.compute_gate_shifts(layout,axis)
    if not np.allclose(world.gates,[T.gate_s(axis.length,i) for i in range(1,T.GATES)]):
        raise ValueError('Bramki V2')
    meta = T.build_meta(layout,axis,BASE/'real80_meta.fso')
    width = track_details.start_gate(meta,world)
    dst = out/'real80_meta.fso'
    dst.write_bytes(meta.serialize())
    rev = out/'real80_meta_rev.fso'
    bsr_reverse.reverse_track_meta(dst,rev,update_bin=False)
    for file in (dst,rev):
        data = file.read_bytes()
        if T.M.MetaFso.parse(data).serialize()!=data:
            raise ValueError(file)
    log = T.write_minimap(scene.ROOT,layout,axis,BASE.parent,out)
    from bake_world import scale_car_mask
    visuals,car = geometry(world,items,out,env,terrain_pass)
    if terrain_pass is not None:
        visuals['experimental_terrain'] = terrain_pass.info()
    if getattr(terrain_pass,'conditions',None):
        from race_weather import publish
        visuals['climate'] = publish(out,terrain_pass.conditions)
    export_sky_domes(out,env)
    visuals.update(car_shadow=env.car_shadow,ground_shadow=env.ground_shadow,
                   season=env.season,landscape=env.landscape,daytime=env.daytime,sky=env.sky)
    log += T.write_shadowmaps(layout,axis,BASE.parent,out,car_mask=scale_car_mask(car,env.car_shadow),
                              light_mask=scale_car_mask(car,env.ground_shadow))
    road_data=world.data[world.data[:,0,3]<.5]
    visuals.update(wet.maps(out,road_data[:,:,:3],T.shadow_frame(axis,layout),T.LIGHTMAP_FILES,
                            snow_kinds=road_data[:,0,3] if env.is_winter else None))
    report = dict(name=name,objects=len(items),length=axis.length,grid=len(meta.find('grid')),
                  ai=len(meta.find('ai_line')),gates=T.GATES,start_width=width,warnings=[s for s,_ in world.warnings],
                  visuals=visuals,collision=stats,quality=world_quality.quality(world,stats),
                  grip=surface_grip.values(env),log=log,environment=asdict(env),
                  library=assets.describe(world,items,env),assets=world_assets.compact(out))
    world_assets.verify(out,report)
    (out/'world.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),'utf8')
    return report


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('project')
    parser.add_argument('--install-as')
    args = parser.parse_args()
    target = None
    if args.install_as:
        if not re.fullmatch('[a-zA-Z0-9_-]{1,24}',args.install_as):
            parser.error('Nazwa Custom Track')
        target = scene.ROOT/'CustomTracks'/args.install_as
        if target.exists():
            raise FileExistsError(target)
    stage = scene.ROOT/'BSR_Diagnostics'/'5o2'/uuid4().hex
    print(stage,flush=True)
    print(build(args.project,stage))
    if target:
        stage.rename(target)
        print(target)
