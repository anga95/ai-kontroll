import assert from 'node:assert/strict';
import {readFileSync,existsSync} from 'node:fs';
const assets=new URL(existsSync(new URL('../dist/',import.meta.url))?'../dist/':'../',import.meta.url);
const {qualityComparison}=await import(new URL('history.mjs',assets));

const run=(id,key,date,reasoning,status='complete')=>({id,key,date,result:{
  task:'quality',suite:{hash:'same-suite'},temperature:0,maxTokens:4096,seed:42,reasoning,
  protocol:`quality-v1-schema-${reasoning}-reasoning`,status,results:[],
  quality:{comparable:status==='complete',score:100,criticalFailures:0,elapsed:2}
}});
const previous=run('old','qwen','2026-10-10','default');
const other=run('other','gemma','2026-10-11T10:00:00','default');
const off=run('off','qwen','2026-10-11T11:00:00','off');
assert.deepEqual(qualityComparison([previous,other,off]).rows.map(r=>r.id),['off']);
assert.deepEqual(qualityComparison([previous,other]).rows.map(r=>r.id),['other','old']);
const failed=run('failed','qwen','2026-10-11T12:00:00','off','error');
const group=qualityComparison([previous,other,off,failed]);
assert.equal(group.rows.length,0);
assert.equal(group.excluded,1);
assert.equal(group.reference.reasoning,'off');
console.log('History: reasoning protocols remain separate; latest failed off run excludes older off success.');

// Exercise the panel's actual request-building function with an idle fake agent.
const source=readFileSync(new URL('app.mjs',assets),'utf8');
const start=source.indexOf('async function windowsOptimize(');
const end=source.indexOf("$('auto-start').addEventListener",start);
const elements=new Map();
const $=id=>{if(!elements.has(id))elements.set(id,{});return elements.get(id);};
const invoke=new Function('$','renderQueue','showModelIdentity','normalizeWindowsJob','normalizeWindowsRow','renderQuality','renderAuto',
  source.slice(start,end)+'; return windowsOptimize;')($,()=>{},()=>{},v=>v,v=>v,()=>{},()=>{});
for(const queue of [null,['qwen']]){
  const calls=[];
  let accepted=false;
  const api=async(path,body)=>{
    if(body){calls.push(body);accepted=true;return {id:'accepted'};}
    return accepted?{id:'accepted',status:'complete',finished:true,results:[]}:{status:'idle'};
  };
  await invoke(api,'qwen',8192,'schema',queue,{id:'suite'},'off');
  assert.equal(calls[0].reasoning,'off');
  assert.equal(calls[0].task,'quality');
  assert.deepEqual(calls[0].suite,{id:'suite'});
  assert.deepEqual(queue?calls[0].models:calls[0].model,queue || 'qwen');
}
console.log('Panel: reasoning off reaches both single-model and queue API requests.');
