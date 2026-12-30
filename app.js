
const names=['C','C#','D','D#','E','F','F#','G','G#','A','A#','B'];
const scales={Major:[0,2,4,5,7,9,11],Minor:[0,2,3,5,7,8,10],Dorian:[0,2,3,5,7,9,10],Mixolydian:[0,2,4,5,7,9,10],Lydian:[0,2,4,6,7,9,11],Phrygian:[0,1,3,5,7,8,10]};
const suffix={'0,4,7':'','0,3,7':'m','0,3,6':'dim','0,4,8':'aug','0,5,7':'sus4','0,2,7':'sus2','0,4,7,11':'maj7','0,4,7,10':'7','0,3,7,10':'m7','0,3,7,11':'mMaj7','0,3,6,10':'m7b5','0,3,6,9':'dim7','0,5,7,10':'7sus4','0,2,7,10':'7sus2','0,5,7,11':'maj7sus4','0,2,7,11':'maj7sus2'};
const modes=['Chord Play','Chord Sustain','Chord Repeat','Arpeggio','Waterfall'];
let key=0,si=0,pi=0,mi=0,vol=.7,bpm=100,mods=new Set(),ctx,node,started=false,last=null;
let held=new Map(), sources=new Map(), scheduled=[], sustain=[], loopState='idle',bars=2,layers=[],record=[],open=new Set(),anchor=0,pass=0;
let origin=0,offset=0,seq=0;
const $=id=>document.getElementById(id), scaleNames=Object.keys(scales);
const beat=()=>offset+(ctx?ctx.currentTime-origin:0)*bpm/60;
function send(type,extra={}){if(node)node.port.postMessage({type,...extra});}
function noteAt(i){let a=scales[scaleNames[si]];return 48+key+a[((i%7)+7)%7]+12*Math.floor(i/7);}
function chord(d){
 let p=PRESETS[pi], sus=mods.has('sus2')?1:mods.has('sus4')?3:2;
 let ns, label;
 if(p.lush){
  let root=noteAt(d),shift=0;while(root+shift>49)shift-=12;while(root+shift<38)shift+=12;
  ns=[0,4,7,9,13,15].map((v,i)=>noteAt(d+(i===3?sus+7:v))+shift).sort((a,b)=>a-b);
  let tri=[0,2,4].map(i=>noteAt(d+i)-root).join(','), sev=noteAt(d+6)-root;
  let s=mods.has('sus2')?'sus2':mods.has('sus4')?'sus4':suffix[tri]||'';
  label=names[ns[0]%12]+(s===''?(sev===11?'maj9':'9'):s==='m'?(sev===10?'m9':'m(maj9)'):s+'9');
 }else{
  let root=noteAt(d);ns=[d,d+sus,d+4,...(mods.has('7')?[d+6]:[])].map(noteAt);
  let rel=ns.map(n=>n-root).join(',');
  label=names[root%12]+(suffix[rel]??((sus===1?'sus2':sus===3?'sus4':'')+(mods.has('7')?'7':'')));
  if(mods.has('9')){ns.push(noteAt(d+8));label+='add9';}
 }
 last={label,ns};let out=ns.slice();if(p.bass_osc.length)out.push(1000+Math.min(...ns)-12);return out;
}
function bus(src,n,on,recordable=true){
 let set=sources.get(n);if(on){if(!set){set=new Set();sources.set(n,set);}let fresh=set.size===0||set.has(src);set.add(src);if(fresh)send('on',{n});}
 else {if(!set||!set.has(src))return;set.delete(src);if(!set.size){sources.delete(n);send('off',{n});}}
 if(src==='live'&&recordable){
  let b=beat();if(loopState==='armed'&&on){anchor=pass=b;loopState='rec';}
  if(loopState==='rec'||loopState==='overdub'){
   let t=b-pass;if(t>=0&&t<bars*4){if(on){open.add(n);record.push([t,n,true]);}else if(open.delete(n))record.push([t,n,false]);}
  }
 }
}
function releaseSrc(src){for(let [n,s] of [...sources])if(s.has(src))bus(src,n,false);}
function schedule(t,fn){scheduled.push({t,fn,id:seq++});}
function stopLive(){held.clear();scheduled=scheduled.filter(x=>x.loop);releaseSrc('live');sustain=[];}
function press(d,id){
 if(held.has(id))return;
 let ns=chord(d),h={d,ns,alive:true,step:0,cycle:0};held.set(id,h);
 let m=modes[mi],b=beat(),p=PRESETS[pi];
 if(m==='Chord Sustain'){releaseSrc('live');sustain=ns;ns.forEach(n=>bus('live',n,true));}
 else if(m==='Chord Play')ns.forEach(n=>bus('live',n,true));
 else if(m==='Waterfall'){ns.slice().sort((a,b)=>(b>=1000)-(a>=1000)||a-b).forEach((n,i)=>{if(!i)bus('live',n,true);else schedule(b+i*.125,()=>{if(h.alive)bus('live',n,true);});});}
 else {
  if(m==='Arpeggio')ns.filter(n=>n>=1000).forEach(n=>bus('live',n,true));
  const step=(t)=>{
   if(!h.alive)return;let rate=m==='Arpeggio'?.25:.5, notes;
   if(m==='Arpeggio'){let a=h.ns.filter(n=>n<1000).sort((a,b)=>a-b);a=a.concat(a.map(n=>n+12));a=a.concat(a.slice(1,-1).reverse());notes=[a[h.step++%a.length]];}
   else {notes=h.ns.slice();if(p.pattern){let a=notes.filter(n=>n<1000).sort((a,b)=>a-b);a=a.length>3?a.slice(2):a;notes.push(2000+a[h.step++%a.length]);}}
   notes.forEach(n=>bus('live',n,true));
   schedule(t+(p.gate||.6)*rate,()=>notes.forEach(n=>bus('live',n,false)));
   schedule(t+rate,()=>step(t+rate));
  };step(b);
 }
 if(p.cycle){const offsets=[0,2,4,5,6],dur=[2,1,1,2,2];const cycle=(t)=>{if(!h.alive)return;h.cycle=(h.cycle+1)%5;h.ns=chord((d+offsets[h.cycle])%7);if(m==='Chord Play'){releaseSrc('live');h.ns.forEach(n=>bus('live',n,true));}schedule(t+dur[h.cycle]*4,()=>cycle(t+dur[h.cycle]*4));};schedule(b+8,()=>cycle(b+8));}
 update();
}
function release(id){let h=held.get(id);if(!h)return;h.alive=false;held.delete(id);
 if(modes[mi]!=='Chord Sustain'){
  for(let n of h.ns){if(![...held.values()].some(v=>v.ns.includes(n)))bus('live',n,false);}
 }update();
}
function commit(){for(let n of open)record.push([bars*4-.001,n,false]);if(record.length)layers.push(record.sort((a,b)=>a[0]-b[0]));record=[];open.clear();loopState=layers.length?'play':'idle';}
let prev=0;
function tick(){
 if(!started)return;let b=beat();
 while(true){scheduled.sort((a,b)=>a.t-b.t||a.id-b.id);if(!scheduled.length||scheduled[0].t>b)break;scheduled.shift().fn();}
 let len=bars*4;
 if(loopState==='rec'&&b>=pass+len)commit();
 if(loopState==='armed_od'&&b>=pass){loopState='overdub';record=[];open.clear();}
 if(loopState==='overdub'&&b>=pass+len)commit();
 if(layers.length){
  let start=Math.max(prev,anchor),end=b;
  if(end>=start&&end-start<16){
   for(let i=0;i<layers.length;i++)for(let [t,n,on] of layers[i]){
    let k=Math.floor((start-anchor-t)/len)+1;
    let at=anchor+t+k*len;if(at<=end)bus('loop'+i,n,on,false);
   }
  }
 }
 prev=b;update();requestAnimationFrame(tick);
}
function action(a){
 if(a==='key-'||a==='key+'||a==='scale'||a==='sound'||a==='mode'){stopLive();}
 if(a==='key-')key=(key+11)%12;if(a==='key+')key=(key+1)%12;
 if(a==='scale')si=(si+1)%scaleNames.length;
 if(a==='sound'){pi=(pi+1)%PRESETS.length;send('preset',{p:PRESETS[pi]});}
 if(a==='mode')mi=(mi+1)%modes.length;
 if(a==='vol-'||a==='vol+'){vol=Math.max(0,Math.min(1,Math.round((vol+(a==='vol+'?.1:-.1))*10)/10));send('volume',{v:vol});}
 if(a==='bpm-'||a==='bpm+'){let b=beat();bpm=Math.max(50,Math.min(200,bpm+(a==='bpm+'?5:-5)));offset=b;origin=ctx.currentTime;}
 if(a==='loop'){
  if(loopState==='idle'){loopState='armed';record=[];open.clear();}
  else if(loopState==='play'){loopState='armed_od';pass=anchor+(Math.floor((beat()-anchor)/(bars*4))+1)*bars*4;}
  else {loopState=layers.length?'play':'idle';record=[];open.clear();}
 }
 if(a==='undo'){if(['armed','rec','armed_od','overdub'].includes(loopState))action('loop');else if(layers.length){releaseSrc('loop'+(layers.length-1));layers.pop();if(!layers.length)loopState='idle';}}
 if(a==='clear'){layers.forEach((_,i)=>releaseSrc('loop'+i));layers=[];record=[];open.clear();loopState='idle';}
 if(a==='bars'&&loopState==='idle'&&!layers.length)bars=([1,2,4][([1,2,4].indexOf(bars)+1)%3]);
 update();
}
function update(){
 $('key').textContent=names[key]+' '+scaleNames[si];$('chord').textContent=last?last.label:'Press a chord';
 $('notes').textContent=last?last.ns.map(n=>names[n%12]).join(' '):'';
 $('info').textContent=PRESETS[pi].name+' · '+Math.round(vol*100)+'% · '+modes[mi]+' · '+bpm+' BPM';
 $('status').textContent=loopState.toUpperCase()+' · '+bars+' bars · '+layers.length+' layers';
 $('fill').style.width=(loopState==='idle'?0:((beat()-anchor)%(bars*4)+(bars*4))%(bars*4)/(bars*4)*100)+'%';
 document.querySelectorAll('[data-mod]').forEach(b=>b.classList.toggle('on',mods.has(b.dataset.mod)));
 document.querySelectorAll('[data-pad]').forEach(b=>b.classList.toggle('on',[...held.values()].some(h=>h.d===+b.dataset.pad)));
}
for(let i=0;i<7;i++){let b=document.createElement('button');b.textContent=i+1;b.dataset.pad=i;$('pads').appendChild(b);
 b.addEventListener('pointerdown',e=>{e.preventDefault();b.setPointerCapture(e.pointerId);press(i,e.pointerId);});
 for(let ev of ['pointerup','pointercancel','lostpointercapture'])b.addEventListener(ev,e=>release(e.pointerId));
}
document.querySelectorAll('[data-act]').forEach(b=>b.addEventListener('click',()=>action(b.dataset.act)));
document.querySelectorAll('[data-mod]').forEach(b=>b.addEventListener('click',()=>{let m=b.dataset.mod;if(mods.has(m))mods.delete(m);else{if(m==='sus2')mods.delete('sus4');if(m==='sus4')mods.delete('sus2');mods.add(m);}update();}));
window.silence=()=>{stopLive();layers.forEach((_,i)=>releaseSrc('loop'+i));send('all');};
document.addEventListener('visibilitychange',()=>{if(document.hidden)window.silence();});
$('start').onclick=async()=>{try{
 ctx=new AudioContext({latencyHint:'interactive',sampleRate:48000});
 await ctx.audioWorklet.addModule('audio.js');
 node=new AudioWorkletNode(ctx,'pichord',{numberOfInputs:0,numberOfOutputs:1,outputChannelCount:[2],processorOptions:{p:PRESETS[pi]}});
 node.connect(ctx.destination);await ctx.resume();origin=ctx.currentTime;prev=0;started=true;$('enable').style.display='none';update();requestAnimationFrame(tick);
 }catch(e){$('start').textContent='Audio unavailable: '+e.message;}
};
update();
