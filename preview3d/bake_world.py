"""Bake World V2 materials and the editor's sun pass into DX7 diffuse maps."""
import math
import numpy as np
import moderngl as gl
import placements
import scenery
from renderer import Camera,Renderer

SIZE = 2048
PAD = 5


def strips(data,key,aligned=False):
    # Independent UV islands keep bridge and underpass samples separate.
    pairs = len(data)%2==0 and np.array_equal(data[::2,0,:3],data[1::2,0,:3]) and np.array_equal(
        data[::2,2,:3],data[1::2,1,:3])
    cells = data.reshape(-1,6 if pairs else 3,data.shape[-1])
    cols = math.ceil(math.sqrt(len(cells)*(5 if key=='road' else 2)))
    rows = math.ceil(len(cells)/cols)
    wh = SIZE//np.array([cols,rows])
    if aligned:
        wh = wh//4*4
    if wh.min()<=2*PAD+1:
        raise ValueError('Za dużo segmentów na atlas '+key)
    index = np.arange(len(cells))
    origins = np.column_stack((index%cols,index//cols))*wh
    unit = np.array([(0,0),(1,0),(1,1),(0,0),(1,1),(0,1)])[:cells.shape[1]]
    uv = (origins[:,None]+PAD+unit*(wh-2*PAD))/SIZE
    return uv.reshape(-1,3,2),wh


def extend(image,wh):
    # Replicate a border for distant filtering and subpixel edge samples.
    if wh is not None:
        x = np.arange(SIZE)
        u,v = [x-x%w+np.clip(x%w,PAD,w-PAD-1) for w in wh]
        image = image[v.clip(0,SIZE-1)[:,None],u.clip(0,SIZE-1)]
    for _ in range(PAD):
        y,x = np.where(image[:,:,3]==0)
        if not len(y):
            break
        for dy,dx in ((1,0),(-1,0),(0,1),(0,-1)):
            a,b = (y+dy).clip(0,SIZE-1),(x+dx).clip(0,SIZE-1)
            ok = image[a,b,3]>0
            image[y[ok],x[ok]] = image[a[ok],b[ok]]
    image[:,:,3] = 255
    return image


def car_mask(renderer,target,world):
    """Project the same shadow samples as the surface pass into BSR's XY lookup."""
    import bsr_track_gen as T
    axis = world.axis
    n,scale,ox,oy = T.shadow_frame(axis,axis.corridor.layout)
    if SIZE%n:
        raise ValueError('Nieobsługiwany rozmiar mapy cieni')
    buf = world.data.copy()
    buf[:,:,5:7] = (buf[:,:,:2]*scale+[ox+.5,oy+.5])/n
    renderer.ground_buffer.write(buf.tobytes())
    renderer.program['carMask'].value = True
    target.clear(0,0,0,0)
    renderer.vao.render(vertices=len(buf)*3)
    renderer.program['carMask'].value = False
    pixels = np.frombuffer(target.read(components=1),'u1').reshape(n,SIZE//n,n,SIZE//n)
    mask = pixels.mean(axis=(1,3),dtype='f4')
    # One value covers the car. Average fine branches and soften isolated pixels
    # so the nearest-pixel lookup cannot switch the entire body on and off.
    radius = max(3,round(1.45*scale))
    x = np.arange(-radius,radius+1)
    weights = np.exp(-.5*(x/max(1.25,.52*scale))**2)
    for axis_index in (0,1):
        windows = np.lib.stride_tricks.sliding_window_view(
            np.pad(mask,[(radius,radius) if i==axis_index else (0,0) for i in range(2)],mode='edge'),
            len(weights),axis=axis_index)
        mask = windows@(weights/weights.sum())
    return np.rint(np.clip((mask-24)*.46,0,105)).astype('u1').tobytes()


def scale_car_mask(mask,percent):
    # Apply the percentage to the final 8-bit mask, keeping zero exactly zero.
    values = np.frombuffer(mask,'u1').astype('u4')
    return np.minimum(255,(values*percent+50)//100).astype('u1').tobytes()


def bake(world,items,env,groups,maps,mask_only=False,*,terrain_pass=None):
    ctx = gl.create_standalone_context(require=330)
    renderer = Renderer(ctx)
    target = ctx.simple_framebuffer((SIZE,SIZE),components=4)
    try:
        renderer.upload(world)
        surface = placements.Surface(world)
        renderer.set_objects(tuple(surface.ground(i) for i in items))
        camera = Camera()
        camera.reset(world,1.)
        # Populate exactly the same shadow buffer and material uniforms as preview.
        renderer.draw(target,(SIZE,SIZE),camera,issues=False,textured=True,
                      layers=scenery.LAYERS,environment=env)
        renderer.program['bakeAtlas'].value = True
        renderer.program['mist'].value = 0.
        renderer.depth.use(0)
        for i,tex in enumerate(renderer.maps,1):
            tex.use(i)
        for i,tex,_ in renderer.paint_maps:
            tex.use(i)
        ctx.enable_only(0)
        car = car_mask(renderer,target,world)
        if mask_only:
            return car

        def tile(key,data,uv,select,wh=None):
            buf = data.copy()
            buf[:,:,5:7] = uv
            renderer.ground_buffer.write(buf.tobytes())
            target.clear(.35,.47,.25,0.)
            renderer.vao.render(vertices=len(buf)*3)
            image = np.frombuffer(target.read(components=4),'u1').reshape(SIZE,SIZE,4).copy()
            coords = uv[select].reshape(-1,2)
            if coords.min()<0 or coords.max()>1 or not image[:,:,3].any():
                raise ValueError(key)
            groups[key].append(np.column_stack((data[select,:,:3].reshape(-1,3),coords)))
            maps[key] = extend(image,wh)

        kind = world.data[:,0,3]
        for key,mask in [('road',kind<.5),('verge',kind==1)]:
            data = world.data[mask]
            if len(data):
                uv,wh = strips(data,key,aligned=getattr(terrain_pass,'aligned',False))
                tile(key,data,uv,slice(None),wh)
        field = world.data[kind==2]
        xy = field[:,:,:2].astype(float)
        # Shared texel grid with overlaps. Each face stays intact, assigned by midpoint.
        lo,hi = xy.min((0,1)),xy.max((0,1))
        if terrain_pass is not None:
            terrain_pass.bake(tile,field,lo,hi,groups,maps,SIZE)
            return car
        mid = (xy.min(1)+xy.max(1))*.5
        span = (hi-lo)/3
        border = np.ptp(xy,axis=1).max(0)*.5+.25
        pitch = (span+2*border)/SIZE
        ids = np.minimum(2,((mid-lo)/span).astype(int))
        for i,j in np.unique(ids,axis=0):
            origin = lo-border+np.rint(span*[i,j]/pitch)*pitch
            uv = (xy-origin)/(pitch*SIZE)
            tile(f'field_{i}_{j}',field,uv,(ids==[i,j]).all(1))
        return car
    finally:
        renderer.release()
        target.release()
        ctx.release()
