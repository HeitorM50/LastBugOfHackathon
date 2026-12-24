// Units are CSS pixels, y down, with the origin at the label's top left corner.
// sheet: the label, wrapped around a cylinder past the fold. shade: its shadow.
export const sheetVertex = `#version 300 es
precision highp float;
in vec2 g;
uniform vec2 size,view,off,dir;
uniform float fold,rmax,thick;
out vec2 p0;
out float ang;
out float up;
void main(){vec2 p=g*size;p0=p;float d=dot(p,dir),o=d-fold;vec3 q=vec3(p,0.);ang=0.;
 if(o>0.){float a=(rmax-sqrt(max(rmax*rmax-2.*thick*o,0.)))/thick;ang=a;float r=rmax-thick*a;q.xy+=dir*(r*sin(a)-o);q.z=rmax-r*cos(a);}
 up=q.z;vec2 c=size*.5;float w=1.-q.z/1500.;vec2 s=(q.xy-c)/w+c+off;
 gl_Position=vec4((s.x/view.x*2.-1.)*w,(1.-s.y/view.y*2.)*w,(-q.z/900.)*w,w);}`;
export const sheetFragment = `#version 300 es
precision highp float;
in vec2 p0;
in float ang;
in float up;
uniform sampler2D map;
uniform vec2 size,dir;
uniform float radius;
out vec4 o;
float box(vec2 p){vec2 q=abs(p-size*.5)-size*.5+radius;return length(max(q,0.))+min(max(q.x,q.y),0.)-radius;}
void main(){float e=box(p0),a=1.-smoothstep(-.6,.6,e);if(a<.02)discard;
 vec3 n=vec3(-dir*sin(ang),cos(ang));bool back=!gl_FrontFacing;if(back)n=-n;
 vec3 L=normalize(vec3(-.35,-.62,.8));float dif=max(dot(n,L),0.);vec3 h=normalize(L+vec3(0,0,1));float sp=pow(max(dot(n,h),0.),36.);
 vec3 c;if(back){c=vec3(.985,.945,.85);vec2 k=p0/26.;float ln=min(abs(fract(k.x+k.y)-.5),abs(fract(k.x-k.y)-.5))*26.;c=mix(vec3(.80,.735,.60),c,smoothstep(.4,1.7,ln));c*=.42+.66*dif;c+=sp*.10;}
 else{c=texture(map,p0/size).rgb;c*=mix(1.,.45+.69*dif,smoothstep(0.,.2,ang));c+=sp*.35*smoothstep(0.05,.4,ang);}
 o=vec4(c*a,a);}`;
export const shadeVertex = `#version 300 es
precision highp float;
in vec2 g;
uniform vec2 view,off;
out vec2 p;
void main(){p=g*view-off;gl_Position=vec4(g.x*2.-1.,1.-g.y*2.,.9,1.);}`;
export const shadeFragment = `#version 300 es
precision highp float;
in vec2 p;
uniform vec2 size,dir;
uniform vec2 view,off;
uniform float fold,rmax;
out vec4 o;
float seg(vec2 p,vec2 a,vec2 b){vec2 q=p-a,s=b-a;return length(q-s*clamp(dot(q,s)/dot(s,s),0.,1.));}
void main(){vec2 q=p-vec2(5.,9.);float d=dot(q,dir);vec2 e=max(max(-q,q-size),0.);float flatS=(1.-smoothstep(0.,22.,length(e)))*(1.-smoothstep(-8.,14.,d-fold));
 vec2 a=vec2(0.,fold/dir.y),b=vec2(size.x,(fold-size.x*dir.x)/dir.y);vec2 mx=vec2(size.x-(a.y>size.y?0.:size.x),0.);
 if(a.y>size.y)a=vec2((fold-size.y*dir.y)/max(dir.x,.001),size.y);
 float live=step(a.x,size.x);float r=seg(p-vec2(rmax*.2,rmax*.42),a,b)-rmax*.8;float roll=live*(1.-smoothstep(-4.,rmax*.85,r));
 float s=max(flatS*.34,roll*.58);vec2 z=p+off;float ed=min(z.x,view.x-z.x);s*=smoothstep(0.,min(60.,off.x+8.),ed)*smoothstep(0.,26.,view.y-z.y);o=vec4(0.,0.,0.,s);}`;
