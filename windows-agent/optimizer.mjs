import {makePayload,parseResponse} from './api.mjs';
export const checks=[
  {name:'Kravbedömning',prompt:'Fiktivt exempel: kandidaten bygger en C#-tjänst och ansvarar för projektets CI/CD. Kandidaten har inte lämnat några uppgifter om testautomatisering. Annonsen kräver C#, CI/CD och testautomatisering. Svara bara med ett JSON-objekt med exakt nycklarna csharp, cicd och testautomatisering. Statusvärden: uppfyllt, okänt eller ej uppfyllt. Saknad information är okänt, inte ej uppfyllt.',expected:{csharp:'uppfyllt',cicd:'uppfyllt',testautomatisering:'okänt'}},
  {name:'Fakta utan påhitt',prompt:'Fiktivt exempel: en utvecklare har arbetat fyra år med .NET, använder C# och Python och saknar Azure-certifiering. Svara endast med JSON med exakt nycklarna languages (lista med språk i ordningen C# och Python), yearsDotnet (tal) och azureCertified (boolean).',expected:{languages:['C#','Python'],yearsDotnet:4,azureCertified:false}}
];
const statusSchema={type:'string',enum:['uppfyllt','okänt','ej uppfyllt']};
checks[0].schema={type:'object',properties:{csharp:statusSchema,cicd:statusSchema,testautomatisering:statusSchema},required:['csharp','cicd','testautomatisering'],additionalProperties:false};
checks[1].schema={type:'object',properties:{languages:{type:'array',items:{type:'string'}},yearsDotnet:{type:'number',minimum:0},azureCertified:{type:'boolean'}},required:['languages','yearsDotnet','azureCertified'],additionalProperties:false};
export const benchmarkVersion=2;
function canonical(v){if(Array.isArray(v))return v.map(canonical);if(v && typeof v==='object')return Object.fromEntries(Object.keys(v).sort().map(k=>[k,canonical(v[k])]));return v;}
export function assess(text,expected){
  const trimmed=String(text || '').trim(),fence=trimmed.match(/^```(?:json)?\s*\n?([\s\S]*?)\n?```$/i);
  const strictJson=!fence;let value;const issues=[];
  try{value=JSON.parse(fence?fence[1]:trimmed);}catch{return {passed:false,strictJson:false,contentCorrect:false,issues:['Svaret kunde inte tolkas som JSON.']};}
  if(fence)issues.push('JSON ligger i ett kodblock; API-svaret är inte ren JSON.');
  const contentCorrect=JSON.stringify(canonical(value))===JSON.stringify(canonical(expected));
  if(!contentCorrect){
    if(!value || typeof value!=='object' || Array.isArray(value))issues.push('Förväntade ett JSON-objekt.');
    else{
      for(const [key,wanted] of Object.entries(expected))if(JSON.stringify(canonical(value[key]))!==JSON.stringify(canonical(wanted)))issues.push(key+': förväntat '+JSON.stringify(wanted)+', fick '+(key in value?JSON.stringify(value[key]):'saknat fält')+'.');
      for(const key of Object.keys(value))if(!(key in expected))issues.push('Oväntat fält: '+key+'.');
    }
  }
  return {passed:strictJson&&contentCorrect,strictJson,contentCorrect,issues};
}
export function passes(text,expected){return assess(text,expected).passed;}
export function benchmarkPayload(model,check,maxTokens=1024){
  return {...makePayload({mode:'openai',model,prompt:check.prompt,system:'Bedöm bara information i underlaget. Hitta inte på erfarenheter eller certifieringar. Svara med JSON enligt schemat.',temperature:0,maxTokens,reasoning:'default'}),seed:42,response_format:{type:'json_schema',json_schema:{name:'job_check',strict:true,schema:check.schema}}};
}
export function median(values){const n=values.filter(Number.isFinite).sort((a,b)=>a-b);if(!n.length)return null;const mid=Math.floor(n.length/2);return n.length%2?n[mid]:(n[mid-1]+n[mid])/2;}
const fields=['context_length','eval_batch_size','flash_attention','offload_kv_cache_to_gpu','num_experts'];
export function loadConfig(config={}){return Object.fromEntries(fields.filter(k=>config[k]!==undefined).map(k=>[k,config[k]]));}
export function profilesFor(model,context){
  if(!Number.isInteger(context)||![2048,4096,8192].includes(context))throw new Error('Välj 2048, 4096 eller 8192 kontext-token.');
  if(model.max_context_length && context>model.max_context_length)throw new Error('Modellen stöder inte den valda kontextlängden.');
  if(model.loaded_instances?.length>1)throw new Error('Modellen har flera laddade instanser. Välj en modell med högst en instans för autotestet.');
  if(model.format && model.format!=='gguf')throw new Error('Det här autotestet kräver en GGUF-modell med llama.cpp-motorn.');
  const original=model.loaded_instances?.[0];const experts=Number.isInteger(original?.config?.num_experts)?{num_experts:original.config.num_experts}:{};
  const base={context_length:context,flash_attention:true,...experts};
  const profiles=[...(original?[{name:'Nuvarande inställningar',config:loadConfig(original.config),baseline:true,existingId:original.id}]:[]),
    {name:'Mindre GPU-cache',config:{...base,eval_batch_size:256,offload_kv_cache_to_gpu:false}},
    {name:'GPU-cache · batch 256',config:{...base,eval_batch_size:256,offload_kv_cache_to_gpu:true}},
    {name:'GPU-cache · batch 512',config:{...base,eval_batch_size:512,offload_kv_cache_to_gpu:true}}];
  return profiles.filter((p,i,a)=>a.findIndex(q=>JSON.stringify(canonical(q.config))===JSON.stringify(canonical(p.config)))===i);
}
export function chooseWinner(results){
  const valid=results.filter(r=>!r.error && r.passed===4 && Number.isFinite(r.elapsed));
  if(!valid.length)return null;
  const fastest=Math.min(...valid.map(r=>r.elapsed));
  const nearby=valid.filter(r=>r.elapsed<=fastest*1.1);
  return nearby.find(r=>r.baseline) || nearby.find(r=>r.config.offload_kv_cache_to_gpu===false) || nearby.sort((a,b)=>a.elapsed-b.elapsed)[0];
}
export class StopRequested extends Error{constructor(){super('Stopp begärt.');this.name='StopRequested';}}
export async function optimizeModel({model,context=4096,outputMode='schema',api,onProgress=()=>{},shouldStop=()=>false,clock=()=>performance.now()}){
  if(!model || model.type!=='llm' || !model.key)throw new Error('Välj en språkmodell från native API.');
  const profiles=profilesFor(model,context),original=model.loaded_instances?.[0],results=[];
  const modelKey=model.selected_variant || model.key;
  const allowed=model.capabilities?.reasoning?.allowed_options || [];
  const reasoning=outputMode==='schema'?'default':allowed.includes('off')?'off':'default';
  let current=original?{id:original.id,config:loadConfig(original.config)}:null;
  let changed=false,uncertain=false,retained=false;
  function stop(){if(shouldStop())throw new StopRequested();}
  async function unload(){if(current){const id=current.id;try{await api('/api/v1/models/unload',{instance_id:id});}catch(e){if(!e.status || (e.status>=200&&e.status<300))uncertain=true;throw e;}current=null;changed=true;}}
  async function load(config){
    changed=true;
    let r;
    try{r=await api('/api/v1/models/load',{model:modelKey,...config,echo_load_config:true});}
    catch(e){if(!e.status || (e.status>=200&&e.status<300))uncertain=true;throw e;}
    if(!r.instance_id || r.status!=='loaded'){uncertain=true;throw new Error('API:t bekräftade inte att modellen laddades. Kontrollera LM Studio.');}
    current={id:r.instance_id,config:loadConfig(r.load_config || config)};
    if(!r.load_config)throw new Error('API:t bekräftade inte laddningsinställningarna. Uppdatera LM Studio innan autotestet.');
    for(const [k,v] of Object.entries(config))if(r.load_config[k]!==v)throw new Error('Inställningen '+k+' tillämpades inte av servern. Profilen jämförs inte.');
    return current;
  }
  async function chat(check,maxTokens=1024){
    const prompt=typeof check==='string'?check:check.prompt;
    const schemaMode=outputMode==='schema',mode=schemaMode?'openai':'native';
    const body=schemaMode ? benchmarkPayload(current.id,typeof check==='string'?{prompt:'Svara med {"ready":true}.',schema:{type:'object',properties:{ready:{type:'boolean'}},required:['ready'],additionalProperties:false}}:check,maxTokens) : makePayload({mode,model:current.id,prompt,system:'Svara endast med giltig JSON när JSON efterfrågas. Hitta inte på erfarenheter eller certifieringar.',temperature:0,maxTokens,reasoning});
    const started=clock();let raw;
    try{raw=await api(schemaMode?'/v1/chat/completions':'/api/v1/chat',body);}catch(e){if(!e.status || (e.status>=200&&e.status<300))uncertain=true;throw e;}
    return {...parseResponse(raw,mode),elapsed:(clock()-started)/1000};
  }
  async function restore(){
    if(uncertain)return {status:'unknown',message:'Ett anrop tappade kontakten med servern. Ingen fler modelländring skickades. Kontrollera aktuell modell i LM Studio.'};
    if(!changed)return {status:'unchanged'};
    onProgress({phase:'restore',message:'Återställer tidigare API-inställningar …',results});
    try{await unload();if(original)await load(loadConfig(original.config));return {status:'restored',instanceId:current?.id || null};}
    catch(e){return {status:'failed',message:'Återställningen misslyckades: '+e.message};}
  }
  try{
    for(let index=0;index<profiles.length;index++){
      stop();const profile=profiles[index];const row={...profile,passed:0,elapsed:null,speed:null,ttft:null,checks:[],error:null};
      onProgress({phase:'load',message:`Profil ${index+1}/${profiles.length}: ${profile.name}`,index,total:profiles.length,results});
      try{
        if(!profile.existingId){await unload();stop();await load(profile.config);}else if(current?.id!==profile.existingId)throw new Error('Den ursprungliga instansen är inte tillgänglig.');
        stop();await chat('Svara bara OK.',256);stop();
        for(let repeat=0;repeat<2;repeat++)for(const check of checks){
          stop();onProgress({phase:'test',message:`${profile.name} · ${check.name}, omgång ${repeat+1}/2`,index,total:profiles.length,results});
          const result=await chat(check);const assessment=assess(result.text,check.expected);row.checks.push({...result,name:check.name,...assessment});row.passed+=Number(assessment.passed);
        }
        row.elapsed=median(row.checks.map(r=>r.elapsed));row.speed=median(row.checks.map(r=>r.speed));row.ttft=median(row.checks.map(r=>r.ttft));
      }catch(e){if(e.name==='StopRequested' || uncertain)throw e;row.error=e.message;}
      results.push(row);onProgress({phase:'result',message:'Profilen är testad.',index,total:profiles.length,results});
    }
    stop();const winner=chooseWinner(results);
    if(!winner)return {status:'no_winner',results,restoration:await restore(),reasoning,outputMode,benchmarkVersion};
    onProgress({phase:'apply',message:'Laddar den valda profilen …',results});
    if(JSON.stringify(canonical(current?.config || {}))!==JSON.stringify(canonical(winner.config))){await unload();stop();await load(winner.config);}
    stop();retained=true;
    return {status:'complete',results,winner,instanceId:current.id,reasoning,temperature:0,maxTokens:1024,outputMode,benchmarkVersion};
  }catch(e){return {status:e.name==='StopRequested'?'stopped':'error',message:e.message,results,outputMode,benchmarkVersion,restoration:retained?{status:'unchanged'}:await restore()};}
}
