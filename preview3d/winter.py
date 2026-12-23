"""Shared seasonal materials for the GL preview."""

SNOW = """
uniform bool winter;
uniform bool autumn;
uniform bool spring;
float denseFog(float mist){return smoothstep(.60,1.,mist);}
float airFog(float d,float mist){return 1.-exp(-d*(mist*.0015+denseFog(mist)*.016));}
float grain(vec2 p){
    vec3 a=fract(vec3(p.xyx)*vec3(.1031,.1030,.0973));
    a+=dot(a,a.yzx+33.33);
    return fract((a.x+a.y)*a.z);
}
float drift(vec2 p){
    vec2 i=floor(p),u=fract(p);
    u=u*u*(3.-2.*u);
    return mix(mix(grain(i),grain(i+vec2(1,0)),u.x),
               mix(grain(i+vec2(0,1)),grain(i+1.),u.x),u.y);
}
vec3 springLeaves(vec3 rgb){
    return clamp(rgb*vec3(.95,1.14,.86)+vec3(.01,.03,0.),0.,1.);
}
vec3 springGrass(vec2 xy,vec3 field){
    float h=.65*drift(xy*.22)+.35*drift(xy*1.8);
    return clamp(field*mix(vec3(.92,1.10,.84),vec3(1.06,1.20,.88),h),0.,1.);
}
vec3 autumnLeaves(vec3 rgb,vec2 p){
    float h=.8*drift(p)+.2*drift(p*5.);
    vec3 pigment=mix(vec3(.74,.82,.36),vec3(1.86,1.14,.24),smoothstep(.19,.54,h));
    pigment=mix(pigment,vec3(1.62,.45,.16),smoothstep(.52,.8,h));
    return mix(rgb,dot(rgb,vec3(.24,.62,.14))*pigment,.92);
}
vec3 autumnGrass(vec2 xy,vec3 field){
    float h=.7*drift(xy*.16)+.3*drift(xy*1.6);
    return field.g*mix(vec3(.83,.94,.46),vec3(1.31,.94,.37),h);
}
vec3 snow(vec2 xy,vec3 detail){
    float d=.53*drift(xy*.24)+.32*drift(xy*1.35)+.15*drift(xy*12.);
    return mix(vec3(.66,.77,.89),vec3(1.,1.,1.),d)+.075*(detail.g-.5);
}
vec3 frost(vec3 rgb){
    float v=dot(rgb,vec3(.24,.62,.14));
    return mix(vec3(.09,.15,.23),vec3(.96,.985,1.),smoothstep(.095,.68,v));
}
"""
