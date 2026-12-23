"""Compare actual exported ground buffers. Offscreen MODULATE simulation, no game."""
import argparse
import json
from pathlib import Path
import numpy as np
import moderngl as gl
from PySide6.QtGui import QImage
import terrain_lab_5s2d as lab
from check_assets_5s2 import atlas_pixels

E = lab.E
G = E.G
VERT = """
#version 330
in vec2 xy,uv,light;
out vec2 st,lm;
uniform vec2 center;
uniform float span;
void main(){gl_Position=vec4((xy-center)*2./span,0.,1.); st=uv; lm=light;}
"""
FRAG = """
#version 330
in vec2 st,lm;
out vec4 color;
uniform sampler2D diffuse,mask;
void main(){color=vec4(texture(diffuse,st).rgb*texture(mask,lm).rgb,1.);}
"""


def texture(ctx,file):
    with file.open('rb') as src:
        fmt = int.from_bytes(src.read(12)[8:12],'little')
    if fmt in (2,7):
        w,h,_,pixels = E.FSP.decode_fsp_to_rgba(file)
        tex = ctx.texture((w,h),4,pixels)
        tex.filter = (gl.LINEAR,gl.LINEAR)
        return tex
    w,h,fmt,_,pixels = atlas_pixels(file)
    assert fmt==11 and len(pixels)==4*w*h
    tex = ctx.texture((w,h),4,pixels)
    tex.swizzle='BGRA'
    tex.filter = (gl.LINEAR,gl.LINEAR)
    return tex


def parts(g,name):
    for mesh,mat in zip(g.meshes,g.mats):
        if G.mat_names(mat)==[name]:
            yield G.decode_mesh(mesh)


def render(folder,report,level,size,center,span):
    g = G.GeomFso.load(folder/'real80_high.fso')
    ctx = gl.create_standalone_context(require=330)
    prog = ctx.program(vertex_shader=VERT,fragment_shader=FRAG)
    prog['diffuse'].value=0
    prog['mask'].value=1
    prog['center'].value=tuple(center)
    prog['span'].value=span
    target = ctx.simple_framebuffer((size,size),components=4)
    target.use()
    target.clear(0,0,0,0)
    white = ctx.texture((1,1),4,bytes([255])*4)
    base = folder/level/'real80'
    dual = 'experimental_terrain' in report['visuals']
    mask = texture(ctx,base/(lab.MASK+'.fsp')) if dual else white
    layers = []
    for key,(slot,stem) in report['visuals']['bindings'].items():
        if not key.startswith('field_') and key not in ('road','verge'):
            continue
        uv2 = dual and key==lab.FIELD
        for mesh in parts(g,slot):
            if uv2 and not np.ptp(mesh['uv2'],axis=0).any():
                continue  # far apron
            xyz = np.asarray(mesh['pos'])
            layer = np.column_stack((xyz[:,:2],mesh['uv1'],mesh['uv2'] if uv2 else np.zeros((len(xyz),2))))
            faces = np.array(mesh['tris'])
            layers.append((key,stem,uv2,layer[faces].astype('f4'),xyz[faces][:,:,2].mean(1)))
    # Draw terrain first, then verge and road. Bridge triangles last.
    snapshots = []
    for group in ('field','verge','road'):
        for key,stem,uv2,faces,z in layers:
            if key.split('_')[0]!=group:
                continue
            tex = texture(ctx,base/(stem+'.fsp'))
            tex.use(0)
            (mask if uv2 else white).use(1)
            buf = ctx.buffer(faces[np.argsort(z)].tobytes())
            vao = ctx.vertex_array(prog,[(buf,'2f 2f 2f','xy','uv','light')])
            vao.render()
            vao.release()
            buf.release()
            tex.release()
        if group!='verge':
            snapshots.append(np.frombuffer(target.read(components=4),'u1').reshape(size,size,4)[::-1].copy())
    assert ctx.error=='GL_NO_ERROR'
    if dual:
        mask.release()
    white.release()
    target.release()
    prog.release()
    ctx.release()
    return snapshots


def save(file,images):
    image = np.ascontiguousarray(np.hstack(images))
    h,w = image.shape[:2]
    assert QImage(image.data,w,h,4*w,QImage.Format_RGBA8888).save(str(file))


def compare(root):
    folders = [root/s for s in ('baseline','detail')]
    a,b = reports = [json.loads((p/'world.json').read_bytes()) for p in folders]
    va,vb = [r['visuals'] for r in reports]
    fa,fb = [r['assets']['files'] for r in reports]
    assert a['environment']==b['environment'] and a['library']==b['library']
    for k in ('triangles','native_reflections','spray_pixels','crossing_pixels'):
        assert va[k]==vb[k]
    for k,v in fa.items():
        if not k.endswith(('.fsp','_high.fso','_mid.fso','_low.fso')) or any(s in k.lower() for s in ('shadowmap','spraymap','realschaduw')):
            assert v==fb[k],k
    for level in ('Maps_high','Maps_low'):
        for key,(_,stem) in vb['bindings'].items():
            if key!=lab.FIELD:
                assert fa[level+'/real80/'+va['bindings'][key][1]+'.fsp']==fb[level+'/real80/'+stem+'.fsp'],key
    for lod in E.T.LODS:
        ga,gb = [G.GeomFso.load(p/f'real80_{lod}.fso') for p in folders]
        for name in (E.S.ROAD,'curb_m'):
            assert list(parts(ga,name))==list(parts(gb,name))
        assert gb.footer.count(lab.MASK.encode())==ga.footer.count(lab.MASK.encode())+1
        assert gb.footer.count(lab.ORIGINAL.encode())==ga.footer.count(lab.ORIGINAL.encode())-1
    info = vb['experimental_terrain']
    origin = np.array(info['origin'])
    dims = .95/np.array(info['scale'])
    result = {}
    for level in ('Maps_high','Maps_low'):
        size = 2048
        images = [render(f,r,level,size,origin+dims/2,max(dims)*1.02) for f,r in zip(folders,reports)]
        x,y = [pair[0] for pair in images]
        assert np.array_equal(x[:,:,3],y[:,:,3])
        valid = x[:,:,3]>0
        delta = np.abs(x[:,:,:3].astype('i2')-y[:,:,:3])[valid]
        assert len(delta)>size*size*.30
        result[level] = dict(samples=len(delta),mae=float(delta.mean()),p95=float(np.percentile(delta,95)),
                             rmse=float(np.sqrt((delta.astype(float)**2).mean())))
        if level=='Maps_high':
            save(root/'overview.png',[im[-1][::2,::2] for im in images])
            close = origin+dims*[.43,.57]
            save(root/'crop.png',[render(f,r,level,720,close,19.)[-1] for f,r in zip(folders,reports)])
            road = next(parts(gb,E.S.ROAD))
            point = np.asarray(road['pos'])[:6,:2].mean(0)
            save(root/'start.png',[render(f,r,level,720,point,24.)[-1] for f,r in zip(folders,reports)])
        print(level,result[level])
    (root/'comparison.json').write_text(json.dumps(result,indent=2),'utf8')


if __name__=='__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('root',type=Path)
    compare(parser.parse_args().root)
