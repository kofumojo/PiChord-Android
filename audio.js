
class PiAudio extends AudioWorkletProcessor {
 constructor(options){super();this.voices=new Map();this.p=options.processorOptions.p;this.vol=.7;this.t=0;this.last=0;this.gen=0;this.lp=0;this.lp2=0;this.hp=0;this.hpx=0;this.pos=0;this.buf=new Float32Array(131072);this.echo=[new Float32Array(131072),new Float32Array(131072)];this.rev=[0,23].map(sp=>({
 comb:[1116,1188,1277,1356,1422,1491,1557,1617].map(d=>({buf:new Float32Array(Math.max(1,Math.floor((d+sp)*sampleRate/44100))),i:0,z:0})),
 ap:[556,441,341,225].map(d=>({buf:new Float32Array(Math.max(1,Math.floor((d+sp)*sampleRate/44100))),i:0}))
 }));this.port.onmessage=e=>{let m=e.data;if(m.type==='preset'){this.p=m.p;this.voices.clear();this.lp=this.lp2=0;}else if(m.type==='volume')this.vol=m.v;else if(m.type==='off'){let v=this.voices.get(m.n);if(v){v.stage=3;v.rel=Math.max(v.env,.001)/Math.max(1,(this.p.release||.4)*sampleRate);v.tau=this.p.drag?this.p.drag*sampleRate/Math.log(10):0;}}else if(m.type==='on')this.on(m.n);else if(m.type==='all'){this.voices.clear();}else if(m.type==='click')this.click=0;};}
 on(n){let p=this.p,accent=n>=2000,bass=n>=1000&&!accent,note=n-(accent?2000:bass?1000:0),f=440*Math.pow(2,(note-69)/12);
 if(this.t-this.last>sampleRate*.03)this.gen++;this.last=this.t;
 let v=this.voices.get(n);if(v){v.stage=0;v.gen=this.gen;return;}
 if(this.voices.size>=14)this.voices.delete(this.voices.keys().next().value);
 let layers=bass?p.bass_osc:p.osc;
 v={n,note,bass,accent,f,target:f,phase:layers.map(()=>Math.random()),env:0,stage:0,gen:this.gen};
 if(p.glide&&!accent){let best=null,dist=7.5;for(let u of this.voices.values())if(u.stage===3&&u.bass===bass&&u.env>.03){let d=Math.abs(12*Math.log2(u.f/f));if(d<dist){best=u;dist=d;}}if(best){v.f=best.f;v.phase=best.phase;this.voices.delete(best.n);}}
 if(accent&&this.voices.has(n-2000))v.phase=this.voices.get(n-2000).phase.slice();
 this.voices.set(n,v);
 }
 wave(k,x,dt,env,p){let blep=(a)=>a<dt?2*a/dt-(a/dt)**2-1:a>1-dt?((a-1)/dt)**2+2*(a-1)/dt+1:0;
 if(k==='sine')return Math.sin(2*Math.PI*x);
 if(k==='triangle')return 4*Math.abs(x-.5)-1;
 if(k==='square')return (x<.5?1:-1)+blep(x)-blep((x+.5)%1);
 if(k==='fm')return Math.sin(2*Math.PI*x+p.fm_index*(.25+.75*env)*Math.sin(2*Math.PI*p.fm_ratio*x));
 if(k==='tsaw'){let s=0,N=Math.min(48,Math.floor(.45/dt));for(let i=1;i<=N;i++)s+=Math.sin(2*Math.PI*x*i)/Math.pow(i,p.harm_p);return 2*s/Math.PI;}
 return 2*x-1-blep(x);
 }
 process(inputs,outputs){let out=outputs[0],p=this.p,sr=sampleRate,L=out[0],R=out[1]||L;
 for(let i=0;i<L.length;i++,this.t++){
 let mono=0,bass=0;
 for(let [n,v] of this.voices){
 if(p.drag&&v.stage===3&&v.gen<this.gen&&!v.choked){v.choked=true;v.tau=0;v.rel=Math.max(v.env,.001)/Math.max(1,p.choke*sr);}
 if(v.stage===0){v.env+=1/Math.max(1,p.attack*sr);if(v.env>=1){v.env=1;v.stage=1;}}
 else if(v.stage===1){v.env-=(1-p.sustain)/Math.max(1,p.decay*sr);if(v.env<=p.sustain){v.env=p.sustain;v.stage=2;}}
 else if(v.stage===3){v.env=v.tau?v.env*Math.exp(-1/v.tau):v.env-v.rel;if(v.env<.0005){this.voices.delete(n);continue;}}
 if(p.glide)v.f+=(v.target-v.f)*(1-Math.exp(-1/(p.glide*sr)));
 let layers=v.bass?p.bass_osc:p.osc,s=0;
 for(let j=0;j<layers.length;j++){let [kind,g,c]=layers[j],dt=v.f*Math.pow(2,c/1200)/sr;v.phase[j]=(v.phase[j]+dt)%1;s+=g*this.wave(kind,v.phase[j],dt,v.env,p);}
 s*=v.env;if(!v.bass)s*=Math.pow(10,-(v.note-60)/12*p.tilt_db_oct/20)*(v.accent?p.accent_gain:1);
 if(v.bass)bass+=s;else mono+=s;
 }
 let lfo=Math.sin(2*Math.PI*this.t*p.lfo_rate/sr);
 mono*=.30/Math.sqrt(p.osc.reduce((a,b)=>a+b[1],0))*(1-p.trem_depth*(.5+.5*lfo));
 bass*=.30/Math.sqrt(p.osc.reduce((a,b)=>a+b[1],0));
 let fc=Math.min(sr*.45,p.cutoff*Math.pow(2,p.filt_lfo*lfo)),a=1-Math.exp(-2*Math.PI*fc/sr);
 this.lp+=a*(mono-this.lp);this.lp2+=a*(this.lp-this.lp2);mono=this.lp2;
 let l=mono+bass,r=l;
 if(p.stereo){let gain=db=>{let x=Math.pow(10,-db/20);return [1/Math.sqrt(1+x*x),x/Math.sqrt(1+x*x)];};let [bl,br]=gain(p.bass_pan_db),[ml,mr]=gain(vf(p.pan_lo_db,p.pan_hi_db));l=mono*ml+bass*bl;r=mono*mr+bass*br;}
 let pos=this.pos&131071;this.buf[pos]=mono;
 if(p.chorus){let d1=Math.floor((.016+.004*Math.sin(2*Math.PI*.27*this.t/sr))*sr),d2=Math.floor((.016-.004*Math.sin(2*Math.PI*.27*this.t/sr))*sr);l+=this.buf[(pos-d1)&131071]*.65*p.chorus;r+=this.buf[(pos-d2)&131071]*.65*p.chorus;}
 if(p.delay_mix){let d=Math.floor(p.delay_time*sr),q=(pos-d)&131071,dl=this.echo[0][q],dr=this.echo[1][q];this.echo[0][pos]=(l+r)*.5+p.delay_fb*dr;this.echo[1][pos]=p.delay_fb*dl;l+=dl*p.delay_mix;r+=dr*p.delay_mix;}
 if(p.reverb_mix){let input=(l+r)*.5*.015,fb=.70+.28*p.reverb_size;
 let wet=this.rev.map(ch=>{let x=0;for(let c of ch.comb){let d=c.buf[c.i];c.z=.7*d+.3*c.z;c.buf[c.i]=input+fb*c.z;c.i=(c.i+1)%c.buf.length;x+=d;}
 for(let c of ch.ap){let d=c.buf[c.i];c.buf[c.i]=x+.5*d;c.i=(c.i+1)%c.buf.length;x=-x+d;}return x*4;});
 l+=wet[0]*p.reverb_mix;r+=wet[1]*p.reverb_mix;}
 if(this.click!==undefined&&this.click<sr*.025){let c=Math.sin(2*Math.PI*1400*this.click/sr)*Math.exp(-this.click/sr*180)*.5;l+=c;r+=c;this.click++;}
 L[i]=Math.tanh(l*this.vol*1.5*p.trim);R[i]=Math.tanh(r*this.vol*1.5*p.trim);this.pos++;
 }return true;
 }
}
function vf(a,b){return (a+b)/2;}
registerProcessor('pichord',PiAudio);
