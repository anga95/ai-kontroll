import test from 'node:test';import assert from 'node:assert/strict';import {readFileSync} from 'node:fs';
import {checks} from '../dist/optimizer.mjs';
// Exercise the actual panel module against a small DOM fixture and a simulated LM API.
// This checks event wiring/history; it is not a browser rendering or physical GPU test.
class Element{
 constructor(tag='div'){this.tag=tag;this.children=[];this.listeners={};this.value='';this.textContent='';this.hidden=false;this.classList={toggle(){}};}
 addEventListener(name,fn){this.listeners[name]=fn;}
 append(...children){this.children.push(...children);}
 replaceChildren(...children){this.children=children;if(this.tag==='select')this.value=children[0]?.value || '';}
 setAttribute(){}scrollIntoView(){}showModal(){this.open=true;}close(){this.open=false;}
}
function fixture(){
 const html=readFileSync(new URL('../dist/index.html',import.meta.url),'utf8'),elements=new Map();
 for(const match of html.matchAll(/<([a-z][a-z0-9]*)\b[^>]*\bid="([^"]+)"[^>]*>/g)){
  const e=new Element(match[1]);e.hidden=/\bhidden\b/.test(match[0]);e.value=match[0].match(/\bvalue="([^"]*)"/)?.[1] || '';elements.set(match[2],e);
 }
 for(const match of html.matchAll(/<select\b[^>]*id="([^"]+)"[^>]*>([\s\S]*?)<\/select>/g)){
  const options=[...match[2].matchAll(/<option\b([^>]*)>/g)];elements.get(match[1]).value=(options.find(o=>/\bselected\b/.test(o[1])) || options[0])?.[1].match(/value="([^"]*)"/)?.[1] || '';
 }
 for(const match of html.matchAll(/<textarea\b[^>]*id="([^"]+)"[^>]*>([\s\S]*?)<\/textarea>/g))elements.get(match[1]).value=match[2];
 globalThis.document={getElementById:id=>{assert.ok(elements.has(id),'Missing HTML ID '+id);return elements.get(id);},createElement:tag=>new Element(tag),querySelector:()=>new Element(),addEventListener(){}};
 globalThis.Option=class extends Element{constructor(text,value){super('option');this.textContent=text;this.value=value;}};
 globalThis.window={addEventListener(){}};globalThis.addEventListener=()=>{};globalThis.matchMedia=()=>({matches:true});globalThis.location={origin:'http://10.0.0.12:8765'};
 return id=>elements.get(id);
}
test('V2 shows separate scores and pending manual meaning, and refuses an older grader',async()=>{
 const categories={format:{score:100,manualPending:0},facts:{score:null,manualPending:1},timeAndRules:{score:100,manualPending:1}};
 const suite={format:'ai-kontroll-quality-v1',id:'synthetic-v2',name:'Synthetic v2',gradingVersion:2,repeats:1,maxTokens:4096,cases:[{id:'calendar',name:'Calendar'}]};
 const row={name:'Calendar',repeat:1,score:100,scoreKind:'automated_only',categoryScores:categories,semanticApproval:'pending_manual_review',manualReviewCount:2,criticalFailures:0,strictJson:true,elapsed:1,text:'{"months":6}',checks:[{label:'Meaning',passed:null,manual:true,points:0}]};
 const result={id:'v2',model:'qwen',task:'quality',status:'complete',finished:true,gradingVersion:2,suite:{...suite,hash:'new'},protocol:'quality-v2-schema-off-reasoning',temperature:0,maxTokens:4096,seed:42,reasoning:'off',results:[row],quality:{score:100,scoreKind:'automated_only',categoryScores:categories,manualReviewPending:true,manualReviewCount:2,semanticApproval:'pending_manual_review',criticalFailures:0,comparable:true,jsonPassed:1,completed:1,total:1,elapsed:1}};
 const record={id:'v2',key:'qwen',name:'Qwen',date:'2026-10-11T12:00Z',kind:'auto',result,prompt:'V2'};
 globalThis.localStorage={getItem:()=>JSON.stringify([record]),setItem(){},removeItem(){}};
 let supported=false;
 globalThis.fetch=async url=>{const path=new URL(url).pathname;assert.equal(path,'/api/v1/models','No generation, load or test request is allowed');return {ok:true,status:200,text:async()=>JSON.stringify({models:[{key:'qwen',display_name:'Qwen',type:'llm',format:'gguf',loaded_instances:[]}],windows_agent:{version:2.6,qualityBench:true,qualityReasoning:true,gpuTuning:true,qualityGradingVersions:supported?[1,2]:[1]}})};};
 const $=fixture();await import('../dist/app.mjs?panel-test=v2');
 $('runs-body').children[0].children[1].children[0].listeners.click();
 assert.match($('auto-outcome').textContent,/Automatiska kontroller/);
 assert.match($('auto-outcome').textContent,/2 manuella kontroller återstår/);
 assert.match($('auto-outcome').textContent,/Innebörden är inte godkänd/);
 assert.match($('auto-summary').textContent,/Faktastöd och kravtäckning: ingen automatisk poäng/);
 assert.match($('quality-results').children[0].children[2].textContent,/automatisk/);
 $('quality-results').children[0].children[0].children[0].listeners.click();
 const detail=JSON.parse($('quality-detail-values').textContent);
 assert.equal(detail.innebörd,'pending_manual_review');assert.equal(detail.kontroller[0].passed,null);
 await $('check').listeners.click();$('auto-task').value='quality';$('auto-task').listeners.change();
 $('quality-file').files=[{size:100,text:async()=>JSON.stringify(suite)}];await $('quality-file').listeners.change();
 assert.equal($('auto-start').disabled,true);
 assert.equal((await $('auto-start').listeners.click()).status,'not_ready');
 assert.match($('quality-file-info').textContent,/utan nyckelordspoäng/);
 supported=true;await $('check').listeners.click();assert.equal($('auto-start').disabled,false);
});
test('Quality reasoning off is wired to the request and displayed with the saved profile',async()=>{
 globalThis.localStorage={getItem:()=>null,setItem(){},removeItem(){}};
 const suite={format:'ai-kontroll-quality-v1',id:'pilot',name:'Synthetic pilot',repeats:1,maxTokens:4096,cases:[{id:'ready',name:'Ready'}]};
 const config={contextLength:8192,gpu:{ratio:.28},evalBatchSize:256,numExperts:8};
 const job={id:'off-pilot',model:'qwen',task:'quality',status:'complete',finished:true,suite:{...suite,hash:'same-suite'},
  protocol:'quality-v1-schema-off-reasoning',reasoning:'off',temperature:0,seed:42,maxTokens:4096,selectedConfig:config,
  generation:{endpoint:'/v1/chat/completions',temperature:0,seed:42,max_tokens:4096,reasoning_effort:'none'},
  quality:{score:100,criticalFailures:0,comparable:true,completed:1,total:1,jsonPassed:1,elapsed:1},results:[]};
 let submitted;
 globalThis.fetch=async(url,options)=>{const path=new URL(url).pathname;let data;
  if(path==='/api/v1/models')data={models:[{key:'qwen',display_name:'Qwen',type:'llm',format:'gguf',loaded_instances:[]}],windows_agent:{version:2.6,qualityBench:true,qualityReasoning:true,gpuTuning:true}};
  else if(path==='/agent/job')data=submitted?job:{status:'idle'};
  else if(path==='/agent/optimize'){submitted=JSON.parse(options.body);data={id:job.id,status:'running'};}
  else throw Error(path);
  return {ok:true,status:200,text:async()=>JSON.stringify(data)};
 };
 const $=fixture();await import('../dist/app.mjs?panel-test=quality-off');await $('check').listeners.click();
 assert.equal($('quality-reasoning').disabled,false);
 $('auto-task').value='quality';$('auto-task').listeners.change();
 $('quality-file').files=[{size:100,text:async()=>JSON.stringify(suite)}];await $('quality-file').listeners.change();
 $('quality-reasoning').value='off';await $('auto-start').listeners.click();
 assert.equal(submitted.reasoning,'off');assert.deepEqual(submitted.suite,suite);
 const settings=JSON.parse($('auto-settings-values').textContent);
 assert.deepEqual(settings.loadConfig,config);assert.equal(settings.generation.reasoning_effort,'none');
 assert.equal(settings.protocol,'quality-v1-schema-off-reasoning');
 assert.match($('auto-summary').textContent,/reasoning av/);
});

test('Connect agent preserves Wi-Fi address and custom agent ports',async()=>{
 globalThis.localStorage={getItem:()=>null,setItem(){},removeItem(){}};
 const $=fixture();await import('../dist/app.mjs?panel-test=wifi-address');
 for(const [input,expected] of [
  ['http://10.0.0.11:1234','http://10.0.0.11:8765'],
  ['http://10.0.0.11:8765','http://10.0.0.11:8765'],
  ['http://10.0.0.11:8888','http://10.0.0.11:8888'],
  ['http://10.0.0.12:1234','http://10.0.0.12:8765'],
 ]){
  $('base-url').value=input;$('agent-connect').listeners.click();
  assert.equal($('base-url').value,expected);assert.equal($('api-mode').value,'native');
  assert.equal($('help').open,true);
 }
});

test('Separate working profile selection reaches quality loading and survives model refresh',async()=>{
 globalThis.localStorage={getItem:()=>null,setItem(){},removeItem(){}};
 const suite={format:'ai-kontroll-quality-v1',id:'same-pilot',name:'Synthetic pilot',repeats:1,maxTokens:4096,cases:[{id:'ready',name:'Ready'}]};
 const config={contextLength:8192,gpu:{ratio:.25},evalBatchSize:256};
 const profile={id:'safe25',name:'Qwen GPU 25%',config,generation:{reasoning:'off',maxTokens:4096}};
 const job={id:'selected-profile',model:'qwen',task:'quality',status:'complete',finished:true,suite:{...suite,hash:'unchanged'},selectedConfig:config,
  workingProfile:{id:'safe25',name:profile.name},reasoning:'off',generation:{reasoning_effort:'none',max_tokens:4096},results:[],quality:{score:100,criticalFailures:0,comparable:true,total:1,completed:1,jsonPassed:1}};
 let submitted;
 globalThis.fetch=async(url,options)=>{const path=new URL(url).pathname;let data;
  if(path==='/api/v1/models')data={models:[{key:'qwen',display_name:'Qwen',type:'llm',format:'gguf',loaded_instances:[]},{key:'gemma',display_name:'Gemma',type:'llm',format:'gguf',loaded_instances:[]}],windows_agent:{version:2.6,gpuTuning:true,qualityBench:true,qualityReasoning:true,workingProfileSelection:true,workingProfiles:{qwen:[profile]}}};
  else if(path==='/agent/job')data=submitted?job:{status:'idle'};
  else if(path==='/agent/optimize'){submitted=JSON.parse(options.body);data={id:job.id};}
  else throw Error(path);
  return {ok:true,status:200,text:async()=>JSON.stringify(data)};
 };
 const $=fixture();await import('../dist/app.mjs?panel-test=working-profile');await $('check').listeners.click();
 $('auto-task').value='quality';$('auto-task').listeners.change();
 $('quality-file').files=[{size:100,text:async()=>JSON.stringify(suite)}];await $('quality-file').listeners.change();
 assert.equal($('quality-profile').value,'');
 $('quality-profile').value='safe25';$('quality-profile').listeners.change();
 assert.equal($('quality-reasoning').value,'off');assert.equal($('quality-budget').value,'4096');
 await $('auto-start').listeners.click();
 assert.equal(submitted.workingProfileId,'safe25');assert.equal(submitted.reasoning,'off');assert.deepEqual(submitted.suite,suite);
 const settings=JSON.parse($('auto-settings-values').textContent);
 assert.deepEqual(settings.loadConfig,config);assert.equal(settings.workingProfile.id,'safe25');
 assert.equal($('quality-profile').value,'safe25');
 $('model').value='gemma';$('model').listeners.change();assert.equal($('quality-profile').value,'');
 $('model').value='qwen';$('model').listeners.change();assert.equal($('quality-profile').value,'safe25');
 $('quality-profile').value='missing';$('quality-profile').listeners.change();assert.equal($('auto-start').disabled,true);
});
test('Duplicate model names show unique keys in selection, queue, old history and raw results',async()=>{
 const store=new Map();globalThis.localStorage={getItem:k=>store.get(k)||null,setItem:(k,v)=>store.set(k,v),removeItem:k=>store.delete(k)};
 const keys=['publisher/Qwen-UD-Q4_K_M.gguf','publisher/Qwen-UD-Q5_K_M.gguf'];
 const models=keys.map(key=>({key,display_name:'Qwen3.6 35B A3B UD',type:'llm',format:'gguf',quantization:{name:key.includes('Q4')?'Q4_K_M':'Q5_K_M'},loaded_instances:[]}));
 const check={passed:true,strictJson:true,contentCorrect:true,text:'{}',elapsed:54,input:172,output:476};
 const job={id:'same-name',model:keys[1],status:'no_winner',date:'2026-10-09T19:30:00Z',finished:true,outputMode:'schema',restoration:'unloaded',results:[{name:'GPU 23 %',stage:'quality',config:{contextLength:4096,gpu:{ratio:.23}},passed:4,minFreeMiB:382,checks:[check,check,check,check]}]};
 globalThis.fetch=async(url)=>{const path=new URL(url).pathname;const data=path==='/api/v1/models'?{models,windows_agent:{version:2.4,history:true,gpuTuning:true,modelQueue:true}}:path==='/agent/history'?{jobs:[job]}:null;assert.ok(data,path);return {ok:true,status:200,text:async()=>JSON.stringify(data)};};
 const $=fixture();await import('../dist/app.mjs?panel-test=duplicate-keys');await $('check').listeners.click();
 assert.ok($('model').children.every((option,index)=>option.textContent.includes(keys[index])));
 assert.ok($('queue-models').children.every((label,index)=>label.children[1].textContent.includes(keys[index])));
 const cell=$('runs-body').children[0].children[1];assert.equal(cell.children[2].textContent,keys[1]);cell.children[0].listeners.click();
 assert.equal($('auto-model-id').hidden,false);assert.ok($('auto-model-id').textContent.includes(keys[1]));
 assert.equal(JSON.parse($('auto-raw').textContent)[0].modelKey,keys[1]);assert.match($('auto-outcome').textContent,/4\/4 JSON-test/);assert.match($('auto-outcome').textContent,/GPU-minne/);
});
test('Quality file, model queue, per-task facit and comparison use separate results from GPU tuning',async()=>{
 const store=new Map();globalThis.localStorage={getItem:k=>store.get(k) || null,setItem:(k,v)=>store.set(k,v),removeItem:k=>store.delete(k)};
 const models=[{key:'gemma',display_name:'Gemma',type:'llm',format:'gguf',loaded_instances:[]},{key:'qwen',display_name:'Qwen',type:'llm',format:'gguf',loaded_instances:[]}];
 const suite={format:'ai-kontroll-quality-v1',id:'test',name:'Jobbtest',repeats:2,maxTokens:2048,cases:[{id:'fact',name:'Tidsandel'}]};
 const row={caseId:'fact',name:'Tidsandel',repeat:1,score:94,criticalFailures:0,strictJson:true,elapsed:7,input:100,output:50,text:'{"months":6,"percent":50}',checks:[{label:'Sex månader med 50 procent',passed:true,expected:6,actual:6}]};
 const job=(key,id,score,criticalFailures)=>({id,model:key,date:id==='a'?'2026-10-09T12:00:00Z':'2026-10-09T12:01:00Z',task:'quality',status:'complete',finished:true,suite:{...suite,maxTokens:4096,hash:'same-hash'},protocol:'quality-v1-schema-default-reasoning',temperature:0,maxTokens:4096,seed:42,reasoning:'default',selectedConfig:{contextLength:8192,gpu:{ratio:.9},evalBatchSize:256},instanceId:key+'-instance',results:[row],quality:{score,criticalFailures,comparable:true,completed:2,total:2,jsonPassed:2,elapsed:7},message:'Klart'});
 const a=job('gemma','a',94,0),b=job('qwen','b',100,1),queue={id:'quality-queue',models:['gemma','qwen'],index:0,finished:false,phase:'testing',records:[]};
 let started=false,poll=0,submitted,terminal;
 globalThis.fetch=async(url,options)=>{const path=new URL(url).pathname,body=options.body?JSON.parse(options.body):null;let data;
  if(path==='/api/v1/models')data={models,windows_agent:{version:2.3,modelQueue:true,qualityBench:true,gpuTuning:true,history:true,job:terminal}};
  else if(path==='/agent/history')data={jobs:terminal?[a,b]:[]};
  else if(path==='/agent/optimize'){submitted=body;started=true;data={id:queue.id,status:'running'};}
  else if(path==='/agent/job'){
   if(!started)data={status:'idle'};
   else if(poll++===0)data={...a,finished:false,queue};
   else data=terminal={...b,queue:{...queue,index:1,finished:true,status:'complete',message:'Kvalitetskön är klar.',records:[{model:'gemma',task:'quality',status:'complete',quality:a.quality},{model:'qwen',task:'quality',status:'complete',quality:b.quality}]}};
  }else throw Error(path);
  return {ok:true,status:200,text:async()=>JSON.stringify(data)};
 };
 const $=fixture();await import('../dist/app.mjs?panel-test=quality');await $('check').listeners.click();$('auto-task').value='quality';$('auto-task').listeners.change();assert.equal($('auto-start').disabled,true,'A file is required');
 $('quality-file').files=[{size:20,text:async()=>'{invalid'}];await $('quality-file').listeners.change();assert.match($('quality-file-info').textContent,/Kunde inte/);assert.equal($('auto-start').disabled,true);
 $('quality-file').files=[{size:JSON.stringify(suite).length,text:async()=>JSON.stringify(suite)}];await $('quality-file').listeners.change();$('auto-scope').value='queue';$('auto-scope').listeners.change();$('queue-all').listeners.click();assert.equal($('auto-start').disabled,false);assert.equal($('auto-context').disabled,true);
 assert.match($('quality-file-info').textContent,/2048/);$('quality-budget').value='4096';$('quality-budget').listeners.change();assert.match($('quality-file-info').textContent,/4096/);
 const timer=globalThis.setTimeout;globalThis.setTimeout=(fn,ms,...args)=>timer(fn,ms===1500?0:ms,...args);
 try{assert.equal((await $('auto-start').listeners.click()).status,'complete');}finally{globalThis.setTimeout=timer;}
 assert.equal(submitted.task,'quality');assert.deepEqual(submitted.models,['gemma','qwen']);assert.deepEqual(submitted.suite,{...suite,maxTokens:4096});assert.equal(suite.maxTokens,2048);$('quality-budget').value='file';$('quality-budget').listeners.change();assert.match($('quality-file-info').textContent,/2048/);
 assert.equal($('quality-results-panel').hidden,false);assert.equal($('tuning-table').hidden,true);assert.match($('auto-outcome').textContent,/100\/100/);assert.equal($('quality-comparison-body').children.length,2);
 const first=$('quality-comparison-body').children[0].children[0].children[0];assert.equal(first.textContent,'Gemma','Critical errors take priority over a higher score');first.listeners.click();assert.match($('auto-outcome').textContent,/94\/100/);
 $('quality-results').children[0].children[0].children[0].listeners.click();assert.match($('quality-detail-values').textContent,/50 procent/);assert.match($('quality-detail-values').textContent,/months/);assert.equal($('quality-detail').open,true);
 assert.equal(JSON.parse($('auto-settings-values').textContent).loadConfig.gpu.ratio,.9);assert.equal($('runs-body').children.length,2);
});
test('Old empty quality answers with length show Tokengräns instead of false critical errors',async()=>{
 const record={id:'old-quality',key:'qwen',name:'Qwen',date:'2026-10-09T12:00:00Z',kind:'auto',prompt:'Kvalitet · 0/100',result:{task:'quality',status:'complete',finished:true,model:'qwen',suite:{name:'Jobbtest',hash:'same'},maxTokens:2048,quality:{score:0,criticalFailures:3,comparable:true,total:1,completed:1},results:[{name:'Din annons: fullständig kravextraktion',repeat:1,score:0,criticalFailures:3,strictJson:false,checks:[{label:'Placering',passed:false}],text:'',error:null,finishReason:'length',reasoningTokens:2048,input:1500,output:2048,elapsed:90}]}};
 const store=new Map([['ai-control-history-v2',JSON.stringify([record])]]);globalThis.localStorage={getItem:k=>store.get(k)||null,setItem:(k,v)=>store.set(k,v)};
 const $=fixture();await import('../dist/app.mjs?panel-test=length');$('runs-body').children[0].children[1].children[0].listeners.click();
 assert.equal($('quality-results').children[0].children[2].textContent,'Tokengräns');assert.equal($('quality-results').children[0].children[3].textContent,'—');assert.equal($('quality-comparison-body').children.length,0);assert.match($('auto-outcome').textContent,/Ingen sammanlagd kvalitetspoäng/);assert.equal($('auto-progress-bar').value,1);
 $('quality-results').children[0].children[0].children[0].listeners.click();const detail=JSON.parse($('quality-detail-values').textContent);assert.equal(detail.poäng,null);assert.equal(detail.kritiskaFel,null);assert.deepEqual(detail.kontroller,[]);assert.match(detail.fel,/2048/);assert.equal(detail.slutorsak,'length');assert.equal(detail.reasoningTokens,2048);
});
test('Two model autotests, including no winner, appear in history and survive reload',async()=>{
 const store=new Map();globalThis.localStorage={getItem:k=>store.get(k) || null,setItem:(k,v)=>store.set(k,v),removeItem:k=>store.delete(k)};
 const models=[{key:'q8',display_name:'Qwen 8B',type:'llm',format:'gguf',max_context_length:32768,loaded_instances:[{id:'old8',config:{context_length:8192,eval_batch_size:256}}]},{key:'q35',display_name:'Qwen 35B',type:'llm',format:'gguf',max_context_length:32768,loaded_instances:[]}];
 let bad=false,calls=0,seq=0,lastBody;
 globalThis.fetch=async(url,options)=>{
  calls++;const path=new URL(url).pathname,body=options.body?JSON.parse(options.body):null;let data;
  if(path==='/api/v1/models')data={models};
  else if(path.endsWith('/unload')){for(const m of models)m.loaded_instances=m.loaded_instances.filter(i=>i.id!==body.instance_id);data={};}
  else if(path.endsWith('/load')){const m=models.find(m=>m.key===body.model),config=Object.fromEntries(Object.entries(body).filter(([k])=>!['model','echo_load_config'].includes(k)));const id='instance'+ ++seq;m.loaded_instances=[{id,config}];data={status:'loaded',instance_id:id,load_config:config};}
  else if(path==='/v1/chat/completions'){
   lastBody=body;const expected=checks.find(c=>c.prompt===body.messages.at(-1).content)?.expected;
   data={choices:[{message:{content:JSON.stringify(bad?{}:expected || {ready:true})},finish_reason:'stop'}],usage:{prompt_tokens:163,completion_tokens:45}};
  }else throw Error(path);
  return {ok:true,status:200,text:async()=>JSON.stringify(data)};
 };
 const $=fixture();await import('../dist/app.mjs?panel-test=1');
 $('auto-engine').value='rest';await $('check').listeners.click();await $('auto-start').listeners.click();
 assert.equal($('runs-body').children.length,1);assert.equal($('runs-empty').hidden,true);
 $('model').value='q35';bad=true;await $('auto-start').listeners.click();
 assert.equal($('runs-body').children.length,2);assert.ok($('auto-outcome').textContent.includes('Ingen profil valdes'));
 const persisted=JSON.parse(store.get('ai-control-history-v2'));assert.equal(persisted.length,2);assert.equal(persisted[0].name,'Qwen 35B');assert.equal(persisted[0].result.status,'no_winner');assert.equal(persisted[1].result.status,'complete');
 const before=calls;$('runs-body').children[1].children[1].children[0].listeners.click();assert.equal(calls,before,'Opening history must not reload the model');
 $('preset').value='job';$('preset').listeners.change();assert.equal($('output-format').value,'job');bad=false;
 await $('prompt-form').listeners.submit({preventDefault(){}});
 // The submit event launches an async request; allow its continuation to finish.
 await new Promise(resolve=>setTimeout(resolve,0));assert.equal(lastBody.response_format.json_schema.name,'job_requirements');assert.equal($('runs-body').children.length,3);
 const reload=fixture();await import('../dist/app.mjs?panel-test=2');assert.equal(reload('runs-body').children.length,3);assert.equal(reload('runs-empty').hidden,true);
});
test('Legacy zero-test profile errors are shown as a technical failure, not a quality result',async()=>{
 const record={id:'failed-sdk',kind:'auto',date:'2026-10-09T11:00:00+0200',name:'Qwen 27B',mode:'windows',prompt:'Autotest',elapsed:null,speed:null,input:null,output:null,result:{status:'no_winner',windows:true,restoration:'restored',outputMode:'schema',results:[{name:'GPU 34 %',config:{gpuRatio:.34},error:'SDK kunde inte läsa modellens laddningsinställningar.',checks:[]}]}};
 globalThis.localStorage.setItem('ai-control-history-v2',JSON.stringify([record]));const $=fixture();await import('../dist/app.mjs?panel-test=3');
 $('runs-body').children[0].children[1].children[0].listeners.click();assert.match($('auto-outcome').textContent,/Inga JSON-test genomfördes/);assert.match($('auto-outcome').textContent,/säger inget om modellens kvalitet/);assert.equal($('auto-results').children[0].children[3].textContent,'Ej kört');assert.match($('auto-results').children[0].children[0].children[1].textContent,/SDK kunde inte läsa/);
});
test('Old winner explains excluded low-VRAM profiles and exports the measured margin',async()=>{
 const check={passed:true,strictJson:true,contentCorrect:true,text:'{}',elapsed:60,input:172,output:489};
 const rows=[{name:'GPU 19 %',config:{context_length:4096,gpuRatio:.19,eval_batch_size:256},passed:4,elapsed:91.5,minFreeMiB:835,checks:[check,check,check,check]},{name:'GPU 25 %',config:{context_length:4096,gpuRatio:.25},passed:4,elapsed:57.8,minFreeMiB:113,checks:[check,check,check,check]}];
 const record={id:'legacy-memory',kind:'auto',date:'2026-10-09T12:00:00+0200',name:'Qwen 27B',mode:'windows',prompt:'Autotest',elapsed:91.5,speed:null,input:172,output:489,result:{status:'complete',windows:true,outputMode:'schema',results:rows,winner:rows[0]}};
 globalThis.localStorage.setItem('ai-control-history-v2',JSON.stringify([record]));const $=fixture();await import('../dist/app.mjs?panel-test=4');
 $('runs-body').children[0].children[1].children[0].listeners.click();assert.match($('auto-outcome').textContent,/113/);assert.match($('auto-outcome').textContent,/384 MiB/);assert.equal($('auto-settings').hidden,false);
 const raw=JSON.parse($('auto-raw').textContent);assert.equal(raw[1].minFreeMiB,113);assert.match(raw[1].selectionReason,/Bortvald/);
});
test('Multiple selected models submit one Windows queue and polling accepts the next model ID',async()=>{
 const store=new Map();globalThis.localStorage={getItem:k=>store.get(k)||null,setItem:(k,v)=>store.set(k,v),removeItem:k=>store.delete(k)};
 const models=[{key:'q8',display_name:'Qwen 8B',type:'llm',format:'gguf',loaded_instances:[]},{key:'q27',display_name:'Qwen 27B',type:'llm',format:'gguf',loaded_instances:[]},{key:'embedding',type:'embedding',format:'gguf',loaded_instances:[]}];
 const check={passed:true,strictJson:true,contentCorrect:true,text:'{}',elapsed:1,input:172,output:45};
 const row={name:'GPU 21 %',config:{contextLength:4096,gpu:{ratio:.21},evalBatchSize:256},effectiveConfig:{contextLength:4096,gpu:{ratio:.21},evalBatchSize:256},stage:'quality',passed:4,elapsed:1,speed:null,minFreeMiB:500,checks:[check,check,check,check],probe:{speed:8.5,approximate:true}};
 const first={id:'model-one',model:'q8',date:'2026-10-09T12:00:00+0200',status:'no_winner',finished:true,outputMode:'schema',message:'Ingen profil godkänd',results:[],winner:null};
 const last={id:'model-two',model:'q27',date:'2026-10-09T12:10:00+0200',status:'complete',finished:true,outputMode:'schema',message:'Profil vald',results:[row],winner:row,selectedConfig:row.effectiveConfig};
 const queue={id:'queue-one',models:['q8','q27'],index:0,status:'running',phase:'testing',finished:false,records:[]};
 let started=false,poll=0,submitted,terminal=null;
 globalThis.fetch=async(url,options)=>{
  const path=new URL(url).pathname,body=options.body?JSON.parse(options.body):null;let data;
  if(path==='/api/v1/models')data={models,windows_agent:{version:2.2,modelQueue:true,adaptiveGpu:true,gpuTuning:true,history:true,job:terminal}};
  else if(path==='/agent/history')data={jobs:terminal?[first,last]:[]};
  else if(path==='/agent/optimize'){submitted=body;started=true;data={id:queue.id,status:'running'};}
  else if(path==='/agent/job'){
   if(!started)data={status:'idle'};
   else if(poll++===0)data={...first,status:'running',finished:false,results:[{name:'GPU 0 %',stage:'probe',passed:null,config:{contextLength:4096,gpu:{ratio:0}},checks:[],minFreeMiB:7000,probe:{speed:5,approximate:true}}],queue};
   else if(poll===2)data={...last,finished:false,queue:{...queue,index:1,records:[{model:'q8',status:'no_winner'}]}};
   else data=terminal={...last,queue:{...queue,index:1,finished:true,status:'complete',message:'Modellkön är klar.',records:[{model:'q8',status:'no_winner'},{model:'q27',status:'complete',profile:row.name,elapsed:1}]}};
  }else throw Error(path);
  return {ok:true,status:200,text:async()=>JSON.stringify(data)};
 };
 const $=fixture();await import('../dist/app.mjs?panel-test=5');await $('check').listeners.click();$('auto-scope').value='queue';$('auto-scope').listeners.change();$('queue-all').listeners.click();assert.equal($('queue-models').children.length,2);assert.equal($('auto-start').disabled,false);
 const timer=globalThis.setTimeout;globalThis.setTimeout=(fn,ms,...args)=>timer(fn,ms===1500?0:ms,...args);
 try{const result=await $('auto-start').listeners.click();assert.equal(result.status,'complete');}finally{globalThis.setTimeout=timer;}
 assert.deepEqual(submitted.models,['q8','q27']);assert.equal(submitted.model,undefined);assert.match($('queue-progress').textContent,/klar/);assert.equal($('queue-results').children.length,2);assert.match($('queue-results').children[0].textContent,/ingen profil/);assert.equal($('runs-body').children.length,2);
 assert.match($('auto-outcome').textContent,/Qwen|GPU 21/);assert.equal($('auto-settings').hidden,false);assert.equal(JSON.parse($('auto-settings-values').textContent).model,'q27');
});


test('Export button downloads full agent report with selected suite and no model request',async()=>{
 globalThis.localStorage={getItem:()=>null,setItem(){}};
 const $=fixture();let clicked=false,blob,submitted;
 document.body=new Element();const create=document.createElement;
 document.createElement=tag=>{const e=create(tag);e.click=()=>{clicked=true;assert.match(e.download,/ai-kontroll-report-.*\.json/);};e.remove=()=>{};return e;};
 const oldCreate=URL.createObjectURL,oldRevoke=URL.revokeObjectURL;
 URL.createObjectURL=value=>{blob=value;return 'blob:test';};URL.revokeObjectURL=()=>{};
 globalThis.fetch=async(url,options)=>{
  const path=new URL(url).pathname;let data;
  if(path==='/api/v1/models')data={models:[],windows_agent:{version:2.6,reportExport:true}};
  else if(path==='/agent/export'){submitted=JSON.parse(options.body);data={format:'ai-kontroll-report-v1',runs:[{id:'older-than-visible-history'}],warnings:[]};}
  else throw Error('Unexpected model request: '+path);
  return {ok:true,status:200,text:async()=>JSON.stringify(data)};
 };
 try{
  await import('../dist/app.mjs?panel-test=export');assert.equal($('history-export').disabled,true);
  await $('check').listeners.click();assert.equal($('history-export').disabled,false);
  const suite={format:'ai-kontroll-quality-v1',name:'Synthetic',cases:[{id:'a'}],maxTokens:512};
  $('quality-file').files=[{size:50,text:async()=>JSON.stringify(suite)}];await $('quality-file').listeners.change();
  await $('history-export').listeners.click();assert.equal(clicked,true);assert.deepEqual(submitted.suite,suite);
  assert.equal(JSON.parse(await blob.text()).runs.length,1);assert.equal($('history-export').disabled,false);
 }finally{URL.createObjectURL=oldCreate;URL.revokeObjectURL=oldRevoke;}
});
