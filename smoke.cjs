
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const dir='app/src/main/assets/';
let Processor;
const work={sampleRate:48000,AudioWorkletProcessor:class{constructor(){this.port={};}},registerProcessor:(name,c)=>Processor=c};
vm.createContext(work);vm.runInContext(fs.readFileSync(dir+'audio.js','utf8'),work);
const preset=vm.runInNewContext(fs.readFileSync(dir+'presets.js','utf8')+';PRESETS');
assert.equal(preset.length,8);
let a=new Processor({processorOptions:{p:preset[0]}});
a.port.onmessage({data:{type:'on',n:60}});
let out=[[new Float32Array(128),new Float32Array(128)]];
for(let i=0;i<12;i++)a.process([],out);
assert(out[0][0].every(Number.isFinite));assert(out[0][0].some(x=>x!==0));
a.port.onmessage({data:{type:'off',n:60}});
for(let i=0;i<250;i++)a.process([],out);
assert(out[0][0].every(Number.isFinite));
for(const p of preset){a.port.onmessage({data:{type:'preset',p}});a.port.onmessage({data:{type:'on',n:60}});a.process([],out);assert(out[0][0].every(Number.isFinite));}
const elements=new Map();
function el(id){if(!elements.has(id))elements.set(id,{dataset:{},style:{},classList:{toggle(){}},addEventListener(){},appendChild(){},setPointerCapture(){}});return elements.get(id);}
const ui={document:{getElementById:el,createElement:()=>({dataset:{},classList:{toggle(){}},addEventListener(){}}),querySelectorAll:()=>[],addEventListener(){}},window:{},requestAnimationFrame(){},console};
vm.createContext(ui);vm.runInContext(fs.readFileSync(dir+'presets.js','utf8'),ui);vm.runInContext(fs.readFileSync(dir+'app.js','utf8'),ui);
vm.runInContext("chord(0); action('scale'); action('mode'); action('loop'); action('clear');",ui);
console.log('PiChord smoke tests passed');
