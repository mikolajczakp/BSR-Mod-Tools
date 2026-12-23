"""Shared OpenGL renderer for Qt and offscreen tests."""
import math
import numpy as np
import moderngl as gl
from winter import SNOW


def view_matrix(eye, forward, right):
    basis = np.array([right,np.cross(right,forward),-forward])
    m = np.eye(4)
    m[:3,:3] = basis
    m[:3,3] = -basis @ eye
    return m


def ortho(width,height,near,far):
    m = np.diag([2/width,2/height,-2/(far-near),1.])
    m[2,3] = -(far+near)/(far-near)
    return m


class Camera:
    top = False
    fly = False

    def reset(self,scene,aspect):
        self.target = scene.center.copy()
        self.span = scene.radius_world
        self.distance = self.span*2.05/min(1.,aspect)
        self.yaw = .25
        self.pitch = -.86
        self.top = self.fly = False

    @property
    def forward(self):
        if self.top:
            return np.array([0.,0.,-1.])
        c = math.cos(self.pitch)
        return np.array([math.sin(self.yaw)*c,math.cos(self.yaw)*c,math.sin(self.pitch)])

    @property
    def right(self):
        return np.array([1.,0.,0.]) if self.top else np.array([math.cos(self.yaw),-math.sin(self.yaw),0.])

    @property
    def eye(self):
        return self.target-self.forward*self.distance

    def focus(self,point):
        self.target = point.copy()
        self.distance = 27.
        self.fly = False
        self.pitch = -.59

    def approach(self,axis,s):
        """Look towards the crossing from a point on the lower centre line."""
        self.fly,self.top = True,False
        x,y = axis.pos(s-11)
        eye = np.array([x,y,axis.z(s-11)+.53])
        self.target = np.array([*axis.pos(s),axis.z(s)+.49])
        dx,dy,dz = self.target-eye
        self.yaw = math.atan2(dx,dy)
        self.pitch = math.atan2(dz,math.hypot(dx,dy))
        self.distance = float(np.linalg.norm(self.target-eye))

    def rotate(self,dx,dy):
        eye = self.eye
        self.top = False
        self.yaw += dx*.005
        self.pitch = np.clip(self.pitch-dy*.005,-1.558,1.558)
        if self.fly:
            self.target = eye+self.forward*self.distance

    def pan(self,dx,dy,height):
        self.target += (dy*np.cross(self.right,self.forward)-dx*self.right)*self.distance/height

    def zoom(self,steps):
        if self.fly:
            self.target += self.forward * steps * 2.
        else:
            self.distance = np.clip(self.distance*math.exp(-.15*steps),.18,self.span*10)

    def advance(self,side,along,vertical,dt,fast):
        axis = np.array([0.,1.,0.]) if self.top else self.forward
        delta = self.right*side + axis*along + np.array([0.,0.,vertical])
        self.target += delta/max(np.linalg.norm(delta),1e-8)*dt*(40 if fast else 10)

    def matrix(self,aspect):
        far = self.span*25+1000
        if self.top:
            p = ortho(self.distance*aspect,self.distance,-far,far)
        else:
            near = .025
            p = np.zeros((4,4))
            p[0,0],p[1,1] = 2/aspect,2
            p[2,2],p[2,3],p[3,2] = -(far+near)/(far-near), -2*far*near/(far-near), -1
        return p @ view_matrix(self.eye,self.forward,self.right)


VERT = """#version 330
uniform mat4 vp;
in vec3 pos;
in float kind;
in float problem;
in vec3 bary;
in float side;
in vec2 uv;
in vec4 distances;
uniform bool bakeAtlas;
uniform bool waterPass;
uniform float waterLevel;
out float bed;
out vec4 marks;
out vec2 junction;
out vec2 texcoord;
out vec3 world, edge;
flat out float cat, issue;
out float lateral;
void main(){
    gl_Position=vp*vec4(pos,1);
    world=pos; edge=bary; cat=kind; issue=problem; lateral=side;
    if(bakeAtlas) gl_Position=vec4(bary.xy*2.-1.,0.,1.);
    bed=pos.z;
    if(waterPass){
        world.z=waterLevel;
        gl_Position=vp*vec4(world,1);
    }
    junction=distances.w<0.?distances.xy:vec2(-1.,kind);
    marks=distances.w<0.?vec4(1e4):distances;
    texcoord=uv;
}
"""

LIGHTING = SNOW+"""
uniform vec3 sun,eye,haze,tint;
uniform float energy,mist;
vec3 atmosphere(vec3 rgb,vec3 p){
    float dist=max(0.,distance(eye,p)-20.);
    float fog=airFog(dist,mist);
    return mix(rgb*tint*(.66+.34*energy),haze,fog);
}
"""

FRAG = """#version 330
"""+LIGHTING+"""
in vec3 world,edge;
flat in float cat,issue;
in float lateral;
in vec4 marks;
in vec2 junction;
uniform bvec3 showMarks;
in vec2 texcoord;
uniform sampler2D asphalt,grass,stripeMap;
uniform sampler2D paintMask,vergeMask,waterMask;
uniform bool waterPass;
in float bed;
uniform vec4 paintMap;
uniform bool painted;
uniform bool textured;
uniform bool wire,issues,contours;
uniform mat4 light;
uniform sampler2DShadow shadowMap;
uniform bool carMask;
uniform float groundShadow;
uniform vec4 start;
uniform float startHeight;
uniform vec2 alerts[8];
uniform int alertCount;
uniform vec4 brush;
float pebble(vec2 p){
    vec2 cell=floor(p),f=fract(p);
    float best=2.,shade=0.;
    for(int y=-1;y<=1;y++) for(int x=-1;x<=1;x++){
        vec2 delta=vec2(x,y);
        vec2 id=cell+delta;
        vec2 offset=delta+.12+.76*vec2(grain(id),grain(id+17.))-f;
        float size=.22+.34*grain(id+33.);
        float d=length(offset*vec2(.93,1.08))/size;
        if(d<best){
            best=d;
            shade=.44*(grain(id+51.)-.5)+.19*dot(offset,vec2(.6,-.8))/size;
        }
    }
    return mix(shade,-.06,smoothstep(.70,1.08,best));
}
out vec4 frag;
void main(){
    vec3 n=normalize(cross(dFdx(world),dFdy(world)));
    if(n.z<0.) n=-n;
    vec3 p=(light*vec4(world,1)).xyz*.5+.5;
    float shade = 0.;
    for(int u=-1;u<=1;++u)
        for(int v=-1;v<=1;++v)
            shade+=texture(shadowMap,vec3(p.xy+vec2(u,v)/2048.,p.z-.00055/max(.12,dot(n,sun))))/9.;
    if(carMask){
        frag=vec4(vec3(min(1.,energy)*(1.-shade)),1.);
        return;
    }
    float l=.69+.31*max(0.,dot(n,sun))+.12*n.z;
    vec3 base=cat<.5?vec3(.255,.305,.36):cat<1.5?vec3(.41,.72,.51):vec3(.17,.43,.365);
    vec2 paintUV=(world.xy-paintMap.xy)*paintMap.zw;
    if(waterPass){
        float depth=world.z-bed;
        float amount=texture(waterMask,paintUV).r;
        if(cat!=2. || depth<=.001 || amount<.18) discard;
        vec2 q=world.xy;
        float ripple=drift(q*vec2(1.75,11.)+drift(q*.83)*2.1);
        float broad=drift(q*vec2(.5,2.1));
        float shore=smoothstep(.18,.88,amount)*smoothstep(.0,.41,depth+.07);
        float sky=pow(1.-clamp(normalize(eye-world).z,0.,1.),2.);
        vec3 pond=mix(vec3(.32,.54,.51),vec3(.055,.29,.35),shore);
        pond=mix(pond,vec3(.64,.81,.9),.09+.66*sky)+.09*(broad-.5)+.07*(ripple-.5);
        pond+=.15*smoothstep(.78,.97,ripple)*broad;
        if(winter) pond=mix(pond,vec3(.72,.83,.88),.68+.17*broad);
        if(brush.z>0.) pond=mix(pond,vec3(.8,1.,1.),1.-smoothstep(.025,.11,abs(length(q-brush.xy)-brush.z)));
        frag=vec4(atmosphere(pond*(.78+.22*shade),world),1.);
        return;
    }
    float pixels=max(.00001,fwidth(lateral));
    float stripe=1.-smoothstep(.013,.013+pixels,abs(abs(lateral)-.93));
    bool turfRoad=cat>.3 && cat<.5;
    bool sandy=cat>.05 && cat<.2;
    bool gravel=cat>.2 && cat<.3;
    if(sandy) base=vec3(.82,.71,.49);
    else if(gravel) base=vec3(.58,.42,.26);
    else if(turfRoad) base=vec3(.33,.56,.23);
    else if(cat<.5) base=mix(base,vec3(.94,.94,.84),stripe*min(1.,.055/pixels));
    vec2 delta=world.xy-start.xy;
    vec2 mark=vec2(dot(delta,start.zw),dot(delta,vec2(-start.w,start.z)))/.32;
    if(textured){
        vec2 turf=vec2(world.x+world.y,world.y-world.x)*.2357+vec2(2.03,3.68);
        vec3 road=texture(asphalt,texcoord).rgb;
        if(junction.x>=0. && cat<.05){
            // Reflect the clean interior of the donor texture, at road texel scale.
            vec2 tile=vec2(.16+.68*abs(fract(world.x/8.16)*2.-1.),world.y/5.);
            vec3 centre=texture(asphalt,tile).rgb;
            float blend=smoothstep(0.,.92,junction.x);
            centre=mix(centre,vec3(.94),stripe*.87);
            road=mix(road,centre,blend);
        }
        vec3 field=texture(grass,turf).rgb;
        vec3 pavement=road;
        float approach=junction.x>=0. && cat<.05 && junction.y>.05
            ? 1.-smoothstep(0.,.085+.08*drift(world.xy*6.),junction.x) : 0.;
        if(approach>0.){
            sandy=junction.y<.2;
            gravel=junction.y>.2 && junction.y<.3;
            turfRoad=junction.y>.3;
        }
        if(sandy){
            vec2 q=world.xy;
            float speck=(drift(q*66.)-.5)*(1.-smoothstep(.01,.08,length(fwidth(q))));
            float track=1.-smoothstep(.04,.18,abs(abs(lateral)-.31));
            road=vec3(.82,.704,.506)+.11*(drift(q*.7)-.5)+.14*speck
                +.025*sin(13.*q.x+5.*q.y+drift(q*2.))-.065*track;
        }else if(gravel){
            vec2 q=world.xy;
            float detail=1.-smoothstep(.012,.085,length(fwidth(q)));
            vec2 rotated=mat2(.8,.6,-.6,.8)*q;
            float grit=drift(rotated*13.)-.5;
            float stones=detail>0.?pebble(q*25.)*detail:0.;
            float mottling=(drift(q*.8)-.5)*.095+grit*.097+(drift(rotated*93.)-.5)*.13*detail;
            float rut=1.-smoothstep(.035,.19,abs(abs(lateral)-.28+.028*grit));
            road=mix(vec3(.56,.439,.33),vec3(.76,.64,.50),drift(q*.25))
                +vec3(mottling-.062*rut+.04*abs(lateral)+stones*(.71-.28*rut));
        }
        base=cat<.5?road:field*vec3(1.05,1.04,.94);
        if(autumn && cat>=.5) base=autumnGrass(world.xy,base);
        else if(spring && cat>=.5) base=springGrass(world.xy,base);
        if(turfRoad){
            float rut=1.-smoothstep(.05,.17,abs(abs(lateral)-.26));
            road=field*vec3(.82,.92,.72);
            if(autumn) road=autumnGrass(world.xy,road);
            else if(spring) road=springGrass(world.xy,road);
            base=road=mix(road,vec3(.48,.37,.19),.29*rut+.11);
        }
        if(approach>0.) base=road=mix(pavement,road,approach);
        if(winter){
            vec3 powder=snow(world.xy,field);
            float edgeSnow=smoothstep(.68,1.06,abs(lateral)+.19*(drift(world.xy*1.4)-.5));
            float track=1.-smoothstep(.045,.13,abs(abs(lateral)-.24));
            vec3 damp=road*vec3(.68,.75,.83)+.075*drift(world.xy*3.)-.065*track;
            base=cat<.5?mix(damp,powder,edgeSnow):powder;
        }
        // Blend the road into the same seasonal turf and paint as its verge.
        float fringe=0.;
        if(cat<.5 && !winter){
            float rough=.55*drift(world.xy*3.6)+.45*drift(world.xy*24.);
            float width=cat>.05?.148:mix(.049,.148,approach);
            fringe=1.-smoothstep(0.,width*(.58+.84*rough),1.-abs(lateral));
            vec3 shoulder=field*vec3(1.05,1.04,.94);
            if(autumn) shoulder=autumnGrass(world.xy,shoulder);
            else if(spring) shoulder=springGrass(world.xy,shoulder);
            base=mix(base,shoulder,fringe);
        }
        if(painted && (cat>.5 || fringe>0.) && cat<2.5){
            vec2 q=world.xy;
            vec4 weight=cat<1.5?texture(vergeMask,paintUV):texture(paintMask,paintUV);
            float coverage=dot(weight,vec4(1.));
            if(coverage>.001){
                float detail=1.-smoothstep(.012,.13,length(fwidth(q)));
                float grain=(drift(q*53.)-.5)*detail;
                float tone=drift(q*.65)-.5;
                float coarse=drift(q*5.)-.5;
                vec3 sand=vec3(.82,.704,.506)+.074*tone+.15*grain+.04*coarse;
                vec3 soil=vec3(.381,.252,.161)+.138*tone+.106*coarse+.16*grain;
                vec3 grit=vec3(.481,.455,.41)+.11*tone+.09*coarse+.24*grain+.55*pebble(q*17.)*detail;
                vec2 seam=abs(fract(q/3.+.5)-.5)*3.;
                float gap=min(seam.x,seam.y);
                float joint=1.-smoothstep(.008,.015+min(.06,length(fwidth(q))),gap);
                vec3 slab=vec3(.623,.614,.586)+.05*tone+.048*coarse+.09*grain-.14*joint
                          +.052*(drift(floor(q/3.)*9.)-.5);
                vec3 coat=(weight.x*sand+weight.y*soil+weight.z*grit+weight.w*slab)/coverage;
                if(winter) coat=mix(coat,base,.45+.25*drift(q*.5));
                base=mix(base,coat,min(1.,coverage)*(cat<.5?fringe:1.));
            }
        }
        if(cat<.5 && marks.w>=0. && marks.w<.45)
            base=texture(stripeMap,vec2(texcoord.x,.2339+marks.w*1.186)).rgb;
    }else if(cat<.5 && marks.w<.45 && abs(world.z-startHeight)<.25)
        base=mix(vec3(.066,.09,.13),vec3(.98),mod(floor(mark.x)+floor(mark.y),2.));
    vec3 fw=max(fwidth(marks.xyz),vec3(.001));
    if(cat<.5){
        if(showMarks.z){
            float guide=1.-smoothstep(.025,.025+fw.z,abs(marks.z));
            base=mix(base,vec3(.34,.85,.8),guide*step(.4,fract(texcoord.x*12.))*.58);
        }
        if(showMarks.x){
            float d=abs(marks.x);
            float line=1.-smoothstep(.072,.072+fw.x,d);
            base=mix(base,vec3(.99,.99,.95),line*.65);
        }
        if(showMarks.y){
            float d=abs(marks.y);
            float pair=1.-smoothstep(.031,.031+fw.y*.6,abs(d-.078));
            base=mix(base,vec3(.98,.75,.34),pair*.72);
        }
    }
    float z=world.z*4.;
    float dz=fwidth(z);
    if(contours && cat>1.5 && dz>.0001){
        float isoline=1.-smoothstep(.0,max(.001,dz),abs(fract(z+.5)-.5));
        base=mix(base,vec3(.64,.99,.8),.5*isoline);
    }
    vec3 rgb=atmosphere(base*l*(1.-.32*groundShadow*min(1.,energy)*(1.-shade)),world);
    if(!gl_FrontFacing) rgb=vec3(.16,.21,.26);
    vec3 aa=smoothstep(vec3(0.),fwidth(edge)*1.1,edge);
    float line=1.-min(aa.x,min(aa.y,aa.z));
    if(issues && issue>.5) rgb=mix(rgb,vec3(1.,.325,.17),.90);
    if(wire) rgb=mix(rgb,vec3(.05,.10,.155),line*.78);
    if(brush.z>0. && cat>.5){
        float d=distance(world.xy,brush.xy);
        float px=max(.015,fwidth(d));
        float rim=1.-smoothstep(px,2.*px,abs(d-brush.z));
        vec3 ink=brush.w<0.?vec3(1.,.51,.27):brush.w>0.?vec3(.32,1.,.81):vec3(.56,.76,1.);
        rgb=mix(rgb,ink,max(.9*rim,.22*(1.-smoothstep(0.,brush.z,d))));
    }
    if(issues){
        for(int i=0;i<alertCount;i++){
            float dist=length(world.xy-alerts[i]);
            float px=max(fwidth(dist),.02);
            float ring=1.-smoothstep(.1,.1+px,abs(dist-2.));
            rgb=mix(rgb,vec3(1.,.51,.19),ring);
        }
    }
    frag=vec4(rgb,1.);
}
"""


OBJECT_VERT = """#version 330
uniform mat4 vp;
uniform vec3 cameraRight;
uniform vec3 cameraUp;
uniform int card;
uniform bool mapView;
in vec3 pos;
in vec2 uv;
in vec3 pivot;
in float horizontal;
out vec2 st;
out vec3 xyz;
void main(){
    xyz=pos;
    if(card>0 && mapView){
        vec3 axis=card==2 ? cameraRight : normalize(vec3((pos.xy-pivot.xy)/horizontal,0.));
        xyz=pivot+axis*horizontal+vec3(-axis.y,axis.x,0.)*(pos.z-pivot.z);
        xyz.z+=.04;
    }else if(card==2 || (card==0 && (abs(horizontal)>0.00001 || dot(pivot,pivot)>0.00001)))
        xyz=pivot+cameraRight*horizontal+cameraUp*(pos.z-pivot.z);
    gl_Position=vp*vec4(xyz,1.);
    st=uv;
}
"""

OBJECT_FRAG = """#version 330
"""+LIGHTING+"""
in vec2 st;
in vec3 xyz;
uniform sampler2D diffuseMap;
uniform mat4 light;
uniform sampler2DShadow shadowMap;
uniform float cut;
uniform bool panel;
uniform bool selected;
uniform bool foliage;
out vec4 frag;
void main(){
    vec2 uv=panel && !gl_FrontFacing ? vec2(1.-st.x,st.y) : st;
    vec4 texel=texture(diffuseMap,uv);
    if(texel.a<cut)discard;
    if(winter && foliage) texel.rgb=frost(texel.rgb);
    else if(autumn && foliage) texel.rgb=autumnLeaves(texel.rgb,xyz.xy*.17);
    else if(spring && foliage) texel.rgb=springLeaves(texel.rgb);
    vec3 n=normalize(cross(dFdx(xyz),dFdy(xyz)));
    vec3 p=(light*vec4(xyz,1.)).xyz*.5+.5;
    float shade=texture(shadowMap,vec3(p.xy,p.z-.001));
    float l=.82+.18*abs(dot(n,sun));
    frag=vec4(atmosphere(texel.rgb*l*(1.-.23*min(1.,energy)*(1.-shade)),xyz),1.);
    if(selected) frag.rgb=mix(frag.rgb,vec3(.16,1.,.79),.46);
}
"""

MASK_FRAG = """#version 330
in vec2 st;
uniform sampler2D diffuseMap;
uniform float cut;
void main(){if(texture(diffuseMap,st).a<cut)discard;}
"""


class Renderer:
    def __init__(self,ctx):
        self.ctx = ctx
        self.guide_gpu = None
        self.backdrop = None
        self.background_error = None
        self.program = ctx.program(vertex_shader=VERT,fragment_shader=FRAG)
        self.depth_program = ctx.program(vertex_shader="""#version 330
            uniform mat4 light;
            in vec3 pos;
            void main(){gl_Position=light*vec4(pos,1);}
        """, fragment_shader="#version 330\nvoid main(){}")
        self.objects = ctx.program(vertex_shader=OBJECT_VERT,fragment_shader=OBJECT_FRAG)
        self.mask = ctx.program(vertex_shader=OBJECT_VERT,fragment_shader=MASK_FRAG)
        self.depth = ctx.depth_texture((2048,2048))
        self.depth.repeat_x = self.depth.repeat_y = False
        self.depth.compare_func = '<='
        self.shadow = ctx.framebuffer(depth_attachment=self.depth)
        self.buffers = []
        self.textures = {}
        self.overlay = []
        self.instances = ()
        self.selected = -1
        self.program['shadowMap'].value = self.objects['shadowMap'].value = 0
        self.objects['diffuseMap'].value = self.mask['diffuseMap'].value = 1
        for i,k in enumerate(('asphalt','grass','stripeMap'),1):
            self.program[k].value = i

    def upload(self,scene):
        import scenery
        for obj in self.buffers:
            obj.release()
        ctx = self.ctx
        vbo = ctx.buffer(scene.data.tobytes())
        self.vao = ctx.vertex_array(self.program,[(vbo,'3f f f 3f f 2f 4f','pos','kind','problem','bary','side','uv','distances')])
        self.depth_vao = ctx.vertex_array(self.depth_program,[(vbo,'3f 48x','pos')])
        self.buffers = [self.vao,self.depth_vao,vbo]
        self.ground_buffer = vbo
        self.paint = scene.paint
        self.paint_version = -1
        shape = self.paint.mask.shape if self.paint else (1,1,4)
        self.paint_maps = []
        for unit,(name,key,channels) in enumerate((('paintMask','mask',4),('vergeMask','verge',4),('waterMask','water',1)),4):
            tex = ctx.texture((shape[1],shape[0]),channels)
            tex.repeat_x = tex.repeat_y = False
            self.buffers.append(tex)
            self.paint_maps.append((unit,tex,key))
            self.program[name].value = unit
        if self.paint:
            self.program['paintMap'].value = self.paint.mapping
        self.program['start'].value = scene.axis.at(0)
        self.program['startHeight'].value = scene.axis.z(0)
        markers = [p[:2] for _,p in scene.warnings if p is not None][:8]
        self.program['alertCount'].value = len(markers)
        self.program['alerts'].write(np.array(markers+[(0,0)]*(8-len(markers)),dtype='f4').tobytes())
        self.center = scene.center
        self.extent = scene.radius_world
        self.ground = np.array([*self.center[:2],scene.low[2]])
        self.sun_key = None
        self.shadow_key = None
        self.batches = []
        self.maps = []
        images = dict(scene.pack.images)
        groups = dict(scene.pack.groups)
        if images and getattr(scene.axis,'bridge_zones',None) and hasattr(scene.axis,'corridor'):
            import track_details
            parts = {'concrete':[]}
            bridge = {}
            if track_details.deck(scene,parts,bridge) and parts['concrete']:
                mesh = np.concatenate(parts['concrete'])
                groups['fence','deck'] = np.pad(mesh,((0,0),(0,4))).astype('f4')
                images['deck'] = (256,64,bridge['concrete'].tobytes(),'world_bridge')
        for name,(w,h,pixels,filename) in images.items():
            if filename not in self.textures:
                tex = ctx.texture((w,h),4,pixels)
                tex.build_mipmaps()
                tex.filter = gl.LINEAR_MIPMAP_LINEAR,gl.LINEAR
                tex.anisotropy = min(ctx.max_anisotropy,8.)
                self.textures[filename] = tex
        def lookup(name):
            return self.textures[images[name][3]]
        if scene.pack.images:
            self.maps = [lookup(k) for k in (scenery.ROAD,scenery.GRASS,scenery.STRIPE)]
        if groups:
            packed = ctx.buffer(b''.join(group.tobytes() for group in groups.values()))
            attrs = [(packed,'3f 2f 3f f','pos','uv','pivot','horizontal')]
            self.full = ctx.vertex_array(self.objects,attrs)
            self.silhouette = ctx.vertex_array(self.mask,attrs)
            self.buffers.extend([self.full,self.silhouette,packed])
            first = 0
            for (layer,name),group in groups.items():
                cut = .38 if layer=='tree' else .23 if layer=='fence' else .1
                self.batches.append((layer,lookup(name),first,len(group),cut))
                first += len(group)

    def set_objects(self,items,selected=-1):
        import asset_library as assets
        from cards import CARDS
        from buildings import BUILDINGS
        import landscape
        self.selected = selected
        if self.instances==items:
            return
        self.shadow_key = None
        for obj in self.overlay:
            obj.release()
        self.overlay = []
        self.instances = items
        if not items:
            return
        w,h,pixels,key = assets.material(assets.material_id('paddock','atlas'))
        if key not in self.textures:
            tex = self.ctx.texture((w,h),4,pixels)
            tex.build_mipmaps()
            self.textures[key] = tex
        self.runs = []
        self.natural = []
        for i,item in enumerate(items):
            if item.model in landscape.STATIC:
                first = 0
                for texkey,name,part in assets.slots(item.model,item.sponsor):
                    if texkey not in self.textures:
                        w,h,pixels,_ = assets.material(texkey)
                        tex = self.ctx.texture((w,h),4,pixels)
                        tex.build_mipmaps()
                        self.textures[texkey] = tex
                    self.natural.append((i,texkey,first,len(part),name.startswith('kruin') or name=='needles'))
                    first += len(part)
                continue
            mode = 0
            texture = key
            if item.model in CARDS or item.model in BUILDINGS:
                if item.model in CARDS:
                    mode = 2 if item.facing else 1
                texture = next(assets.slots(item.model))[0]
                if texture not in self.textures:
                    w,h,pixels,_ = assets.material(texture)
                    tex = self.ctx.texture((w,h),4,pixels)
                    tex.repeat_x = tex.repeat_y = False
                    tex.build_mipmaps()
                    tex.anisotropy = min(self.ctx.max_anisotropy,8.)
                    self.textures[texture] = tex
            if self.runs and self.runs[-1][:2]==[texture,mode] and self.runs[-1][3]==i:
                self.runs[-1][3] += 1
            else:
                self.runs.append([texture,mode,i,i+1])
        meshes = [assets.mesh(item) for item in items]
        self.offsets = np.cumsum([0]+[len(m) for m in meshes]).tolist()
        buf = self.ctx.buffer(np.concatenate(meshes).tobytes())
        attrs = [(buf,'3f 2f 3f f','pos','uv','pivot','horizontal')]
        self.overlay = [self.ctx.vertex_array(p,attrs) for p in (self.objects,self.mask)]+[buf]

    def props(self,layers,depth=False):
        for layer,tex,first,count,cut in self.batches:
            if layer in layers:
                tex.use(1)
                if not depth:
                    self.objects['panel'].value = layer=='ad'
                    self.objects['foliage'].value = layer=='tree'
                (self.mask if depth else self.objects)['cut'].value = cut
                (self.silhouette if depth else self.full).render(vertices=count,first=first)
        if self.overlay and 'custom' in layers:
            from cards import CUT
            program = self.mask if depth else self.objects
            vao = self.overlay[int(depth)]
            if not depth:
                program['panel'].value = False
            for texture,mode,start,end in self.runs:
                if not depth:
                    program['foliage'].value = self.instances[start].model.startswith('tree_')
                self.textures[texture].use(1)
                program['card'].value = mode
                program['cut'].value = CUT if mode else .1
                index = self.selected
                spans = [(start,end,False)]
                if not depth and start<=index<end:
                    spans = [(start,index,False),(index,index+1,True),(index+1,end,False)]
                for a,b,selected in spans:
                    if a<b:
                        if not depth:
                            program['selected'].value = selected
                        vao.render(first=self.offsets[a],vertices=self.offsets[b]-self.offsets[a])
            program['card'].value = 0
            for i,texture,offset,count,leaves in self.natural:
                self.textures[texture].use(1)
                program['cut'].value = CUT if leaves else .1
                if not depth:
                    program['foliage'].value = leaves and (not texture.endswith('/needles') or self.winter)
                    program['selected'].value = i==self.selected
                vao.render(first=self.offsets[i]+offset,vertices=count)
            if not depth:
                program['selected'].value = False

    def lighting(self,env,camera):
        self.winter = bool(env and env.is_winter)
        direction = (env.azimuth,env.elevation) if env else None
        sun = env.sun() if env else np.array([-.6,.75,.86])
        sun /= np.linalg.norm(sun)
        if self.sun_key!=direction or self.shadow_key is None:
            right = np.cross(-sun,[0,0,1])
            right /= np.linalg.norm(right)
            r = self.extent*1.04
            light = ortho(2*r,2*r,.01,4*r) @ view_matrix(self.center+2*r*sun,-sun,right)
            matrix = light.T.astype('f4').tobytes()
            for prog in (self.program,self.depth_program,self.objects):
                prog['light'].write(matrix)
            self.mask['vp'].write(matrix)
            self.mask['cameraRight'].value = tuple(right)
            self.mask['cameraUp'].value = tuple(np.cross(right,-sun))
            self.shadow_key = None
            self.sun_key = direction
        tint,haze = env.colors() if env else ((1.,1.,1.),(0.,0.,0.))
        for prog in (self.program,self.objects):
            prog['sun'].value = tuple(sun)
            prog['eye'].value = tuple(camera.eye)
            prog['tint'].value = tint
            prog['haze'].value = haze
            prog['mist'].value = env.fog/100 if env else 0.
            prog['energy'].value = env.power/100 if env else 1.
            prog['winter'].value = bool(env and env.is_winter)
            prog['autumn'].value = bool(env and env.is_autumn)
            prog['spring'].value = bool(env and env.is_spring)

    def update_ground(self,world):
        self.ground_buffer.write(world.data.tobytes())
        self.shadow_key = None

    def draw(self,target,size,camera,wire=False,issues=True,contours=False,
             textured=False,layers=(),environment=None,brush=(0.,0.,0.,0.),marks=(True,True,False)):
        self.program['showMarks'].value = marks
        self.program['brush'].value = brush
        env = environment if environment and environment.enabled and textured and not camera.top else None
        self.lighting(env,camera)
        self.program['groundShadow'].value = environment.ground_shadow/100 if environment else 1.
        # Reuse cached shadows while navigating. A hidden layer cannot cast a shadow.
        active = frozenset(layers)
        if self.shadow_key != active:
            self.shadow.use()
            self.ctx.viewport = (0,0,2048,2048)
            self.ctx.enable_only(gl.DEPTH_TEST)
            self.shadow.clear(depth=1.)
            self.depth_vao.render()
            self.props(active,True)
            self.shadow_key = active
        target.use()
        self.ctx.viewport = (0,0,*size)
        self.ctx.enable_only(gl.DEPTH_TEST)
        target.clear(.047,.079,.114,1.,depth=1.)
        if env and not self.background_error:
            from environment import Backdrop
            try:
                if self.backdrop is None:
                    self.backdrop = Backdrop(self.ctx)
                self.backdrop.draw(env,camera,size[0]/size[1],self.ground,self.extent,
                                   self.maps[1] if self.maps else None)
            except (OSError,ValueError,KeyError) as exc:
                self.background_error = str(exc)
        self.depth.use(0)
        for i,tex in enumerate(self.maps,1):
            tex.use(i)
        painted = bool(self.paint and self.paint.samples)
        self.program['painted'].value = painted
        update = painted and self.paint.version!=self.paint_version
        for unit,tex,key in self.paint_maps:
            if update:
                data = getattr(self.paint,key)
                if self.paint_version<0 or not self.paint.region:
                    tex.write(data)
                else:
                    x,y,X,Y = self.paint.region
                    tex.write(data[y:Y,x:X].tobytes(),viewport=(x,y,X-x,Y-y))
            tex.use(unit)
        if update:
            self.paint.region = None
            self.paint_version = self.paint.version
        vp = camera.matrix(size[0]/size[1]).T.astype('f4').tobytes()
        self.program['vp'].write(vp)
        self.program['textured'].value = bool(textured and self.maps)
        for name,value in [('wire',wire),('issues',issues),('contours',contours)]:
            self.program[name].value = value
        self.program['waterPass'].value = False
        self.vao.render()
        if painted and self.paint.level is not None and textured:
            self.program['waterPass'].value = True
            self.program['waterLevel'].value = self.paint.level
            self.vao.render()
            self.program['waterPass'].value = False
        if active:
            self.objects['vp'].write(vp)
            self.objects['mapView'].value = camera.top
            self.objects['cameraRight'].value = tuple(camera.right)
            self.objects['cameraUp'].value = tuple(np.cross(camera.right,camera.forward))
            self.props(active)

    def draw_guides(self,lines,camera,size):
        # Draft edges and selected cross-section are visual aids, never world geometry.
        if self.guide_gpu is None:
            program = self.ctx.program(vertex_shader="""#version 330
                uniform mat4 vp;
                in vec3 point;
                in vec3 tint;
                out vec3 colour;
                void main(){gl_Position=vp*vec4(point,1); colour=tint;}
            """,fragment_shader="""#version 330
                in vec3 colour;
                out vec4 pixel;
                void main(){pixel=vec4(colour,1);}
            """)
            buffer = self.ctx.buffer(reserve=48,dynamic=True)
            vao = self.ctx.vertex_array(program,[(buffer,'3f 3f','point','tint')])
            self.guide_gpu = (vao,buffer,program)
            self.guide_data = None
        vao,buffer,program = self.guide_gpu
        if self.guide_data is not lines:
            if lines.nbytes>buffer.size:
                buffer.orphan(lines.nbytes)
            buffer.write(lines)
            self.guide_data = lines
        program['vp'].write(camera.matrix(size[0]/size[1]).T.astype('f4').tobytes())
        self.ctx.enable_only(0)
        vao.render(gl.LINES,vertices=len(lines))
        self.ctx.enable_only(gl.DEPTH_TEST)

    def release(self):
        if self.guide_gpu:
            for obj in self.guide_gpu:
                obj.release()
        if self.backdrop:
            self.backdrop.release()
        for obj in self.buffers+self.overlay+list(self.textures.values())+[self.shadow,self.depth,self.depth_program,
                                                              self.program,self.mask,self.objects]:
            obj.release()
