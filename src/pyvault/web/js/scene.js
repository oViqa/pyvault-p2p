// The moving background: fibres of light between two people, drawn with WebGL 2.
// Adapted from a page that Hiba supplied; colours, loading and quality control are ours.
// Decoration only: without WebGL the page says and does exactly the same.

const clamp=(x,a=0,b=1)=>Math.min(b,Math.max(a,x));
const lerp=(a,b,t)=>a+(b-a)*t;
const seg=(s,a,b)=>clamp((s-a)/(b-a));
const eo=t=>1-Math.pow(1-t,3);

/* ---------- monotone cubic tracks: smooth, no overshoot, keyed on reel time ---------- */
export function track(keys){
  const n=keys.length, xs=keys.map(k=>k[0]), ys=keys.map(k=>k[1]);
  const d=[],m=[];
  for(let i=0;i<n-1;i++) d.push((ys[i+1]-ys[i])/(xs[i+1]-xs[i]));
  m[0]=d[0]||0; m[n-1]=d[n-2]||0;
  for(let i=1;i<n-1;i++) m[i]=(d[i-1]*d[i]<=0)?0:(d[i-1]+d[i])/2;
  for(let i=0;i<n-1;i++){ if(d[i]===0){m[i]=0;m[i+1]=0;continue;} const a=m[i]/d[i],b=m[i+1]/d[i],h=a*a+b*b; if(h>9){const t=3/Math.sqrt(h);m[i]=t*a*d[i];m[i+1]=t*b*d[i];} }
  // flat ends so motion starts and settles softly
  m[0]=0; m[n-1]=0;
  return x=>{
    if(x<=xs[0]) return ys[0]; if(x>=xs[n-1]) return ys[n-1];
    let i=0; while(x>xs[i+1]) i++;
    const h=xs[i+1]-xs[i], t=(x-xs[i])/h, t2=t*t, t3=t2*t;
    return (2*t3-3*t2+1)*ys[i]+(t3-2*t2+t)*h*m[i]+(-2*t3+3*t2)*ys[i+1]+(t3-t2)*h*m[i+1];
  };
}

export { clamp, lerp, seg, eo };

// Decides how sharp the picture is, from the time between frames. It gets smaller only when most
// frames of half a second are late, so one hitch (loading, another program) changes nothing. It gets
// sharp again when
// the frames are on time, unless that was already too much for this computer.
export class Sharpness {
  constructor(start=1,floor=.5){ this.value=start; this.floor=floor; this.top=start; this.n=0; this.late=0; this.good=0; this.raised=false; }
  // Returns true when the value changed.
  frame(gap){
    this.n++; if(gap>24) this.late++;
    if(this.n<30) return false;
    const late=this.late; this.n=this.late=0;
    if(late>15){
      this.good=0;
      if(this.value<=this.floor) return false;
      this.value=Math.max(this.floor,this.value*.75);
      if(this.raised) this.top=this.value; // it was fine here, and not above
      return true;
    }
    this.good=late<3?this.good+1:0;
    if(this.good<4||this.value>=this.top) return false;
    this.good=0; this.raised=true; this.value=Math.min(this.top,this.value/.75);
    return true;
  }
}

export function createScene(cv){
let still=false;
const detail=()=>clamp(sharp.value*1.15,.2,1);
// Without a graphics card the processor draws everything: start small.
function software(){
  const info=gl.getExtension('WEBGL_debug_renderer_info');
  return Boolean(info)&&/swiftshader|llvmpipe|softpipe|basic render/i.test(gl.getParameter(info.UNMASKED_RENDERER_WEBGL));
}
/* ---------- 4x4 matrices (column major) ---------- */
const M={
  persp(f,a,n,fa){const t=1/Math.tan(f/2);return [t/a,0,0,0, 0,t,0,0, 0,0,(fa+n)/(n-fa),-1, 0,0,2*fa*n/(n-fa),0];},
  mul(a,b){const o=new Array(16);for(let c=0;c<4;c++)for(let r=0;r<4;r++){let s=0;for(let k=0;k<4;k++)s+=a[k*4+r]*b[c*4+k];o[c*4+r]=s;}return o;},
  tr(x,y,z){return [1,0,0,0,0,1,0,0,0,0,1,0,x,y,z,1];},
  rx(a){const c=Math.cos(a),s=Math.sin(a);return [1,0,0,0,0,c,s,0,0,-s,c,0,0,0,0,1];},
  ry(a){const c=Math.cos(a),s=Math.sin(a);return [c,0,-s,0,0,1,0,0,s,0,c,0,0,0,0,1];},
  rz(a){const c=Math.cos(a),s=Math.sin(a);return [c,s,0,0,-s,c,0,0,0,0,1,0,0,0,0,1];},
  sc(k){return [k,0,0,0,0,k,0,0,0,0,k,0,0,0,0,1];},
  chain(...ms){return ms.reduce((a,b)=>M.mul(a,b));}
};
const CAMZ=6, FOV=30*Math.PI/180, HH=CAMZ*Math.tan(FOV/2);
let HW=HH;
const wx=sx=>(sx-0.5)*2*HW, wy=sy=>(0.5-sy)*2*HH;

/* ---------- WebGL ---------- */
const gl=cv.getContext('webgl2',{antialias:false,alpha:false,premultipliedAlpha:false});
let DPR=1,W=1,H=1;
let hasFloat=gl&&gl.getExtension('EXT_color_buffer_float');

/* one strand function for every shape; strands are 3D curves seen through a perspective camera */
const STRAND=`
uniform mat4 uVP, uM; uniform int uMode; uniform vec4 uP0,uP1,uP2; uniform float uRev, uTime;
#define PI 3.14159265
// One piece of the file on its way along the cable: 1 inside a piece, 0 between two.
float piece(float u){ float x=fract(u*uP2.y-uTime*0.10); return smoothstep(0.,0.2,x)*(1.-smoothstep(0.42,0.62,x)); }
vec3 SP(float u, vec4 s1, vec4 s2){
  float phi=s2.z*2.*PI;
  if(uMode==0){
    // FAN, axis +x from the origin. A strand leaves along the axis (after an optional shared stem),
    // bends early towards its own angle, then flows on in a long soft curve with a gentle wave.
    // Growth = the strand gets longer (arc length is revealed), never a scale-up.
    float L=uP0.x, spr=uP0.y, droop=uP0.z, zs=uP0.w;
    float stem0=uP1.z, kb=uP2.x>0.?uP2.x:1.;
    float lf=stem0+(1.-stem0)*mix(0.5,1.0,s2.x);
    float S=min(u*lf, uRev);                       // arc length shown so far (0..1 of L)
    float stem=uP1.z;
    float th0=s1.x*spr;
    float s0=uP1.x*kb*mix(0.7,1.35,fract(s2.y*3.1));
    float wav=uP1.y*(0.4+abs(s1.x));
    vec2 p=vec2(0.); float ds=S/20.;
    for(int i=0;i<20;i++){
      float s=(float(i)+0.5)*ds; float sb=max(s-stem,0.);
      float sn=sb/kb; float fr=mix(1.6,3.6,fract(s2.w*1.71))*(1.+uP2.y); float sp=0.35+0.55*fract(s2.x*9.13);
      float th=th0*mix(1.-exp(-sb/s0),1.-exp(-pow(sb/s0,2.)),uP1.w)
        + uP1.w*(1.-uP2.z)*th0*0.55*fract(s1.w*5.3+0.2)*sn
        + (wav+uP1.w*mix(0.06,0.2,fract(s2.y*7.1)))*sin(sn*fr+s2.w-uTime*sp*1.4)*smoothstep(0.,0.35,sn)
        - droop/kb*sb*(0.6+0.8*s2.y)*smoothstep(0.,0.1*kb,sb);
      if(droop>0.) th=max(th,-1.62);
      p+=vec2(cos(th),sin(th))*ds;
    }
    p*=L;
    float az=(s2.z-0.5)*1.4;
    vec3 q=vec3(p.x, p.y*cos(az), p.y*sin(az)*zs);
    q.z+=step(0.965,s1.y)*1.7*smoothstep(0.,0.3,S);   // a few strands pass close to the lens (soft, out of focus)
    return q;
  } else if(uMode==1){     // HYPER: straight strands between two rings (thin beam or hourglass)
    float X=uP0.x, R=uP0.y*(1.+uP0.w*(s2.x-0.5)), D=uP0.z;
    float ph=(floor(s2.z*72.)+0.5)/72.*2.*PI;
    return mix(vec3(-X, R*cos(ph), R*sin(ph)), vec3(X, R*cos(ph+D), R*sin(ph+D)), u);
  } else if(uMode==3){     // CABLE: a bundle along a line that can wave, wind around a second one, or bend into a ring
    float L=uP0.x, A=max(uP0.y,0.001), th=A*(u-0.5), h=sin(th*0.5);
    float wv=u*uP1.w*2.*PI+uTime*0.25;
    vec3 c=vec3(L*sin(th)/A, 2.*L*h*h/A+uP1.z*sin(wv), uP1.z*0.8*cos(wv*0.8));
    vec3 n=vec3(-sin(th),cos(th),0.);
    float a=uP1.x*2.*PI*(u-0.5)+uP1.y;
    float b=phi+uP2.w*2.*PI*u;
    float r=uP0.z*(0.35+0.65*sqrt(s2.x))*(1.+0.9*uP2.x*piece(u));
    return c+n*(uP0.w*cos(a)+r*cos(b))+vec3(0.,0.,1.)*(uP0.w*sin(a)+r*sin(b));
  } else {                 // IRIS: radial fibres on a shallow cone, facing the camera
    float r0=uP0.x, r1=uP0.y*(0.86+0.24*s2.x);
    float r=mix(r0,r1,u);
    float a=phi+uP0.w*u*s1.x;
    return vec3(cos(a)*r, sin(a)*r, -uP0.z*(r-r0));
  }
}`;
const VS_STRAND=`#version 300 es
precision highp float;
in vec2 aB; in vec4 aS1; in vec4 aS2;
${STRAND}
uniform vec2 uRes; uniform float uDpr, uFill, uAlpha, uWidth, uFocus, uDof, uRevFrom;
uniform vec4 uCut;   // x: screen x of the cut edge, y: 1 = keep the right side, z: alpha beyond the edge, w: edge glow
uniform vec3 uHi,uMid,uDeep;
out vec3 vCol; out float vA; out float vX; out float vCore;
vec2 scr(vec4 c){ return c.xy/c.w*0.5*uRes; }
void main(){
  float u=aB.x; float e=0.006;
  vec4 c0=uVP*uM*vec4(SP(u,aS1,aS2),1.);
  vec4 ca=uVP*uM*vec4(SP(max(u-e,0.),aS1,aS2),1.);
  vec4 cb=uVP*uM*vec4(SP(min(u+e,1.),aS1,aS2),1.);
  if(c0.w<0.08){ gl_Position=vec4(2.,2.,2.,1.); vA=0.; return; }
  vec2 s0=scr(c0), sa=scr(ca), sb=scr(cb);
  vec2 dir=sb-sa; dir=length(dir)>1e-4?normalize(dir):vec2(1.,0.);
  vec2 n=vec2(-dir.y,dir.x);
  float persp=${CAMZ.toFixed(1)}/c0.w;
  float base=uWidth*uDpr*persp*(0.55+0.9*aS1.y);
  float coc=abs(c0.w-uFocus)*uDof*uDpr;
  float wpx=base+coc;
  vec2 sp=s0+n*aB.y*(wpx*0.5+uDpr*0.9);
  gl_Position=vec4(sp/(0.5*uRes)*c0.w, c0.z, c0.w);
  // visibility
  float vis=uAlpha*step(aS1.w,uFill);
  if(uMode==0){
    float kb=uP2.x>0.?uP2.x:1.;
    float lfv=uP1.z+(1.-uP1.z)*mix(0.5,1.0,aS2.x), S=u*lfv;
    vis*=1.-smoothstep(uRev-0.06*kb,uRev+0.0001,S);
    float ub=clamp((S-uP1.z)/(1.-uP1.z),0.,1.);
    vis*=1.-smoothstep(0.55,1.0,ub)*0.9;
    vis*= uP1.z>0. ? mix(0.012,1.,smoothstep(uP1.z,uP1.z+0.3*kb,S)) : mix(0.1,1.,smoothstep(0.,0.35,S));
  } else {
    float along = uRevFrom>0.5 ? 1.-u : u;
    vis*=1.-smoothstep(uRev-0.04,uRev,along);
    if(uMode==3) vis*=mix(1.,0.3+1.5*piece(u),uP2.x);
  }
  vis*=clamp(base/wpx,0.,1.)*(0.3+0.9*aS1.z*aS1.z);
  float xs=s0.x/uRes.x+0.5;
  float side = uCut.y>0.5 ? xs-uCut.x : uCut.x-xs;
  float roff=uMode==0?(fract(aS2.w*3.71+aS1.w*1.3)-0.3)*0.035:0.;
  float beyond=1.-smoothstep(-0.022,0.006,side+roff);
  vis*=mix(1.,uCut.z,beyond);
  float edge=exp(-pow(side*uRes.x/(10.*uDpr),2.))*uCut.w;
  // colour
  vec3 col;
  if(uMode==0){ float m=abs(aS1.x)*0.9+u*0.45; col=mix(uHi,uMid,smoothstep(0.05,0.55,m)); col=mix(col,uDeep,smoothstep(0.55,1.25,m)); }
  else if(uMode==1){ float m=abs(u-0.5)*2.; col=mix(uHi,uMid,smoothstep(0.,0.6,m)); col=mix(col, mix(uDeep,uMid*1.1,aS2.w/6.283), smoothstep(0.55,1.,m));
    col=mix(col, mix(uDeep*1.3,uHi,step(0.7,fract(aS1.w*7.7))), 0.35*fract(aS1.w*3.3)); }
  else if(uMode==3){ col=mix(mix(uMid,uDeep,aS2.x*0.8),mix(uHi,uMid,aS2.x*0.7),uP2.z); col=mix(col,uHi,0.45*uP2.x*piece(u)); }
  else { col=mix(uHi,uMid,smoothstep(0.,0.45,u)); col=mix(col,uDeep,smoothstep(0.4,1.,u)); vis*=mix(1.1,0.7,u)*smoothstep(0.,0.08,u); }
  col+=uHi*edge*0.35;
  vCol=col; vA=vis; vX=aB.y; vCore=clamp(base/3.,0.,1.);
}`;
const FS_STRAND=`#version 300 es
precision highp float;
in vec3 vCol; in float vA; in float vX; in float vCore; out vec4 o;
void main(){ float prof=exp(-vX*vX*2.4); float hl=exp(-vX*vX*14.)*vCore*0.6; float a=(prof+hl)*vA; o=vec4(vCol*a,a); }`;
const VS_BEAD=`#version 300 es
precision highp float;
in vec4 aS1; in vec4 aS2; in vec2 aBd;
${STRAND}
uniform vec2 uRes; uniform float uDpr, uAlpha; uniform vec4 uCut;
out float vA;
void main(){
  float u=aBd.x;
  if(uMode==0 && uCut.w>0.001 && aBd.y<0.45){
    float wx0=uCut.x-(fract(aS2.w*3.71+aS1.w*1.3)-0.3)*0.035-0.008;
    float up=0., xp=2., uc=-1.;
    for(int i=1;i<=28;i++){ float uu=float(i)/28.; vec4 cc=uVP*uM*vec4(SP(uu,aS1,aS2),1.);
      if(cc.w<0.08){ up=uu; continue; }
      float xx=cc.x/cc.w*0.5+0.5;
      if(xx<wx0 && xp<1.9){ uc=mix(up,uu,clamp((xp-wx0)/max(xp-xx,1e-4),0.,1.)); break; }
      up=uu; xp=xx; }
    if(uc<0.){ gl_Position=vec4(2.,2.,2.,1.); vA=0.; return; }
    vec4 cw=uVP*uM*vec4(SP(uc,aS1,aS2),1.);
    float r1=fract(aS2.w*7.31+aBd.y*3.7), r2=fract(aS2.w*13.7+aBd.x*5.3);
    cw.x+=(r1-0.5)*0.006*2.*cw.w;
    vA=uAlpha*uCut.w*mix(0.7,1.9,r2)*(0.55+0.45*aS1.z);
    float wsz=min(uRes.x,uRes.y*1.6)/(1440.*uDpr);
    gl_PointSize=min((3.0+r2*r2*10.)*(${CAMZ.toFixed(1)}/cw.w)*mix(0.6,1.,clamp(wsz,0.,1.)),13.)*uDpr;
    vA*=mix(0.55,1.,clamp(wsz*1.6,0.,1.));
    if(r1>0.93){ gl_PointSize=min(gl_PointSize*7.,110.*uDpr); vA*=0.16; }
    gl_Position=cw; return;
  }
  vec4 c=uVP*uM*vec4(SP(u,aS1,aS2),1.);
  if(c.w<0.08){gl_Position=vec4(2.,2.,2.,1.);vA=0.;return;}
  float xs=c.x/c.w*0.5+0.5;
  float side = uCut.y>0.5 ? xs-uCut.x : uCut.x-xs;
  float vis=uAlpha*smoothstep(-0.002,0.01,side);
  float edge=exp(-pow(side*uRes.x/(16.*uDpr),2.));
  vis*=mix(0.35,1.6,edge)*(1.-smoothstep(uRev-0.04,uRev,u))*smoothstep(0.2,0.45,u);
  vA=vis; gl_PointSize=(1.4+aBd.y*2.4)*uDpr*(${CAMZ.toFixed(1)}/c.w);
  gl_Position=c;
}`;
const FS_BEAD=`#version 300 es
precision highp float; in float vA; out vec4 o; uniform vec3 uHi;
void main(){ vec2 d=gl_PointCoord-0.5; float a=smoothstep(0.5,0.0,length(d))*vA; o=vec4(uHi*a*1.8,a); }`;
const VS_BOKEH=`#version 300 es
precision highp float;
in vec4 aP; uniform vec2 uRes; uniform float uTime, uAlpha, uDpr, uShift;
out float vA;
void main(){
  float sp=0.35+aP.w;
  vec2 p=vec2(fract(aP.x - uTime*0.012*sp - uShift*0.05*sp), fract(aP.y + sin(uTime*0.3+aP.w*9.)*0.01 - uShift*0.03*sp));
  vA=uAlpha*(0.3+0.7*aP.w);
  gl_PointSize=(10.+aP.z*aP.z*150.)*uDpr*uRes.y/(900.*uDpr);
  gl_Position=vec4(p.x*2.-1.,1.-p.y*2.,0.,1.);
}`;
const FS_BOKEH=`#version 300 es
precision highp float; in float vA; out vec4 o; uniform vec3 uMid;
void main(){ float d=length(gl_PointCoord-0.5)*2.; float a=(smoothstep(1.,0.55,d)*0.5+smoothstep(1.,0.85,d)*0.2)*vA*0.42; o=vec4(uMid*a,a);}`;
const VS_Q=`#version 300 es
in vec2 aQ; out vec2 vUv; void main(){vUv=aQ*0.5+0.5; gl_Position=vec4(aQ,0.,1.);}`;
const FS_BLUR=`#version 300 es
precision highp float; in vec2 vUv; out vec4 o; uniform sampler2D uT; uniform vec2 uD;
void main(){ vec4 c=texture(uT,vUv)*0.227027;
  c+=(texture(uT,vUv+uD*1.3846)+texture(uT,vUv-uD*1.3846))*0.316216;
  c+=(texture(uT,vUv+uD*3.2308)+texture(uT,vUv-uD*3.2308))*0.070270; o=c; }`;
const FS_COMP=`#version 300 es
precision highp float; in vec2 vUv; out vec4 o;
uniform sampler2D uS,uB1,uB2; uniform vec3 uBg,uHi; uniform vec4 uGlow, uGlow2; uniform vec2 uRes;
void main(){
  vec3 s=texture(uS,vUv).rgb, b1=texture(uB1,vUv).rgb, b2=texture(uB2,vUv).rgb;
  vec3 c=s+b1*0.26+b2*0.34;
  vec2 px=vec2(vUv.x,1.-vUv.y)*uRes;
  float d=length(px-uGlow.xy)/(uGlow.w*uRes.y+1.);
  c+=uHi*(exp(-d*d)*0.9+exp(-d*d*0.08)*0.08)*uGlow.z;
  float d2=length(px-uGlow2.xy)/(uGlow2.w*uRes.y+1.);
  c+=uHi*(exp(-d2*d2)*0.9+exp(-d2*d2*0.08)*0.08)*uGlow2.z;
  c=vec3(1.)-exp(-c*0.95);
  o=vec4(uBg+c*(1.-uBg),1.);
}`;
function shd(t,src){const s=gl.createShader(t);gl.shaderSource(s,src);gl.compileShader(s);if(!gl.getShaderParameter(s,gl.COMPILE_STATUS))throw new Error(gl.getShaderInfoLog(s));return s;}
function prog(v,f){const p=gl.createProgram();gl.attachShader(p,shd(gl.VERTEX_SHADER,v));gl.attachShader(p,shd(gl.FRAGMENT_SHADER,f));gl.bindAttribLocation(p,0,'aQ');gl.linkProgram(p);if(!gl.getProgramParameter(p,gl.LINK_STATUS))throw new Error(gl.getProgramInfoLog(p));p.u={};const n=gl.getProgramParameter(p,gl.ACTIVE_UNIFORMS);for(let i=0;i<n;i++){const a=gl.getActiveUniform(p,i);p.u[a.name]=gl.getUniformLocation(p,a.name);}return p;}

let pS,pB,pK,pBl,pC,vaoK,vaoQ;
const SEG=96;
const rndF=seed=>{let a=seed;return()=>{a|=0;a=a+0x6D2B79F5|0;let t=Math.imul(a^a>>>15,1|a);t=t+Math.imul(t^t>>>7,61|t)^t;return((t^t>>>14)>>>0)/4294967296;}};
function buf(data,loc,size,div){const b=gl.createBuffer();gl.bindBuffer(gl.ARRAY_BUFFER,b);gl.bufferData(gl.ARRAY_BUFFER,data,gl.STATIC_DRAW);if(loc<0)return;gl.enableVertexAttribArray(loc);gl.vertexAttribPointer(loc,size,gl.FLOAT,false,0,0);if(div)gl.vertexAttribDivisor(loc,div);}
/* a strand set: seeds + strand VAO + bead VAO */
function makeSet(n,seed,kfn,nb,segs=SEG){
  const rnd=rndF(seed), randn=()=>{let u=0,v=0;while(!u)u=rnd();while(!v)v=rnd();return Math.sqrt(-2*Math.log(u))*Math.cos(6.2831853*v);};
  const s1=new Float32Array(n*4), s2=new Float32Array(n*4);
  for(let i=0;i<n;i++){ s1.set([kfn(rnd,randn), rnd(), rnd(), rnd()],i*4); s2.set([rnd(), 0.8+rnd()*0.45, rnd(), rnd()*6.2832],i*4); }
  const base=new Float32Array((segs+1)*4); for(let i=0;i<=segs;i++) base.set([i/segs,-1,i/segs,1],i*4);
  const vao=gl.createVertexArray(); gl.bindVertexArray(vao);
  buf(base,gl.getAttribLocation(pS,'aB'),2,0); buf(s1,gl.getAttribLocation(pS,'aS1'),4,1); buf(s2,gl.getAttribLocation(pS,'aS2'),4,1);
  let vaoB=null;
  if(nb){
    const b1=new Float32Array(nb*4),b2=new Float32Array(nb*4),bd=new Float32Array(nb*2);
    for(let i=0;i<nb;i++){const k=Math.floor(rnd()*n); b1.set(s1.subarray(k*4,k*4+4),i*4); b2.set(s2.subarray(k*4,k*4+4),i*4); bd.set([0.15+0.85*Math.pow(rnd(),0.6),rnd()],i*2);}
    vaoB=gl.createVertexArray(); gl.bindVertexArray(vaoB);
    buf(b1,gl.getAttribLocation(pB,'aS1'),4,1); buf(b2,gl.getAttribLocation(pB,'aS2'),4,1); buf(bd,gl.getAttribLocation(pB,'aBd'),2,1);
  }
  gl.bindVertexArray(null);
  return {n,vao,vaoB,nb,segs};
}
let FAN_A,FAN_B,HYP,CAB,IRIS,gTime=0;
function initGL(){
  pS=prog(VS_STRAND,FS_STRAND); pB=prog(VS_BEAD,FS_BEAD); pK=prog(VS_BOKEH,FS_BOKEH); pBl=prog(VS_Q,FS_BLUR); pC=prog(VS_Q,FS_COMP);
  const fanK=(r,rn)=>clamp(r()<0.7?Math.round(rn()*2.4)/2.4*0.42+rn()*0.04:rn()*0.4,-1.25,1.25);
  const heroK=(r,rn)=>{const sg=r()<0.5?-1:1;let a=Math.pow(r(),0.55);if(r()<0.55)a=Math.round(a*7)/7+rn()*0.03;return clamp(sg*(0.04+0.7*a),-0.8,0.8);};
  FAN_A=makeSet(300,11,heroK,700);
  FAN_B=makeSet(460,23,(r,rn)=>{const sg=r()<0.5?-1:1;return sg*(0.03+0.72*Math.pow(r(),0.85));},260);
  HYP=makeSet(250,37,(r)=>r(),0);
  CAB=makeSet(90,41,(r)=>r(),0,240);
  IRIS=makeSet(720,51,(r,rn)=>rn()*0.5,0);
  const NK=30, kp=new Float32Array(NK*4), rnd=rndF(77); for(let i=0;i<NK;i++)kp.set([rnd(),rnd(),rnd(),rnd()],i*4);
  vaoK=gl.createVertexArray(); gl.bindVertexArray(vaoK); buf(kp,gl.getAttribLocation(pK,'aP'),4,1); vaoK.n=NK;
  vaoQ=gl.createVertexArray(); gl.bindVertexArray(vaoQ); buf(new Float32Array([-1,-1,1,-1,-1,1,1,1]),0,2,0);
  gl.bindVertexArray(null);
}
let fS,fA,fB,fC,fD,slow=false,sharp=new Sharpness();
const MAX_PIXELS=3840*2160;
function mkFbo(w,h){const t=gl.createTexture();gl.bindTexture(gl.TEXTURE_2D,t);
  gl.texImage2D(gl.TEXTURE_2D,0,hasFloat?gl.RGBA16F:gl.RGBA8,w,h,0,gl.RGBA,hasFloat?gl.HALF_FLOAT:gl.UNSIGNED_BYTE,null);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MIN_FILTER,gl.LINEAR);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_MAG_FILTER,gl.LINEAR);
  gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_S,gl.CLAMP_TO_EDGE);gl.texParameteri(gl.TEXTURE_2D,gl.TEXTURE_WRAP_T,gl.CLAMP_TO_EDGE);
  const f=gl.createFramebuffer();gl.bindFramebuffer(gl.FRAMEBUFFER,f);gl.framebufferTexture2D(gl.FRAMEBUFFER,gl.COLOR_ATTACHMENT0,gl.TEXTURE_2D,t,0);return{f,t,w,h};}
function resize(){
  // The real pixels of the screen, and at least 1.5 for each CSS pixel: thin lines stay smooth.
  const own=devicePixelRatio||1, full=slow?Math.min(own,1.6):clamp(own,1.5,2);
  DPR=Math.min(full,Math.sqrt(MAX_PIXELS/(innerWidth*innerHeight)))*sharp.value;
  W=Math.round(innerWidth*DPR); H=Math.round(innerHeight*DPR);
  cv.width=W; cv.height=H; HW=HH*innerWidth/innerHeight;
  if(!gl) return;
  for(const old of [fS,fA,fB,fC,fD]) if(old){gl.deleteFramebuffer(old.f);gl.deleteTexture(old.t);}
  fS=mkFbo(W,H); fA=mkFbo(W>>2,H>>2); fB=mkFbo(W>>2,H>>2); fC=mkFbo(W>>3,H>>3); fD=mkFbo(W>>3,H>>3);
}
const HEX=h=>[parseInt(h.slice(1,3),16)/255,parseInt(h.slice(3,5),16)/255,parseInt(h.slice(5,7),16)/255];
const lin=c=>c.map(v=>Math.pow(v,2.0));
const C_HI=lin(HEX('#ffccfa')),C_MID=lin(HEX('#a577ff')),C_DEEP=lin(HEX('#6d5bff')),C_BG=HEX('#150a35');

/* ---------- the scene, keyed to the reel's timeline (mirrored: the reel's left is our right) ---------- */
const portrait=()=>innerWidth/innerHeight<1||innerWidth<=820;
const TR={
  // hero fan: the camera moves into it, the strand ends form the edge, then that curtain slides away
  aGrow: track([[0.2,0],[0.4,0.26],[0.6,0.43],[1.0,0.72],[1.5,0.9],[2.1,1]]),
  aCut:  track([[3.2,0.47],[3.6,0.48],[4.6,0.53],[7.0,0.55],[8.6,0.47],[9.2,0.48],[9.6,0.55]]),
  aBeyond: track([[3.2,0.3],[3.45,0.06],[3.7,0]]),
  aDolly:track([[3.2,0],[3.6,0.5],[4.0,2.4],[4.4,3.2],[5.4,3.5]]),
  aYaw:  track([[3.2,0],[4.6,0.18],[8.6,0.3]]),
  aShift:track([[9.2,0],[9.6,0.03],[10.2,0.08],[11.5,0.35]]),
  aAlpha:track([[8.8,1],[10.2,0]]),
  w2X:   track([[8.5,0.38],[9.1,0.49],[9.25,0.52],[9.8,0.58],[10.5,0.62],[11.5,0.7]]),
  aOx:   track([[7.0,0],[9.2,0]]),
  // node fan: one line grows out of the curtain edge, passes a node, splits into a brush that lengthens and droops,
  // then the camera swings and the brush opens up and down while the node slides to the edge
  nX:    track([[4.6,0.545],[5.3,0.565],[7.0,0.6],[7.4,0.65],[7.8,0.73],[8.2,0.79],[8.6,0.86],[8.9,0.92],[9.2,0.98],[9.6,1.08]]),
  nY:    track([[4.6,0.49],[8.2,0.5],[8.6,0.42],[8.9,0.33],[9.2,0.25],[9.6,0.18]]),
  bTip:  track([[4.15,0],[4.4,0.6],[4.6,1]]),
  bRev:  track([[4.6,0],[4.7,0.2],[4.85,0.38],[5.0,0.52],[5.2,0.68],[5.5,0.86],[5.9,1]]),
  bLen:  track([[4.6,1.3],[7.0,1.3],[7.8,1.12],[8.2,1.15],[9.2,1.3]]),
  bSpr:  track([[4.6,1.0],[7.0,1.1],[7.8,1.8],[8.2,2.2],[9.2,2.2]]),
  bDroop:track([[4.6,2.2],[7.0,2.0],[7.6,0.9],[8.2,0.2],[9.2,0.1]]),
  bAlpha:track([[8.8,1],[9.6,0.5],[10.4,0]]),
  // two cables arrive from two sides and wind into one
  kRev:  track([[9.3,0],[10.6,1]]),
  kSep:  track([[9.3,0.5],[10.5,0.42],[12.2,0.05],[12.7,0.02]]),
  kTurn: track([[9.3,0.9],[10.5,1.3],[12.2,3.2],[12.9,3.5]]),
  kY:    track([[9.3,0.34],[12.2,0.34],[13.4,0.44]]),
  kAlpha:track([[9.2,0],[9.5,1],[12.5,1],[12.95,0]]),
  // the rope opens into an hourglass and closes again
  cR:    track([[12.4,0.05],[13.0,0.14],[13.5,0.7],[14.0,1.2],[14.5,1.35],[15.5,1.35],[16.1,0.5],[16.5,0.07]]),
  cD:    track([[12.4,0.5],[13.5,2.2],[14.2,2.75],[16.5,2.75]]),
  cRoll: track([[12.4,0],[13.2,-0.22],[14.2,0],[15.5,0],[16.5,0.1]]),
  cYaw:  track([[12.4,0],[13.3,0.35],[14.2,0.1],[15.5,0.1],[16.2,0]]),
  cW:    track([[12.4,1.5],[14.0,3.4],[15.5,3.4],[16.5,1.6]]),
  cAlpha:track([[12.4,0],[12.9,1],[16.2,1],[16.6,0]]),
  // the cable that carries the pieces, then bends until its two ends meet
  sAlpha:track([[16.1,0],[16.5,1],[21.7,1],[22.5,0]]),
  sTube: track([[16.1,0.05],[17.0,0.13],[18.4,0.13],[19.8,0.075]]),
  sPiece:track([[16.5,0],[17.1,1],[18.6,1],[19.6,0]]),
  sWave: track([[16.3,0],[17.1,0.13],[18.4,0.13],[19.4,0]]),
  sBend: track([[18.2,0],[19.0,0.38],[19.85,1]]),
  sX:    track([[18.2,0.5],[19.85,0.7],[21.4,0.7],[23.0,0.5]]),
  sY:    track([[15.5,0.44],[16.5,0.33],[18.2,0.33],[19.85,0.49],[21.4,0.49],[23.0,0.4]]),
  sRad:  track([[19.85,0.92],[21.4,0.92],[23.0,0.34]]),
  sTilt: track([[21.4,0],[23.0,0.5]]),
  // the ring opens
  dAlpha:track([[21.4,0],[22.2,1]]),
  dLen:  track([[21.4,0.01],[22.2,0.3],[23.0,0.65]])
};
// fan origin on screen; the reel is mirrored, so the fan's +x points left
function fanM(ox,oy,ang,yaw,z){
  return M.chain(M.tr(wx(ox),wy(oy),z), [-1,0,0,0,0,1,0,0,0,0,1,0,0,0,0,1], M.rz(ang), M.ry(yaw));
}
function scene(tau,introT){
  const P=portrait(); const out=[];
  const grow = still?1:TR.aGrow(introT);           // strands lengthen from the edge, reel f6–f40
  const fill = still?1:lerp(0.3,1,eo(clamp((introT-0.3)/1.7)));
  const settle = still?1:seg(introT,1.9,3.0);                 // reel 2.0–3.0 s: far part dims behind a soft edge
  let glow=[0,0,0,0.02], glow2=[0,0,0,0.02];
  // ---- hero fan
  if(tau<11.6){
    const beyond = tau<=3.2 ? lerp(1,0.3,settle) : TR.aBeyond(tau);
    const sh=TR.aShift(tau);
    const cutX = (tau<=3.2 ? 0.47 : TR.aCut(tau)) + sh;
    const oy=(P?0.36:0.55)+0.25*seg(tau,3.4,4.4)*(1-seg(tau,7.0,8.4));
    out.push({set:FAN_A,mode:0,M:fanM(1.0+sh+TR.aOx(tau),oy,0,TR.aYaw(tau),TR.aDolly(tau)),
      p0:[2.1*HW*(P?1.5:1),(P?2.0:2.05)*lerp(1,0.38,seg(tau,7.0,8.4)),0.35*seg(tau,3.4,4.4)*(1-seg(tau,7.0,8.4)),0.45],p1:[0.3,0.012+0.22*seg(tau,3.4,4.4)-0.17*seg(tau,7.0,8.4),0,1],p2:[0,2.2*seg(tau,3.4,4.4)-1.6*seg(tau,7.0,8.4),0,0],rev:grow,fill:fill*lerp(1,0.3,seg(tau,7.0,8.0)),alpha:TR.aAlpha(tau)*lerp(1,0.8,seg(tau,3.4,4.2))*lerp(1,0.75,seg(tau,7.0,8.0)),focus:CAMZ-TR.aDolly(tau)*0.9,
      cut:[cutX,1,beyond,tau>3.2?seg(tau,3.2,3.4)*(1-seg(tau,7.2,8.2)):settle*0.6],width:2.1,beads:tau>3.2?0.9:settle*0.6});
  }
  // ---- node fan (line → node → brush)
  if(tau>4.1&&tau<11.7){
    const L=TR.bLen(tau)*HW*(P?1.5:1);
    const nx=TR.nX(tau), ny=P?lerp(0.42,TR.nY(tau),seg(tau,8.2,9.2)):TR.nY(tau);
    const ox=Math.max(1.06,nx+0.03), stemW=(ox-nx)*2*HW, Lt=L+stemW, st=stemW/Lt;
    out.push({set:FAN_B,mode:0,M:fanM(ox,ny,0,0.15*seg(tau,5.2,7.0),0),
      p0:[Lt,TR.bSpr(tau)*(P?0.85:1),TR.bDroop(tau),0.55],p1:[0.3,0.03,st,1],p2:[L/Lt,0,0.85*seg(tau,7.2,8.2),0],
      rev:st*TR.bTip(tau)+(1-st)*TR.bRev(tau),fill:lerp(0.55,0.9,seg(tau,7.0,8.2)),alpha:TR.bAlpha(tau)*lerp(0.75,0.8,seg(tau,7.0,8.0)),
      cut:tau>8.45?[TR.w2X(tau),1,1-seg(tau,8.5,9.05),seg(tau,8.55,9.0)*(1-seg(tau,10.4,11.2))]:[-1,1,1,0],width:lerp(2.8,1.9,seg(tau,7.0,8.2)),beads:tau>8.45?0.9:0.6,focus:CAMZ+2.8*(1-seg(tau,7.0,8.0))});
    glow=[(nx+0.06)*W, ny*H, 0.5*seg(TR.bTip(tau),0.85,1)*TR.bAlpha(tau), 0.012];
  }
  const cable=(set,o)=>out.push({set,mode:3,M:o.M,p0:[o.len,o.bend||0,o.tube,o.sep||0],p1:[o.turn||0,o.phase||0,o.wave||0,1.3],
    p2:[o.piece||0,7,o.tint,o.twist],rev:o.rev??1.05,revFrom:o.from||0,fill:1,alpha:o.alpha,cut:[-1,1,1,0],width:1.7,beads:0});
  // ---- two halves, one key
  if(tau>9.2&&tau<12.95){
    const y=wy(P?0.3:TR.kY(tau)), sep=TR.kSep(tau)*(P?0.8:1);
    for(const side of [0,1]) cable(CAB,{M:M.tr(0,y,0),len:2.5*HW,tube:0.05,sep,turn:TR.kTurn(tau)*(P?0.6:1),phase:side*Math.PI+0.4,
      tint:side,twist:1.5,rev:TR.kRev(tau)*1.05,from:side,alpha:TR.kAlpha(tau)*0.5});
  }
  // ---- hourglass
  if(tau>12.4&&tau<16.6){
    const R=TR.cR(tau)*(P?0.75:1);
    out.push({set:HYP,mode:1,M:M.chain(M.tr(0,wy(P?0.36:tau<15.5?TR.kY(tau):TR.sY(tau)),0),M.rz(TR.cRoll(tau)),M.ry(TR.cYaw(tau))),
      p0:[2*HW*0.62*(P?1.3:1),R,TR.cD(tau),0.15],p1:[0,0,0,0],p2:[0,0,0,0],rev:1.05,fill:1,
      alpha:TR.cAlpha(tau)*lerp(0.3,0.5,clamp(R/1.2)),cut:[-1,1,1,0],width:TR.cW(tau),beads:0});
  }
  // ---- the cable, then the ring; the ring opens into the iris behind the dashboard
  if(tau>16.1){
    const bend=TR.sBend(tau), R=TR.sRad(tau)*(P?0.62:1), len=lerp(2.9*HW,2*Math.PI*R,bend);
    const x=P?0.5:TR.sX(tau), y=P?lerp(0.3,0.25,seg(tau,21.4,23)):TR.sY(tau);
    const turn=TR.cRoll(tau)*(1-seg(tau,18.2,19.6)), at=M.chain(M.tr(wx(x),wy(y),0),M.rx(TR.sTilt(tau)));
    if(tau<22.5) cable(CAB,{M:M.chain(at,M.tr(0,-R*bend,0),M.rz(turn)),len,bend:bend*2*Math.PI,tube:TR.sTube(tau)*(P?0.75:1),wave:TR.sWave(tau),
      piece:TR.sPiece(tau),tint:0.5,twist:3,alpha:TR.sAlpha(tau)*0.5});
    if(tau>19.5) glow2=[x*W,(y-R/(2*HH))*H,0.55*seg(tau,19.6,19.9)*(1-seg(tau,20.1,21)),0.012]; // the two ends meet
    if(tau>21.4) out.push({set:IRIS,mode:2,M:at,p0:[R,R+TR.dLen(tau)*(P?0.62:1),0.25,0.4],p1:[0,0,0,0],rev:1.05,
      fill:lerp(0.45,1,seg(tau,21.6,23)),alpha:TR.dAlpha(tau),cut:[-1,1,1,0],width:1.6,beads:0});
  }
  return {objs:out, glow, glow2, bokeh:(still?1:seg(introT,0.9,1.8))*(1-seg(tau,3.3,4.6))};
}

/* ---------- draw ---------- */
let VP=null;
function setCommon(p,o){
  gl.uniformMatrix4fv(p.u.uVP,false,VP); gl.uniformMatrix4fv(p.u.uM,false,o.M);
  gl.uniform1i(p.u.uMode,o.mode); gl.uniform4fv(p.u.uP0,o.p0); gl.uniform4fv(p.u.uP1,o.p1); gl.uniform4fv(p.u.uP2,o.p2||[0,0,0,0]); gl.uniform1f(p.u.uRev,o.rev); gl.uniform1f(p.u.uTime,gTime);
  gl.uniform2f(p.u.uRes,W,H); gl.uniform1f(p.u.uDpr,DPR); gl.uniform4fv(p.u.uCut,o.cut);
}
function drawObj(o){
  if(o.alpha<=0.003) return;
  gl.useProgram(pS); setCommon(pS,o);
  gl.uniform1f(pS.u.uRevFrom,o.revFrom||0); gl.uniform1f(pS.u.uFill,o.fill); gl.uniform1f(pS.u.uAlpha,o.alpha);
  gl.uniform1f(pS.u.uWidth,o.width); gl.uniform1f(pS.u.uFocus,o.focus||CAMZ); gl.uniform1f(pS.u.uDof,o.mode===1||o.mode===3?1.2:2.2);
  gl.uniform3fv(pS.u.uHi,C_HI); gl.uniform3fv(pS.u.uMid,C_MID); gl.uniform3fv(pS.u.uDeep,C_DEEP);
  gl.bindVertexArray(o.set.vao); gl.drawArraysInstanced(gl.TRIANGLE_STRIP,0,(o.set.segs+1)*2,Math.ceil(o.set.n*detail()));
  if(o.beads>0.01&&o.set.vaoB){
    gl.useProgram(pB); setCommon(pB,o);
    gl.uniform1f(pB.u.uAlpha,o.beads*o.alpha); gl.uniform3fv(pB.u.uHi,C_HI);
    gl.bindVertexArray(o.set.vaoB); gl.drawArraysInstanced(gl.POINTS,0,1,Math.ceil(o.set.nb*detail()));
  }
}
function blur(src,dst,dx,dy){gl.bindFramebuffer(gl.FRAMEBUFFER,dst.f);gl.viewport(0,0,dst.w,dst.h);gl.useProgram(pBl);gl.activeTexture(gl.TEXTURE0);gl.bindTexture(gl.TEXTURE_2D,src.t);gl.uniform1i(pBl.u.uT,0);gl.uniform2f(pBl.u.uD,dx/src.w,dy/src.h);gl.bindVertexArray(vaoQ);gl.drawArrays(gl.TRIANGLE_STRIP,0,4);}
function render(st,time,story){
  gTime=time;
  VP=M.mul(M.persp(FOV,W/H,0.05,60),M.tr(0,0,-CAMZ));
  gl.bindFramebuffer(gl.FRAMEBUFFER,fS.f); gl.viewport(0,0,W,H);
  gl.clearColor(0,0,0,1); gl.clear(gl.COLOR_BUFFER_BIT);
  gl.enable(gl.BLEND); gl.blendFunc(gl.ONE,gl.ONE);
  st.objs.forEach(drawObj);
  if(st.bokeh>0.01){gl.useProgram(pK);gl.uniform2f(pK.u.uRes,W,H);gl.uniform1f(pK.u.uTime,time);gl.uniform1f(pK.u.uAlpha,st.bokeh);gl.uniform1f(pK.u.uDpr,DPR);gl.uniform1f(pK.u.uShift,story);gl.uniform3fv(pK.u.uMid,C_MID);gl.bindVertexArray(vaoK);gl.drawArraysInstanced(gl.POINTS,0,1,vaoK.n);}
  gl.disable(gl.BLEND);
  blur(fS,fA,1,0); blur(fA,fB,0,1); blur(fB,fA,2,0); blur(fA,fB,0,2);
  blur(fB,fC,1,0); blur(fC,fD,0,1); blur(fD,fC,2,0); blur(fC,fD,0,2);
  gl.bindFramebuffer(gl.FRAMEBUFFER,null); gl.viewport(0,0,W,H); gl.useProgram(pC);
  gl.activeTexture(gl.TEXTURE0);gl.bindTexture(gl.TEXTURE_2D,fS.t);gl.uniform1i(pC.u.uS,0);
  gl.activeTexture(gl.TEXTURE1);gl.bindTexture(gl.TEXTURE_2D,fB.t);gl.uniform1i(pC.u.uB1,1);
  gl.activeTexture(gl.TEXTURE2);gl.bindTexture(gl.TEXTURE_2D,fD.t);gl.uniform1i(pC.u.uB2,2);
  gl.uniform3fv(pC.u.uBg,C_BG); gl.uniform3fv(pC.u.uHi,C_HI); gl.uniform4f(pC.u.uGlow,...st.glow); gl.uniform4f(pC.u.uGlow2,...st.glow2); gl.uniform2f(pC.u.uRes,W,H);
  gl.bindVertexArray(vaoQ); gl.drawArrays(gl.TRIANGLE_STRIP,0,4);
}


let ready=false;
function start(){
  ready=false; if(!gl) return;
  try{ if(!slow&&software()){ slow=true; sharp=new Sharpness(.4,.22); } initGL(); fS=fA=fB=fC=fD=null; resize(); ready=true; }catch{ /* no picture, same page */ }
}
start();
cv.addEventListener('webglcontextlost',e=>{e.preventDefault(); ready=false;});
cv.addEventListener('webglcontextrestored',()=>{hasFloat=gl.getExtension('EXT_color_buffer_float'); start();});
return {
  get ready(){return ready;},
  set still(on){still=on;},
  // The time since the last frame, while the picture moves.
  pace(gap){if(ready&&sharp.frame(gap)) resize();},
  resize(){if(ready) resize();},
  draw(tau,introT,time,shift){if(ready) render(scene(tau,introT),time,shift);},
};
}
