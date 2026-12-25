// All coordinates are in points, y down. Colors are premultiplied sRGB.
let glassSource = """
#include <metal_stdlib>
using namespace metal;

vertex float4 cover(uint id [[vertex_id]]) {
    return float4(id == 1 ? 3.0f : -1.0f, id == 2 ? 3.0f : -1.0f, 0.0f, 1.0f);
}

// Material
float bell(float x) { return exp2(-x*x); }
float2 turn(float2 p, float a) {
    float s = sin(a), c = cos(a);
    return float2(c*p.x-s*p.y,s*p.x+c*p.y);
}
float4 over(float4 a, float4 b) { return a + (1.0f-a.w)*b; }
float4 ink(float3 c, float a) { return float4(c*a,a); }
float3 pearl() { return float3(.94f,1.0f,1.0f); }
float3 deep() { return float3(.009f,.033f,.054f); }
constant float tau = 6.28318531f;

float4 orb(float2 p, constant float4 *u) {
    float t=u[0].z, think=u[2].x, voice=u[2].y, amp=u[2].z;
    float phase=u[1].w, d=length(p);
    float r=49.0f*smoothstep(.06f,.95f,phase);
    if (d>max(42.0f,r+14.0f)) return float4(0);
    float3 hue=u[3].xyz;
    float z=sqrt(saturate(1.0f-d*d/(r*r+.01f)));
    float body=1.0f-smoothstep(r-4.8f,r+2.2f,d);
    float facing=saturate(.50f+.005f*(p.x-p.y)+.18f*z);
    float3 glass=deep()+float3(.008f,.045f,.077f)*z;
    glass+=float3(.009f,.054f,.085f)*bell((d-r+6.0f)*.13f)*facing;
    float4 c=ink(glass,.93f*body);
    float energy=.34f+.052f*sin(t*1.85f)+.29f*think+amp*(.15f+.46f*voice);
    float band=bell((p.y-r*.86f*sin(t*1.30f))*.46f)*think*body;
    float rim=(.04f+.16f*facing)*bell((d-r+1.7f)*.94f);
    float3 light=hue*(rim+.135f*band+.17f*energy*body*bell(d*.047f));
    float ignition=1.0f-smoothstep(.03f,.47f,phase);
    float core=d/(.86f+energy+ignition*.46f);
    light+=hue*(.45f*bell(core*.31f)+.29f*bell(core*.127f));
    light+=pearl()*(.932f+ignition)*bell(core*.76f);
    light+=mix(hue,pearl(),.52f)*(.35f*bell(p.y*2.0f)*bell(core*.094f));
    // Fixed sub-LSB dither breaks up contour bands without temporal noise.
    float2 pixel=float2(floor(p.x*u[1].z),floor(p.y*u[1].z));
    float grain=fract(52.982f*fract(dot(pixel,float2(.06711f,.00584f))))-.5f;
    c.xyz+=grain*(c.w/255.0f);
    float a=saturate(max(light.x,max(light.y,light.z)));
    float4 bodyLight=over(float4(saturate(light),a),c);
    return over(bodyLight,ink(deep(),ignition*.95f*bell(d*.135f)));
}

float random01(uint i) {
    i ^= i>>16; i *= 0x7feb352du; i ^= i>>15; i *= 0x846ca68bu; i ^= i>>16;
    return float(i & 0xffffffu)/16777216.0f;
}

struct Sample { float2 xy; float radius; float4 rgba; };
float2 project(float3 p) { return p.xy*(300.0f/(300.0f-p.z)); }

// A divergence-free sum of transverse waves, evaluated in object space.
float3 curlField(float3 p, float t) {
    return float3(sin(p.y*4.3f+p.z*2.1f+t),sin(p.z*3.7f-p.x*2.9f-t*.7f),
                  cos(p.x*3.9f+p.y*2.7f+t*.86f));
}

Sample shell(uint id, constant float4 *u) {
    float t=u[0].z, think=u[2].x, voice=u[2].y, amp=u[2].z, phase=u[1].w;
    float seed=random01(id+197u), h=random01(id+37867u);
    bool wire=id>=5600u;
    uint threadID=wire ? (id-5600u)/960u : id%18u;
    float strand=float(threadID);
    float f=wire ? float((id-5600u)%960u)/960.0f : random01(id+72243u);
    float v=wire ? random01(threadID+78u) : random01(id+11499u);
    float lat=wire ? (strand-8.5f)*.107f : asin(v*1.98f-.99f);
    float a=tau*f+t*.17f;
    lat+=.16f*sin(a*2.0f+t*.42f+lat*3.0f);
    float3 n=float3(cos(lat)*cos(a),sin(lat),cos(lat)*sin(a));
    float3 curl=curlField(n,t*.41f);
    n=normalize(n+.16f*curl+.033f*curlField(n*2.15f,t*.53f));
    n.xy=turn(n.xy,-.39f+.18f*sin(.27f*t));
    n.yz=turn(n.yz,.38f+.21f*cos(.37f*t));
    float depth=wire ? .97f : (.52f+.48f*pow(h,.38f));
    float wave=sin(11.0f*n.y-2.4f*t+2.0f*n.x);
    float crest=.5f+.5f*sin(12.0f*n.x+8.0f*n.z-3.1f*t+1.55f*wave);
    float spikes=crest*crest*crest*crest*(.6f+.4f*sin(17.0f*n.y+t*3.0f));
    float ripple=(1.3f+amp*3.7f)*wave;
    float displacement=mix(ripple,amp*(12.5f*spikes+3.6f*wave-1.7f),voice);
    float3 p=n*((47.4f+displacement+1.35f*curl.z)*depth);
    // Inward paths share a phase within each arm. Visibility dies at both ends.
    float orbit=fract(f-t*.19f+v*.04f);
    float theta=orbit*6.7f+strand*2.39996f+t*1.47f;
    float spread=wire ? 0.0f : (h-.5f)*.37f;
    float3 spiral=float3(cos(theta+spread),sin(theta+spread),.6f*sin(2.0f*theta+strand)+spread);
    spiral.xy=turn(spiral.xy,.2f*sin(t+strand));
    spiral.yz=turn(spiral.yz,.62f);
    spiral.xy=turn(spiral.xy,-.52f);
    float birth=smoothstep(0.0f,.05f,min(orbit,1.0f-orbit));
    p=mix(p,spiral*orbit*48.0f,think);
    float gather=smoothstep(.08f,.96f,phase);
    float scatter=(1.0f-gather)*(wire ? .68f : seed);
    p*=gather+scatter*.58f;
    p.xy=turn(p.xy,scatter*2.4f);
    p+=n*scatter*72.0f;
    float front=saturate(.5f+p.z*.0105f);
    float strength=(.045f+.955f*front*front)*(.48f+.52f*depth);
    strength*=mix(1.0f,birth,smoothstep(.01f,.14f,think));
    float size=wire ? .177f : (.145f+.144f*seed*seed+.094f*front);
    float spark=wire ? .0f : smoothstep(.955f,1.0f,seed);
    float flicker=.54f+.46f*sin(4.0f*a+t+strand);
    float luminous=wire ? (.30f+.62f*flicker) : (.43f+.57f*seed);
    float3 col=mix(u[3].xyz,pearl(),.76f*spark+.09f*front);
    return {project(p),size,ink(col,saturate(strength*luminous*gather*(1.0f+voice*amp*.19f+.13f*think)))};
}

// Three precessing reference planes and a speech trace. Ticks lie in the same planes.
Sample gyro(uint id, constant float4 *u) {
    uint plane=id/3072u, index=id%3072u;
    bool trace=plane==3u, tick=index>=2304u;
    float k=float(plane), t=u[0].z, think=u[2].x, voice=u[2].y, amp=u[2].z;
    float phase=smoothstep(.02f,.88f,u[1].w);
    float f=tick ? float((index-2304u)/8u)/96.0f : float(index)/2304.0f;
    float spin=(plane==1u ? -.29f : .17f+.13f*k);
    float a=tau*f+spin*(t+u[2].w)+k*1.6f;
    float tilt=plane==0u ? 1.2f : (plane==1u ? .98f : .49f);
    float lean=plane==0u ? -.49f : (plane==1u ? 1.03f : -.21f);
    tilt=mix(tilt+.16f*sin(t*.43f+k),.78f+.064f*k,think);
    lean=mix(lean+.23f*cos(.29f*t+k),-.56f+.045f*k,think);
    float r=54.5f+5.2f*k;
    float tickSize=index%32u<8u ? 2.65f : 1.2f;
    if (tick) r+=.8f+tickSize*float(index%8u)/7.0f;
    float3 p=float3(cos(a)*r,sin(a)*r,0);
    if (trace) {
        lean=-.22f; tilt=1.25f;
        float y=sin(8.0f*a-t*4.0f)+.61f*sin(17.0f*a+t*5.0f)+.44f*sin(31.0f*a-2.0f*t);
        p=float3(cos(a)*51.0f,sin(a)*51.0f,(.42f+amp*4.8f)*y);
    }
    p.yz=turn(p.yz,tilt);
    p.xy=turn(p.xy,lean);
    p*=smoothstep(0.0f,.54f,phase);
    float front=smoothstep(-42.0f,37.0f,p.z);
    float arc=fract(f*2.0f);
    float dash=plane==2u ? (arc<.31f ? 1.0f : .0f) : (arc<.76f ? 1.0f : .36f);
    float strength=mix(.105f,.69f,front)*dash;
    if (tick) strength*=plane==2u ? 1.25f : .58f;
    if (trace) strength=tick ? 0.0f : voice*(.14f+.74f*front);
    strength*=smoothstep(-.025f,0.0f,phase-f);
    strength*=1.43f;
    float flare=bell((arc-.23f)*37.0f)*front;
    float3 col=mix(u[3].xyz,pearl(),.09f+.73f*flare);
    // A darker teal beyond the body keeps the etched scale legible on white.
    float outside=smoothstep(44.0f,51.0f,length(project(p)));
    col*=1.0f+.15f*front-outside*(.46f+.095f*front);
    strength*=1.0f+outside*.18f;
    return {project(p),trace ? .255f : (.202f+.069f*flare),ink(saturate(col),saturate(strength))};
}

Sample particle(uint id, constant float4 *u) {
    Sample s=id<22880u ? shell(id,u) : gyro(id-22880u,u);
    // Widen the Gaussian by the pixel footprint, conserving emitted energy.
    float scale=u[1].z;
    float width=s.radius*scale;
    // Extra reconstruction width for isolated seeds keeps energy steady in motion.
    float variance=id<5600u ? .255f : .162f;
    float filtered=sqrt(width*width+variance);
    s.rgba*=smoothstep(.0f,.59f,u[1].w)*width*width/(filtered*filtered);
    s.xy=(s.xy+u[1].xy)*scale;
    s.radius=filtered;
    return s;
}

float4 spot(float2 delta, float radius, float4 rgba) {
    // The Gaussian is separable, so four subpixel samples need just two sums.
    float inv=1.0f/radius;
    float x=bell((delta.x-.25f)*inv)+bell((delta.x+.25f)*inv);
    float y=bell((delta.y-.25f)*inv)+bell((delta.y+.25f)*inv);
    return rgba*(.25f*x*y);
}

struct PointOut {
    float4 pos [[position]];
    float size [[point_size]];
    float4 rgba;
    float radius;
    float2 center;
};
vertex PointOut points(uint id [[vertex_id]], constant float4 *u [[buffer(0)]]) {
    Sample s=particle(id,u);
    float2 xy=s.xy/(u[0].xy*u[1].z);
    if (s.rgba.w<.001f) xy=float2(-1.0f);
    return {float4(xy*float2(2,-2)+float2(-1,1),0,1),ceil(6.0f*s.radius),s.rgba,s.radius,s.xy};
}
fragment float4 dust(PointOut in [[stage_in]]) {
    return spot(in.pos.xy-in.center,in.radius,in.rgba);
}

float segment(float2 p, float2 a, float2 b) {
    float2 v=b-a;
    return length(p-a-v*saturate(dot(p-a,v)/max(.001f,dot(v,v))));
}

float4 beam(float3 hue,float d,float strength) {
    return over(ink(hue,strength*bell(d*2.45f)),ink(deep(),.53f*strength*bell(d*1.18f)));
}

float4 pointer(float2 p, constant float4 *u) {
    float t=u[0].z;
    float3 hue=u[3].xyz;
    float4 bg=float4(0);
    if (p.x<u[5].x || p.y<u[5].y || p.x>u[5].z || p.y>u[5].w) return bg;
    float tail=0, mist=0, motes=0;
    for (int i=0;i<int(u[3].w);++i) {
        float3 a=u[6+i].xyz,b=u[7+i].xyz;
        float2 v=b.xy-a.xy;
        float k=saturate(dot(p-a.xy,v)/max(.001f,dot(v,v)));
        float w=mix(a.z,b.z,k);
        float2 delta=p-a.xy-v*k;
        if (dot(delta,delta)>100.0f) continue;
        float d=length(delta);
        tail=max(tail,w*bell(d/(.19f+.32f*w)));
        mist=max(mist,w*bell(d*.72f));
        float2 offset=float2(sin(a.z*42.0f),cos(a.z*24.0f));
        motes=max(motes,a.z*bell(length(p-a.xy-offset*(1.0f-a.z)*5.4f)*2.1f));
    }
    bg=over(ink(hue,max(tail,motes)),ink(deep(),mist*.47f));
    float age=u[4].z;
    if (age>=0 && age<1) {
        float2 v=p-u[4].xy;
        float rad=length(v);
        float d=rad-36.0f*age*(2.0f-age);
        float fade=(1.0f-age*age)*(1.0f-smoothstep(70.0f,94.0f,length(u[4].xy)));
        bg=over(beam(mix(hue,pearl(),.24f),d*1.2f,fade),bg);
    }
    // Fade the trail and wave while the replacement cursor stays opaque.
    bg*=u[1].w;
    if (p.x<-.5f || p.x>20 || p.y<-.5f || p.y>28) return bg;

    // Scale about the hot spot. The seven edges stay fixed under motion.
    float press=smoothstep(0.0f,.14f,age)*(1.0f-smoothstep(.14f,.55f,age));
    float2 q=p/(1.0f-.068f*press);
    float diagonal=.707107f*(q.x-q.y);
    float notch=.707107f*(q.y+q.x-22.0f);
    float shaft=.92388f*q.x-.382683f*q.y;
    float end=.382683f*q.x+.92388f*q.y-28.25f;
    float d=max(-q.x,diagonal);
    d=max(d,min(notch,-shaft-1.73f));
    d=max(d,min(q.y-16.65f,shaft-3.82f));
    d=max(d,end);

    float3 smoke=deep()+float3(.078f,.121f,.145f)*bell((q.y-1.8f*q.x)*.23f);
    smoke+=hue*(.13f*bell((d+1.0f)*.68f)+.06f*bell(q.x*.27f));
    float state=u[2].x;
    if (state>0) {
        float y=state==1 ? 10.5f+2.6f*sin(t*5.0f) : 11.0f;
        float mark=segment(q,float2(3.0f,y),float2(state==2 ? 3.0f : 5.5f,y));
        smoke+=hue*.7f*bell(mark*2.2f);
    }
    float3 rim=mix(hue,pearl(),.16f*bell(q.y*.19f)+.12f*press+.21f*bell((q.y-24.0f)*.95f));
    float3 col=mix(smoke,rim,smoothstep(-1.18f,-.78f,d));
    return over(ink(col,1.0f-smoothstep(-.2f,.2f,d)),bg);
}

float4 target(float2 p, constant float4 *u) {
    float3 hue=u[3].xyz;
    float2 extent=u[2].xy;
    float2 q=abs(p)-extent;
    float w=min(13.0f,extent.x*.55f), h=min(10.0f,extent.y*.61f);
    float d=min(segment(q,float2(-w,0),float2(0)),segment(q,float2(0,-h),float2(0)));
    float4 brackets=beam(mix(hue,pearl(),.14f),d*.8f,1.0f);
    float scan=u[2].w;
    float x=extent.x*(2.0f*scan-1.0f);
    float span=min(18.0f,extent.x*.45f);
    float y=-extent.y+min(11.0f,extent.y*.65f);
    float b=segment(p,float2(max(-extent.x,x-span),y),float2(min(extent.x,x+span),y));
    float flash=bell((p.x-x)*.14f);
    return over(brackets,beam(mix(hue,pearl(),flash*.68f),b,saturate(sin(scan*3.1415926f))*(.32f+.68f*flash)));
}

float4 paint(float2 pixel, constant float4 *u) {
    float2 p = pixel/u[1].z-u[1].xy;
    if (u[0].w == 0) return orb(p,u);
    if (u[0].w == 1) return pointer(p,u);
    return target(p,u);
}

fragment float4 drawGlass(float4 at [[position]], constant float4 *u [[buffer(0)]]) {
    float4 c = paint(at.xy+float2(-.25f,-.25f),u)+paint(at.xy+float2(.25f,-.25f),u)
             + paint(at.xy+float2(-.25f,.25f),u)+paint(at.xy+float2(.25f,.25f),u);
    float opacity=u[0].w==0 ? smoothstep(0.0f,.12f,u[1].w) : u[1].w;
    if (u[0].w==1) opacity=1.0f;
    return c*(.25f*opacity);
}
"""
