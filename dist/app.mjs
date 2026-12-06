import {baseUrl,parseModels,makePayload,parseResponse,requestJson,paths} from './api.mjs';
import {optimizeModel,median} from './optimizer.mjs';
import {readHistory,writeHistory,mergeHistory,autoRecord,qualityComparison,normalizeQualityResult} from './history.mjs';
const $ = id => document.getElementById(id);
const bridge=globalThis.LOCAL_BRIDGE;
const state={connected:false,models:[],runs:[],checking:false,busy:false,controller:null,checkController:null,checkGeneration:0,last:null,autoBusy:false,autoStop:false,windowsAgent:null,queueSelected:new Set(),queueInputs:[],qualitySuite:null,qualityHash:null,autoModelInfo:null,workingSelections:{}};
try{state.runs=readHistory(localStorage);}catch{}
const nf=new Intl.NumberFormat('sv-SE',{maximumFractionDigits:1});
const count=n=> n===null || n===undefined ? '—' : new Intl.NumberFormat('sv-SE').format(n);
const seconds=n=> n===null || n===undefined ? '—' : nf.format(n)+' s';
const mode=()=>$('api-mode').value;
const newId=()=>globalThis.crypto?.randomUUID?.() || Date.now().toString(36)+'-'+Math.random().toString(36).slice(2);
function persist(){if(bridge)return;try{localStorage.setItem('ai-control-preferences',JSON.stringify({base:$('base-url').value,mode:mode()}));}catch{}}
try{const p=JSON.parse(localStorage.getItem('ai-control-preferences') || 'null');if(p){$('base-url').value=baseUrl(p.base);if(paths[p.mode])$('api-mode').value=p.mode;}}catch{}
if(bridge){$('base-url').value=bridge.windows?location.origin:bridge.target;$('base-url').readOnly=true;$('connection-note').textContent=bridge.windows ? 'Windows-agent · optimering och API-anrop körs på den här datorn.' : 'Lokal Mac-hjälp · anrop går via den här MacBooken till din stationära dator.';document.querySelector('.private').textContent='Lokalt';document.querySelector('.local-help').hidden=true;}

function endpoint(){return bridge ? location.origin : baseUrl($('base-url').value);}
function status(kind,text){$('status-dot').className='status-dot '+kind;$('status-text').textContent=text;}
function notice(text,info=false){const el=$('notice');el.textContent=text;el.classList.toggle('info',info);el.hidden=!text;if(text){const b=document.createElement('button');b.className='quiet';b.textContent='Anslutningshjälp';b.addEventListener('click',()=> $('help').showModal());el.append(b);}}
function errorText(error,timeout=false){if(error.name === 'AbortError')return timeout ? 'Tidsgränsen nåddes. Servern kan fortfarande arbeta. Kontrollera LM Studio innan du kör igen.' : 'Anropet avbröts. Servern kan fortfarande slutföra genereringen.';if(error instanceof TypeError)return 'Webbläsaren kunde inte nå API:t. Kontrollera att datorn är vaken, att du är på samma nätverk och att servern tillåter LAN och CORS. Vid blockering: använd den lokala Mac-hjälpen.';return error.message || 'Anropet misslyckades.';}
function controls(){
  $('history-export').disabled=!state.connected || !state.windowsAgent?.reportExport || !!state.exportBusy;
  $('history-export').title=state.windowsAgent?.reportExport?'Spara alla arkiverade Windows-resultat i en JSON-fil':'Kräver Windows-agent v2.6';
  $('check').disabled=state.busy || state.checking;
  $('check').innerHTML=state.checking ? 'Kontrollerar …' : '<span class="reload" aria-hidden="true">↻</span> Kontrollera API';
  $('send').disabled=!state.connected || state.busy || state.checking || !state.models.length || !!(state.windowsAgent?.job && !state.windowsAgent.job.finished);
  $('send').innerHTML=state.busy ? 'Kör test …' : 'Kör test <span aria-hidden="true">▷</span>';
  $('cancel').hidden=!state.busy || state.autoBusy;
  if(state.windowsAgent)$('auto-engine').value='windows';
  const gpuMode=$('auto-engine').value==='windows';
  const queueMode=$('auto-scope').value==='queue',queueReady=gpuMode && !!state.windowsAgent?.modelQueue;
  $('auto-scope').disabled=state.busy;
  $('queue-picker').hidden=!queueMode;
  $('queue-all').disabled=$('queue-none').disabled=state.busy || !queueReady;
  for(const input of state.queueInputs)input.disabled=state.busy || !queueReady;
  $('queue-count').textContent=state.queueSelected.size+' valda'+(!queueReady?' · kräver Windows-agent v2.2':' · högst 20');
  const agentReady=state.windowsAgent?.version>=2.1 && state.windowsAgent.gpuTuning;
  const activeJob=state.windowsAgent?.job && !state.windowsAgent.job.finished;
  const quality=$('auto-task').value==='quality';
  $('auto-task').disabled=state.busy;$('quality-file').disabled=state.busy;$('quality-budget').disabled=state.busy;
  $('quality-reasoning').disabled=state.busy || !state.windowsAgent?.qualityReasoning;
  $('quality-profile').disabled=state.busy || queueMode || !state.windowsAgent?.workingProfileSelection;
  $('quality-file-panel').hidden=!quality;
  $('auto-start').disabled=state.busy || state.checking || !state.connected || mode()!=='native' || !state.models.length || (gpuMode && !agentReady) || (!activeJob && queueMode && (!queueReady || !state.queueSelected.size || state.queueSelected.size>20));
  if(quality && !activeJob && (!gpuMode || !state.windowsAgent?.qualityBench || !state.qualitySuite))$('auto-start').disabled=true;
  if(quality && !activeJob && $('quality-reasoning').value==='off' && !state.windowsAgent?.qualityReasoning)$('auto-start').disabled=true;
  if(quality && !activeJob && $('quality-profile').value && (queueMode || !selectedWorkingProfile()))$('auto-start').disabled=true;
  if(quality && !activeJob && state.qualitySuite?.gradingVersion===2 && !state.windowsAgent?.qualityGradingVersions?.includes(2))$('auto-start').disabled=true;
  $('auto-context').disabled=state.busy || quality;
  $('auto-stop').hidden=!state.autoBusy;
  $('auto-stop').disabled=state.autoStop;
  $('auto-engine').disabled=state.busy || !!state.windowsAgent;
  $('auto-output').disabled=state.busy || quality;
  $('auto-start').textContent=activeJob ? 'Visa pågående autotest / modellkö' : queueMode ? 'Starta modellkö · '+state.queueSelected.size+' modeller' : gpuMode ? 'Autooptimera GPU och modell' : 'Kör begränsat REST-test';
  $('auto-hint').textContent=mode()!=='native' ? 'Välj native API och kontrollera API för modellstyrning. Schema-testet använder sedan OpenAI-endpointen för JSON-svar.' : state.windowsAgent ? agentReady ? state.windowsAgent.adaptiveGpu ? 'Börjar vid 0 % GPU offload, stegar upp och förfinar nära minnesgränsen. Korta prestandaprov följs av fyra JSON-test för upp till tre kandidater. Jobbet fortsätter på Windows om fliken stängs.' : 'Denna agent provar förvalda GPU-andelar. Uppdatera till v2.2 för sökning från 0 % och förfining nära minnesgränsen. Pågående test kan slutföras först.' : 'Äldre Windows-agent. Hämta agent v2.2 i Anslutningshjälp, ersätt filerna och starta om den för GPU-test och historik.' : gpuMode ? 'Anslut Windows-agenten på port 8765 och ange agentens token. Agent v2.2 söker efter en bra GPU-andel med uppmätt VRAM-marginal.' : 'REST-test: kontext, batch, Flash Attention och KV-cache. GPU-lager ändras inte. Håll fliken öppen och pausa andra anrop.';
  if(quality){
    $('auto-start').textContent=activeJob?'Visa pågående test / modellkö':queueMode?'Starta kvalitetskö · '+state.queueSelected.size+' modeller':'Kör kvalitetstest';
    $('auto-hint').textContent=!state.windowsAgent?.qualityBench?'Kvalitetstest kräver Windows-agent v2.3. Uppdatera agenten, starta om och kontrollera API.':'Använder sparade inställningar i recommendations.json, utan GPU-sökning. Välj testfil och modeller. Saknas en profil stoppas kön före urladdning. Alla modeller ejectas före varje modell. Jobbet fortsätter på Windows om fliken stängs.';
  }
  if(quality && state.windowsAgent?.qualityBench && state.windowsAgent.version<2.5)$('auto-hint').textContent+=' Uppdatera till agent v2.5 så att även Windows-historiken skiljer tokengränser från facitfel.';
  if(!quality && gpuMode && agentReady && state.windowsAgent.adaptiveGpu)$('auto-hint').textContent+=state.windowsAgent.version>=2.4?' Vid minnesgränsen kan upp till tre andra uppmätta profiler provas.':' Uppdatera Windows-agenten till v2.4 för reservprofiler när JSON-proven når minnesgränsen.';
  $('control-mode').textContent=!state.connected ? 'Kontrollera API för att se styrningen.' : state.windowsAgent ? 'Windows-agent v'+(state.windowsAgent.version || 1)+' · GPU-styrning via SDK'+(state.windowsAgent.gpu ? ' · '+state.windowsAgent.gpu.name : ' · VRAM-mätning saknas') : 'Direkt till LM Studio · GPU-lager kan inte ändras med REST-testet';
  $('agent-connect').hidden=!!bridge || !!state.windowsAgent;
  for(const id of ['base-url','api-mode','model','temperature','max-tokens','preset','system-prompt','prompt','api-token','output-format'])$(id).disabled=state.busy || (id==='model' && !state.models.length);
  const schemaPrompt=$('output-format').value==='job';
  $('reasoning').disabled=state.busy || mode()==='openai' || schemaPrompt;
  $('reasoning-info').textContent=schemaPrompt ? 'Jobbkrav använder JSON-schema via OpenAI-endpointen, även när native är valt för modellstyrning. Reasoning följer modellens standard.' : mode()==='openai' ? 'Reasoning väljs i modellen för OpenAI-varianten. Inget reasoning-fält skickas.' : 'Native API: välj bara ett läge som modellen stöder.';
}
function modelLabel(model){
  const duplicate=state.models.filter(m=>m.name===model.name).length>1;
  return model.name+(model.quantization?' · '+model.quantization:'')+(duplicate?' · '+model.key:'');
}
function showModelIdentity(result={},key=null){
  const info=result.modelInfo || {},modelKey=info.key || result.model || key;
  state.autoModelInfo={...info,key:modelKey};
  const parts=[];if(modelKey)parts.push('Modellnyckel: '+modelKey);
  if(info.file && info.file!==modelKey)parts.push('Modellfil: '+info.file);
  if(info.quantization)parts.push('Kvantiseringsvariant: '+info.quantization);
  $('auto-model-id').hidden=!modelKey;$('auto-model-id').textContent=parts.join(' · ');
}
function renderQueuePicker(){
  $('queue-models').replaceChildren();state.queueInputs=[];
  const available=state.models.filter(m=>m.native && (!m.native.format || m.native.format==='gguf'));
  state.queueSelected=new Set([...state.queueSelected].filter(key=>available.some(m=>m.key===key)));
  for(const model of available){const label=document.createElement('label'),input=document.createElement('input'),text=document.createElement('span');input.type='checkbox';input.value=model.key;input.checked=state.queueSelected.has(model.key);text.textContent=modelLabel(model);input.addEventListener('change',()=>{if(input.checked)state.queueSelected.add(model.key);else state.queueSelected.delete(model.key);controls();});label.append(input,text);$('queue-models').append(label);state.queueInputs.push(input);}
}
function renderQueue(queue){
  $('queue-status').hidden=!queue;$('queue-results').replaceChildren();if(!queue)return;
  const names=key=>{const model=state.models.find(m=>m.key===key);return model?modelLabel(model):key;};
  $('queue-progress').textContent=queue.finished?queue.message:'Modell '+(queue.index+1)+' av '+queue.models.length+' · '+names(queue.models[queue.index])+(queue.phase==='ejecting'?' · ejectar laddade modeller':'');
  for(const [index,key] of queue.models.entries()){const row=queue.records.find(r=>r.model===key),li=document.createElement('li');li.textContent=names(key)+' · '+(row?row.task==='quality' && row.quality?.tokenLimited?'tokengräns · ej poängsatt':row.task==='quality' && row.quality?.comparable?'klar · '+nf.format(row.quality.score)+'/100 · '+row.quality.criticalFailures+' kritiska fel':row.status==='complete'?'klar · profil vald':row.status==='no_winner'?'klar · ingen profil godkänd':row.status==='stopped'?'stoppad':'tekniskt fel':!queue.finished && index===queue.index?'pågår':queue.finished?'ej körd':'väntar');if(row?.profile){const detail=document.createElement('small');detail.textContent=row.profile+' · '+seconds(row.elapsed);li.append(detail);}else if(row?.status==='error'){const detail=document.createElement('small');detail.textContent=row.message;li.append(detail);}$('queue-results').append(li);}
}
function invalidate(){state.checkGeneration++;state.checkController?.abort();state.checking=false;state.connected=false;state.models=[];state.windowsAgent=null;renderQueuePicker();$('model').replaceChildren(new Option('Kontrollera API för att hämta modeller',''));$('model-info').textContent='Modeller hämtas från servern. Embeddingmodeller filtreras bort.';status('idle','Inte kontrollerad');controls();persist();}
function selectedWorkingProfile(){const key=state.models.find(m=>m.id===$('model').value)?.key;return state.windowsAgent?.workingProfiles?.[key]?.find(p=>p.id===$('quality-profile').value);}
function renderWorkingProfiles(){
  const key=state.models.find(m=>m.id===$('model').value)?.key,profiles=state.windowsAgent?.workingProfiles?.[key] || [],selected=state.workingSelections[key] || '';
  const options=[new Option('Sparad originalprofil · recommendations.json',''),...profiles.map(p=>new Option(p.name,p.id))];
  if(selected && !profiles.some(p=>p.id===selected))options.push(new Option('Vald arbetsprofil saknas · kontrollera filen',selected));
  $('quality-profile').replaceChildren(...options);$('quality-profile').value=selected;
  const profile=selectedWorkingProfile();
  $('quality-profile-info').textContent=profile ? 'Vald arbetsprofil: GPU '+count(profile.config.gpu.ratio*100)+' % · kontext '+count(profile.config.contextLength)+'. Används vid nästa kvalitetstest för en modell; originalprofilen bevaras.' : selected ? 'Profilen saknas. Inget test kan startas med detta val.' : 'Använder modellens originalprofil. Separata arbetsprofiler gäller kvalitetstest för en modell och ersätter inte originalet.';
}
function modelInfo(){renderWorkingProfiles();const m=state.models.find(m=>m.id===$('model').value);if(!m)return;const parts=['Modellnyckel: '+m.key];if(m.loaded !== null)parts.push(m.loaded ? 'Laddad i LM Studio' : 'Inte laddad · kräver laddning eller JIT i LM Studio');if(m.quantization)parts.push(m.quantization);if(m.context)parts.push(count(m.context)+' kontext-token');if(m.size!==null)parts.push(nf.format(m.size)+' GiB modellfil');$('model-info').textContent=parts.join(' · ') || 'Modell-ID från servern.';controls();}
async function checkApi(){
  if(state.busy || state.checking)return {status:'busy'};
  let base;try{base=endpoint();}catch(e){notice(e.message);return {status:'error',message:e.message};}
  const selected=$('model').value,chosenMode=mode();const generation=++state.checkGeneration;
  state.checking=true;state.connected=false;state.checkController=new AbortController();const controller=state.checkController;
  let timedOut=false;const timer=setTimeout(()=>{timedOut=true;controller.abort();},12000);
  const started=performance.now();notice('');status('checking','Kontrollerar …');controls();
  try{
    const data=await requestJson({base,path:paths[chosenMode].models,token:$('api-token').value.trim(),signal:controller.signal,bridgeToken:bridge?.token});
    if(generation!==state.checkGeneration)return {status:'cancelled'};
    const models=parseModels(data,chosenMode);state.models=models;state.connected=true;state.windowsAgent=chosenMode==='native' ? data.windows_agent || null : null;
    $('model').replaceChildren(...(models.length ? models.map(m=>new Option(modelLabel(m)+(m.loaded===true ? ' · laddad' : ''),m.id)) : [new Option('Inga språkmodeller hittades','')]));
    if(models.some(m=>m.id===selected))$('model').value=selected;else{const preferred=models.find(m=>m.loaded===true && /qwen/i.test(m.key)) || models.find(m=>/qwen.*8b/i.test(m.key)) || models.find(m=>m.loaded===true);if(preferred)$('model').value=preferred.id;}
    renderQueuePicker();if(state.windowsAgent?.job?.queue)renderQueue(state.windowsAgent.job.queue);
    status('online','Tillgängligt · '+nf.format(performance.now()-started)+' ms');modelInfo();persist();if(!models.length)notice('API:t är tillgängligt men saknar språkmodeller. Ladda ner eller ladda en modell i LM Studio.',true);
    if(state.windowsAgent){$('auto-engine').value='windows';if(state.windowsAgent.history){try{const history=await requestJson({base,path:'/agent/history',token:$('api-token').value.trim(),signal:controller.signal,bridgeToken:bridge?.token});if(generation!==state.checkGeneration)return {status:'cancelled'};const rows=(history.jobs || []).map(job=>{const result=normalizeWindowsJob(job);return autoRecord({id:'windows-'+job.id,key:job.model,name:models.find(m=>m.key===job.model)?.name || job.model,date:job.date || new Date(),result});});saveRuns(rows);}catch(e){notice('API:t fungerar, men Windows-historiken kunde inte hämtas: '+errorText(e),true);}}}
    return {status:'online',models:models.map(m=>({id:m.id,name:m.name,loaded:m.loaded}))};
  }catch(e){if(generation!==state.checkGeneration)return {status:'cancelled'};state.models=[];$('model').replaceChildren(new Option('Kontrollera API för att hämta modeller',''));status('error',e.status ? 'API-fel · '+e.status : 'Ingen anslutning');notice(errorText(e,timedOut));return {status:'error',message:errorText(e,timedOut)};
  }finally{clearTimeout(timer);if(generation===state.checkGeneration){state.checking=false;controls();}}
}
function setAnswerLoading(elapsed){$('answer-state').hidden=false;$('answer-content').hidden=true;$('raw-details').hidden=true;$('copy').disabled=true;$('answer-state').replaceChildren();const spin=document.createElement('div');spin.className='spinner';spin.setAttribute('aria-hidden','true');const h=document.createElement('h3');h.textContent='Modellen arbetar …';const p=document.createElement('p');p.textContent='Väntat '+seconds(elapsed)+'. Första körningen kan även ladda modellen.';$('answer-state').append(spin,h,p);$('response-tag').className='tag';$('response-tag').textContent='Pågår';$('metric-time').textContent=seconds(elapsed);$('metric-tokens').textContent='— / —';$('metric-speed').textContent='—';$('ttft').textContent='';}
function showRun(run){
  state.last=run;$('answer-state').hidden=true;$('answer-content').hidden=false;$('answer-text').textContent=run.text || '(Modellen returnerade ingen svarstext.)';$('reasoning-output').hidden=!run.reasoning;$('reasoning-text').textContent=run.reasoning || '';
  $('metric-time').textContent=seconds(run.elapsed);$('metric-tokens').textContent=count(run.input)+' / '+count(run.output);
  const estimate=run.speed===null && run.output!==null && run.elapsed>0;$('metric-speed').textContent=run.speed!==null ? nf.format(run.speed) : estimate ? '≈ '+nf.format(run.output/run.elapsed) : '—';$('speed-caption').textContent=estimate ? 'Inkl. väntan · uppskattat' : 'API:ts generering';
  $('ttft').textContent=run.ttft!==null ? 'Första token '+seconds(run.ttft) : '';
  $('response-tag').textContent=run.finish==='length' ? 'Tokengräns nådd' : 'Klart';$('response-tag').className='tag success';
  const notes=[];if(run.finish==='length')notes.push('Svaret avslutades vid tokengränsen. Öka max utdata-token om du behöver mer.');if(run.loadTime!==null)notes.push('Modelladdning: '+seconds(run.loadTime)+'.');if(run.reasoningTokens!==null && run.reasoningTokens>0)notes.push(count(run.reasoningTokens)+' utdata-token användes till reasoning.');$('finish-note').textContent=notes.join(' ');
  $('response-meta').textContent=run.name+' · '+(run.mode==='native' ? 'Native v1' : 'OpenAI')+' · '+run.date.toLocaleTimeString('sv-SE',{hour:'2-digit',minute:'2-digit',second:'2-digit'});
  $('raw-response').textContent=JSON.stringify(run.raw,null,2);$('raw-details').hidden=false;$('raw-details').open=false;$('copy').disabled=!run.text;$('copy').textContent='⧉';$('copy').setAttribute('aria-label','Kopiera svaret');
}
function renderRuns(){
  $('runs-empty').hidden=state.runs.length>0;$('runs-table-wrap').hidden=!state.runs.length;$('runs-body').replaceChildren();
  for(const run of state.runs){const tr=document.createElement('tr');const values=[run.date.toLocaleString('sv-SE',{month:'short',day:'numeric',hour:'2-digit',minute:'2-digit'}),run.name,run.prompt,seconds(run.elapsed),count(run.input)+' / '+count(run.output),run.speed!==null ? nf.format(run.speed) : run.output!==null && run.elapsed>0 ? '≈ '+nf.format(run.output/run.elapsed) : '—'];
    values.forEach((value,index)=>{const td=document.createElement('td');if(index===1){const b=document.createElement('button');b.textContent=value;b.title='Visa svar och statistik för denna körning';b.addEventListener('click',()=>{if(run.kind==='auto'){displayAuto(run.result,run.name,true,run.key);$('auto-title').scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',block:'nearest'});}else{showRun(run);$('answer-title').scrollIntoView({behavior:matchMedia('(prefers-reduced-motion: reduce)').matches ? 'instant' : 'smooth',block:'nearest'});}});const small=document.createElement('small');small.textContent=run.kind==='auto' ? run.result.task==='quality'?'Windows · kvalitet · '+(run.result.quality?.tokenLimited?'tokengräns':run.result.quality?.comparable?'klart':run.result.status==='stopped'?'stoppat':'ofullständigt'):(run.mode==='windows'?'Windows · GPU':'REST · fast GPU-andel')+' · '+(run.result.status==='complete'?'profil vald':run.result.status==='no_winner' && run.result.results?.length && run.result.results.every(r=>r.error && !r.checks?.length)?'kunde inte testas':run.result.status==='no_winner'?'ingen profil vald':run.result.status==='stopped'?'stoppat':'fel') : (run.mode==='native' ? 'Native v1' : 'OpenAI')+' · T '+nf.format(run.temperature)+' · max '+count(run.maxTokens);td.append(b,small);const identity=document.createElement('small');identity.className='model-identity';identity.textContent=run.key || run.result?.model || '';td.append(identity);}else{td.textContent=value;if(index===2)td.title=value;}tr.append(td);});$('runs-body').append(tr);
  }
  renderQualityComparison();
}
function saveRuns(incoming){state.runs=mergeHistory(state.runs,incoming);let saved=false;try{saved=writeHistory(localStorage,state.runs);}catch{}$('history-note').textContent=saved ? 'Senaste 20 körningar sparas på denna enhet. Windows-autotester hämtas även från agenten. Token sparas inte.' : 'Historiken finns i denna flik; webbläsaren tillät inte lokal lagring. Windows-autotester sparas även hos agenten.';renderRuns();}
async function runTest(){
  if(state.busy || state.checking || !state.connected)return {status:'not_ready'};
  let body,base;const chosenMode=$('output-format').value==='job'?'openai':mode();const config={mode:chosenMode,model:$('model').value,prompt:$('prompt').value,system:$('system-prompt').value,temperature:Number($('temperature').value),maxTokens:Number($('max-tokens').value),reasoning:chosenMode==='openai'?'default':$('reasoning').value,outputFormat:$('output-format').value};
  try{body=makePayload(config);if(config.outputFormat==='job')body.response_format={type:'json_schema',json_schema:{name:'job_requirements',strict:true,schema:jobSchema}};base=endpoint();}catch(e){notice(e.message);return {status:'error',message:e.message};}
  const name=state.models.find(m=>m.id===config.model)?.name || config.model;state.busy=true;state.controller=new AbortController();let timedOut=false;const controller=state.controller;
  const timeout=setTimeout(()=>{timedOut=true;controller.abort();},600000);const started=performance.now();setAnswerLoading(0);const tick=setInterval(()=>setAnswerLoading((performance.now()-started)/1000),250);notice('');controls();
  try{
    const raw=await requestJson({base,path:paths[chosenMode].chat,body,token:$('api-token').value.trim(),signal:controller.signal,bridgeToken:bridge?.token});
    clearInterval(tick);const parsed=parseResponse(raw,chosenMode);const run={...parsed,...config,id:newId(),kind:'prompt',name,raw,date:new Date(),elapsed:(performance.now()-started)/1000};saveRuns([run]);showRun(run);status('online','Tillgängligt');return {status:'complete',text:run.text,elapsed:run.elapsed,input:run.input,output:run.output,speed:run.speed};
  }catch(e){clearInterval(tick);notice(errorText(e,timedOut));$('answer-state').hidden=false;$('answer-content').hidden=true;$('answer-state').replaceChildren();const h=document.createElement('h3');h.textContent=e.name==='AbortError' ? 'Testet avbröts' : 'Testet kunde inte slutföras';const p=document.createElement('p');p.textContent='Se meddelandet ovan. Dina tidigare körningar finns kvar.';$('answer-state').append(h,p);$('response-tag').textContent=e.name==='AbortError' ? 'Avbrutet' : 'API-fel';$('metric-time').textContent=seconds((performance.now()-started)/1000);$('response-meta').textContent='Inget slutfört svar för denna körning';if(e instanceof TypeError){state.connected=false;status('error','Ingen anslutning');}return {status:'error',message:errorText(e,timedOut)};
  }finally{clearInterval(tick);clearTimeout(timeout);state.busy=false;state.controller=null;controls();}
}
function profileReason(row,winner){
  if(row.selectionReason)return row.selectionReason;
  if(row.error)return '';
  if(Number.isFinite(row.minFreeMiB)&&row.minFreeMiB<384)return 'Bortvald: bara '+count(Math.round(row.minFreeMiB))+' MiB ledigt; minst 384 MiB krävs.';
  if(row.name===winner?.name)return 'Vald: 4/4 rätt och tillräcklig minnesmarginal.';
  if(row.stage==='probe')return 'Prestandaprov; JSON-kvaliteten har inte testats för denna profil.';
  if(row.passed===4 && winner)return 'Godkänd; valet tar hänsyn till svarstid och minnesmarginal.';
  return '';
}
function renderAuto(results,winner=null){
  $('quality-results-panel').hidden=true;$('tuning-table').hidden=false;$('tuning-explanation').hidden=false;
  $('auto-results').replaceChildren();
  for(const row of results){
    const tr=document.createElement('tr');const chosen=row.name===winner?.name;if(chosen)tr.className='winner-row';
    const name=document.createElement('td');name.textContent=row.name+(chosen?' · vald':'');const small=document.createElement('small');
    small.textContent='Batch '+(row.config.eval_batch_size ?? 'standard')+' · GPU-cache '+(row.config.offload_kv_cache_to_gpu===undefined?'standard':row.config.offload_kv_cache_to_gpu?'på':'av')+' · Flash '+(row.config.flash_attention===undefined?'standard':row.config.flash_attention?'på':'av');name.append(small);if(row.error){const error=document.createElement('small');error.className='profile-error';error.textContent=row.error;name.append(error);}const reason=profileReason(row,winner);if(reason){const note=document.createElement('small');note.textContent=reason;name.append(note);}tr.append(name);
    const checks=row.checks || [],formats=checks.filter(c=>c.strictJson===true).length,contents=checks.filter(c=>c.contentCorrect===true).length;
    const approximate=median(checks.filter(c=>Number.isFinite(c.output)&&c.elapsed>0).map(c=>c.output/c.elapsed));
    const speed=Number.isFinite(row.speed)?nf.format(row.speed):approximate!==null?'≈ '+nf.format(approximate):'—';
    const probe=row.probe?.speed;
    for(const value of [count(row.config.context_length),row.error?'Profilfel':row.stage==='probe'?'Prestandaprov':!checks.length && Number.isFinite(row.minFreeMiB) && row.minFreeMiB<384?'Avbrutet · minne':row.passed+'/4',checks.length?formats+'/'+checks.length:'Ej kört',checks.length?contents+'/'+checks.length:'Ej kört',seconds(row.elapsed),speed,Number.isFinite(probe)?(row.probe.approximate?'≈ ':'')+nf.format(probe):'—',row.minFreeMiB===null || row.minFreeMiB===undefined?'Ej mätt':count(Math.round(row.minFreeMiB))+' MiB']){const td=document.createElement('td');td.textContent=value;tr.append(td);}
    if(row.error)tr.title=row.error;$('auto-results').append(tr);
  }
  $('auto-raw').textContent=JSON.stringify(results.map(r=>({modelKey:state.autoModelInfo?.key,modelFile:state.autoModelInfo?.file,quantization:state.autoModelInfo?.quantization,profile:r.name,stage:r.stage,config:r.config,effectiveConfig:r.effectiveConfig,minFreeMiB:r.minFreeMiB,peakUsedMiB:r.peakUsedMiB,selectionReason:profileReason(r,winner),probe:r.probe,error:r.error,checks:(r.checks || []).map(c=>({test:c.name,passed:c.passed,strictJson:c.strictJson,contentCorrect:c.contentCorrect,issues:c.issues,response:c.text,seconds:c.elapsed,inputTokens:c.input,outputTokens:c.output,reasoningTokens:c.reasoningTokens,reasoningCharacters:c.reasoningCharacters,finishReason:c.finishReason}))})),null,2);
}
function renderQuality(result){
  result=normalizeQualityResult(result);
  $('quality-results-panel').hidden=false;$('tuning-table').hidden=true;$('tuning-explanation').hidden=true;
  $('quality-results').replaceChildren();
  for(const row of result.results || []){
    const tr=document.createElement('tr'),td=document.createElement('td'),b=document.createElement('button');b.className='quiet';b.textContent=row.name;
    b.addEventListener('click',()=>{$('quality-detail-values').textContent=JSON.stringify({uppgift:row.name,omgång:row.repeat,poäng:row.score,poängtyp:row.scoreKind,kategorier:row.categoryScores,manuellGranskningKvar:row.manualReviewCount,innebörd:row.semanticApproval,kritiskaFel:row.criticalFailures,svar:row.text,fel:row.error,slutorsak:row.finishReason,reasoningTokens:row.reasoningTokens,diagnostik:row.diagnostics,kontroller:row.checks},null,2);$('quality-detail').open=true;});td.append(b);tr.append(td);
    for(const value of [row.repeat,row.diagnostics?.status?.startsWith('context_')?'Kontextgräns':row.tokenLimited?'Tokengräns':row.error?'Tekniskt fel':nf.format(row.score)+(row.scoreKind==='automated_only'?' · automatisk':''),row.criticalFailures ?? '—',row.error?'Ej bedömt':row.strictJson?'Ja':'Nej',seconds(row.elapsed),count(row.input)+' / '+count(row.output)]){const cell=document.createElement('td');cell.textContent=String(value);tr.append(cell);}
    if(row.error)tr.title=row.error;$('quality-results').append(tr);
  }
  $('auto-raw').textContent=JSON.stringify(result,null,2);
}
function renderQualityComparison(){
  const group=qualityComparison(state.runs,state.qualityHash);$('quality-comparison').hidden=!group.reference;$('quality-comparison-body').replaceChildren();if(!group.reference)return;
  const ref=group.reference;
  $('quality-comparison-info').textContent=ref.suite.name+' · '+ref.suite.hash.slice(0,12)+' · temperatur '+ref.temperature+' · max '+ref.maxTokens+' utdata-token · reasoning '+ref.reasoning+'. '+group.excluded+' modellresultat uteslutna för ofullständig eller tekniskt avbruten körning. Granska de fria motiveringarna innan du väljer modell.';
  if(ref.gradingVersion===2)$('quality-comparison-info').textContent+=' Facit v2: poängen gäller automatiska kontroller; fri text kräver manuell granskning.';
  for(const run of group.rows){const q=run.result.quality,tr=document.createElement('tr'),td=document.createElement('td'),b=document.createElement('button');b.textContent=run.name;b.addEventListener('click',()=>displayAuto(run.result,run.name,true,run.key));const identity=document.createElement('small');identity.className='model-identity';identity.textContent=run.key || run.result.model || '';td.append(b,identity);tr.append(td);for(const value of [nf.format(q.score),q.criticalFailures,q.jsonPassed+'/'+q.total,seconds(q.elapsed),count(run.result.selectedConfig?.contextLength),run.result.minFreeMiB==null?'Ej mätt':count(Math.round(run.result.minFreeMiB))+' MiB']){const cell=document.createElement('td');cell.textContent=String(value);tr.append(cell);}$('quality-comparison-body').append(tr);}
}
function displayQuality(result,name,historical){
  result=normalizeQualityResult(result);
  renderQuality(result);const q=result.quality;
  $('auto-progress').textContent=(historical?'Sparat kvalitetstest · ':'Kvalitetstest · ')+name;
  $('auto-progress-bar').max=q?.total || result.total || 1;$('auto-progress-bar').value=q?.attempted ?? q?.completed ?? 0;
  $('auto-outcome').textContent=q?.comparable?nf.format(q.score)+'/100 enligt facit · '+q.criticalFailures+' kritiska fel · ren JSON '+q.jsonPassed+'/'+q.total+'. Median '+seconds(q.elapsed)+'. Granska kravtäckning och motiveringar innan du väljer modell. '+(historical?'Visning av historik ändrar inga inställningar.':'Den sparade GPU-profilen är laddad.'):(result.message || 'Testet kunde inte slutföras.')+' Resultatet jämförs inte med fullständiga körningar.'+(q?.tokenLimited?' Avbrutna svar är inte facitfel.':' Poängen från redan körda uppgifter är preliminär.');
  if(result.limitMessage && result.limitMessage!==result.message)$('auto-outcome').textContent+=' '+result.limitMessage;
  if(result.restoration==='restored')$('auto-outcome').textContent+=' Tidigare inställningar återställdes.';
  if(result.restoration==='unloaded')$('auto-outcome').textContent+=' Testmodellen laddades ur igen.';
  if(result.restoration==='failed')$('auto-outcome').textContent+=' Återställningen misslyckades; kontrollera modellen i LM Studio.';
  if(result.historyError)$('auto-outcome').textContent+=' '+result.historyError;
  if(q?.scoreKind==='automated_only')$('auto-outcome').textContent='Automatiska kontroller: '+$('auto-outcome').textContent+' '+(q.manualReviewPending?q.manualReviewCount+' manuella kontroller återstår. Innebörden är inte godkänd.':'Innebörden har inte granskats manuellt.');
  $('auto-summary').textContent=(result.suite?.name || 'Kvalitetstest')+' · sparad GPU-profil · JSON-schema · temperatur 0 · max '+(result.maxTokens || '—')+' utdata-token · '+(result.reasoning==='off'?'reasoning av (reasoning_effort: none)':'reasoning följer modellens standard')+'. Samma tokenbudget inkluderar eventuell reasoning. Detta prövar dina arbetsuppgifter; det är ingen allmän intelligensmätning.';
  if(q?.categoryScores)$('auto-summary').textContent+=' '+Object.entries(q.categoryScores).map(([key,value])=>({format:'JSON/schema och exakta fält',facts:'Faktastöd och kravtäckning',timeAndRules:'Tidsberäkningar och bedömningsregler'}[key])+': '+(value.score===null?'ingen automatisk poäng':nf.format(value.score)+'/100')+' · '+value.manualPending+' manuella').join('; ')+'.';
  $('auto-settings').hidden=!result.selectedConfig;
  if(result.selectedConfig)$('auto-settings-values').textContent=JSON.stringify({model:result.instanceId || result.model,workingProfile:result.workingProfile,loadConfig:result.selectedConfig,protocol:result.protocol,generation:result.generation || {temperature:result.temperature,maxTokens:result.maxTokens,seed:result.seed,reasoning:result.reasoning,outputMode:result.outputMode},note:'Inställningarna användes i kvalitetstestet. recommendations.json och recommended.json ändrades inte.'},null,2);
  if(result.suite?.hash)state.qualityHash=result.suite.hash;
  renderQualityComparison();
}
function displayAuto(result,name,historical=false,key=null){
  showModelIdentity(result,key);
  $('auto-panel').hidden=false;$('auto-outcome').hidden=false;
  renderQueue(result.queue);
  $('auto-progress-bar').max=result.results?.length || 4;$('auto-progress-bar').value=result.results?.length || 0;
  $('auto-progress').textContent=(historical?'Sparat autotest · ':'Autotest · ')+name;
  const gpu=result.gpu;$('auto-gpu').hidden=!gpu;if(gpu)$('auto-gpu').textContent=gpu.name+' · totalt '+count(Math.round(gpu.totalMiB))+' MiB VRAM · GPU-information från Windows.';
  if(result.task==='quality'){displayQuality(result,name,historical);return;}
  renderAuto(result.results || [],result.winner);
  $('auto-settings').hidden=result.status!=='complete';
  if(result.status==='complete'){
    const w=result.winner,unsafe=(result.results || []).filter(r=>Number.isFinite(r.minFreeMiB)&&r.minFreeMiB<384);
    const reason=result.selectionReason || '4/4 rätt och minst 384 MiB ledigt krävs när VRAM mäts. '+(unsafe.length?unsafe.map(r=>r.name+' hade bara '+count(Math.round(r.minFreeMiB))+' MiB ledigt.').join(' '):'Vid svarstider inom 10 % prioriteras nuvarande profil, sedan minnesmarginal.');
    $('auto-outcome').textContent=(historical?'Valdes vid testet: ':'Vald och laddad: ')+w.name+'. '+count(w.config.context_length)+' kontext-token. Fyra av fyra test klarades; svarstidens median var '+seconds(w.elapsed)+'. '+reason+' '+(historical?'Visning av historik ändrar inga inställningar.':'Profilen gäller tills modellen laddas om.')+(result.reportError?' '+result.reportError:result.windows?' Rekommendationen sparades på Windows.':'')+(result.historyError?' '+result.historyError:'');
    $('auto-settings-values').textContent=JSON.stringify({model:result.instanceId || result.model || name,loadConfig:result.selectedConfig || w.effectiveConfig || w.config,generation:{temperature:result.temperature ?? 0,maxTokens:result.maxTokens || 1024,seed:result.outputMode==='schema'?42:undefined,reasoning:result.reasoning || 'default',outputMode:result.outputMode || 'prompt'}},null,2);
    if(!historical){$('temperature').value=String(result.temperature ?? 0);$('temp-value').textContent=nf.format(result.temperature ?? 0);$('max-tokens').value=String(result.maxTokens || 1024);$('reasoning').value=result.reasoning || 'default';}
  }else{
    const restore=typeof result.restoration==='string'?{status:result.restoration}:result.restoration;
    const restored=restore?.status==='restored'?' Tidigare inställningar återställdes.':restore?.status==='unloaded'?' Modellen var inte laddad före testet och har urladdats igen.':restore?.status==='unchanged'?' Modellens inställningar ändrades inte.':restore?.message?' '+restore.message:'';
    const rows=result.results || [],memoryRejected=rows.some(r=>r.passed===4 && Number.isFinite(r.minFreeMiB) && r.minFreeMiB<384),notRun=rows.length>0 && rows.every(r=>r.error && !(r.checks || []).length);
    $('auto-outcome').textContent=(notRun?'Autotestet kunde inte köras. Inga JSON-test genomfördes, så detta säger inget om modellens kvalitet. Fel: '+rows[0].error:result.status==='no_winner'?'Ingen profil valdes. '+(memoryRejected?'Minst en profil klarade 4/4 JSON-test, men hade för lite ledigt GPU-minne. Ingen provad profil klarade båda kraven.':result.selectionReason || 'Se kolumnerna Ren JSON och Rätt innehåll, minnesmarginalen och testernas fel innan du byter modell.'):result.message || 'Testet stoppades.')+restored+(result.historyError?' '+result.historyError:'');
  }
  $('auto-summary').textContent=(result.windows?'Windows · GPU-andel via SDK':'REST · GPU-lager ändrades inte')+' · '+(result.outputMode==='schema'?'JSON-schema via OpenAI-endpointen':'Promptstyrd JSON via native API')+' · temperatur 0 · testversion '+(result.benchmarkVersion || 1)+(result.searchVersion?' · adaptiv GPU-sökning '+result.searchVersion:'')+'. Samma testläge krävs för jämförelse mellan modeller.'+(result.searchStopReason?' '+result.searchStopReason:'')+(result.cacheNote?' '+result.cacheNote:'')+(result.fallbackReason?' '+result.fallbackReason:'');
}
async function autoOptimize(){
  if(state.busy || state.checking || !state.connected || mode()!=='native')return {status:'not_ready'};
  const selected=state.models.find(m=>m.id===$('model').value);if(!selected?.native)return {status:'not_ready'};
  const engine=$('auto-engine').value,quality=$('auto-task').value==='quality',outputMode=quality?'schema':$('auto-output').value;
  const queueModels=$('auto-scope').value==='queue'?state.models.filter(m=>state.queueSelected.has(m.key)).map(m=>m.key):null;
  if(queueModels && !state.windowsAgent?.modelQueue && state.windowsAgent?.job?.finished!==false){notice('Modellkö kräver Windows-agent v2.2.');return {status:'not_ready'};}
  if(engine==='windows' && !(state.windowsAgent?.version>=2.1)){notice('Anslut Windows-agent v2.1 på port 8765 innan GPU-testet.');return {status:'not_ready'};}
  if(quality && state.windowsAgent?.job?.finished!==false && (!state.windowsAgent?.qualityBench || !state.qualitySuite || engine!=='windows')){notice('Kvalitetstest kräver Windows-agent v2.3 och en vald testfil.');return {status:'not_ready'};}
  if(quality && $('quality-reasoning').value==='off' && !state.windowsAgent?.qualityReasoning){notice('Starta om den uppdaterade Windows-agenten och kontrollera API för reasoning av.');return {status:'not_ready'};}
  if(quality && $('quality-profile').value && (queueModels || !selectedWorkingProfile())){notice('Den valda arbetsprofilen kräver en modell och en tillgänglig profil. Ingen originalprofil används som ersättning.');return {status:'not_ready'};}
  if(quality && state.qualitySuite?.gradingVersion===2 && !state.windowsAgent?.qualityGradingVersions?.includes(2)){notice('Starta om den uppdaterade agenten och kontrollera API för facit v2. Inget modelltest startades.');return {status:'not_ready'};}
  let base;try{base=endpoint();}catch(e){notice(e.message);return {status:'error'};}
  showModelIdentity({modelInfo:{key:selected.key,file:selected.native.selected_variant || selected.key,quantization:selected.quantization}},selected.key);
  state.autoBusy=true;state.autoStop=false;state.busy=true;$('auto-panel').hidden=false;$('auto-gpu').hidden=true;$('auto-outcome').hidden=true;$('auto-settings').hidden=true;$('auto-progress-bar').value=0;$('auto-progress').textContent='Hämtar aktuella modellinställningar …';renderAuto([]);notice('');controls();
  const token=$('api-token').value.trim(),recordId=newId();
  const api=async(path,body)=>{const controller=new AbortController();const timer=setTimeout(()=>controller.abort(),path.includes('/models') && !body?12000:600000);try{return await requestJson({base,path,body,token,signal:controller.signal,bridgeToken:bridge?.token});}finally{clearTimeout(timer);}};
  let result;
  try{
    const inventory=await api('/api/v1/models');const model=inventory.models?.find(m=>m.key===selected.key);
    if(!model)throw new Error('Vald modell finns inte längre på servern. Hämta modellistan igen.');
    if(engine==='windows' && !(inventory.windows_agent?.version>=2.1))throw new Error('Denna server bekräftade inte Windows-agent v2.1. Ingen modell ändrades.');
    result=engine==='windows' ? await windowsOptimize(api,selected.key,Number($('auto-context').value),outputMode,queueModels,quality?qualitySuiteForRun():null,quality?$('quality-reasoning').value:'default',quality?$('quality-profile').value || null:null) : await optimizeModel({model,context:Number($('auto-context').value),outputMode,api,shouldStop:()=>state.autoStop,onProgress:p=>{if(!state.autoStop)$('auto-progress').textContent=p.message;if(p.total)$('auto-progress-bar').max=p.total;$('auto-progress-bar').value=p.results.length;renderAuto(p.results);}});
    const resultKey=result.model || selected.key,resultName=state.models.find(m=>m.key===resultKey)?.name || selected.name;
    displayAuto(result,resultName,false,resultKey);
    saveRuns([autoRecord({id:result.windows?'windows-'+result.id:recordId,name:resultName,key:resultKey,result,date:result.date || new Date()})]);
    return {status:result.status,profile:result.winner?.name || null};
  }catch(e){result={status:'error',message:errorText(e),results:[],task:quality?'quality':'tune',outputMode,benchmarkVersion:2,windows:engine==='windows'};displayAuto(result,selected.name,false,selected.key);saveRuns([autoRecord({id:recordId,name:selected.name,key:selected.key,result})]);notice(errorText(e));return {status:'error',message:e.message};}
  finally{
    state.autoBusy=false;state.busy=false;controls();
    const selectedKey=selected.key;await checkApi();const updated=state.models.find(m=>m.key===selectedKey);if(updated){$('model').value=updated.id;modelInfo();}
  }
}
function normalizeWindowsRow(row){const c=row.config || {};return {...row,config:{context_length:c.contextLength,eval_batch_size:c.evalBatchSize,flash_attention:c.flashAttention,offload_kv_cache_to_gpu:c.offloadKVCacheToGpu,...(typeof c.gpu?.ratio==='number'?{gpuRatio:c.gpu.ratio}:{})}};}
function normalizeWindowsJob(job){const rows=job.task==='quality'?(job.results || []):(job.results || []).map(normalizeWindowsRow);return normalizeQualityResult({...job,windows:true,results:rows,winner:job.winner?rows.find(r=>r.name===job.winner.name):null});}
async function windowsOptimize(api,key,context,outputMode,queueModels=null,suite=null,reasoning='default',workingProfileId=null){
  let job=await api('/agent/job');
  if(job.status==='idle' || job.finished){await api('/agent/optimize',{...(queueModels?{models:queueModels}:{model:key}),context,outputMode,...(suite?{task:'quality',suite,reasoning,...(workingProfileId?{workingProfileId}:{})}:{})});job=await api('/agent/job');}
  const jobId=job.id,queueId=job.queue?.id;if(!jobId)throw new Error('Windows-agenten bekräftade inte testet.');
  $('auto-progress').textContent='Testet körs på Windows …';
  let failures=0;
  while(true){
    if(queueId?job.queue?.id!==queueId:job.id!==jobId)throw new Error('Agentens test-ID ändrades. Kontrollera det pågående testet i Windows.');
    renderQueue(job.queue);showModelIdentity(job);
    const rows=job.task==='quality'?(job.results || []):(job.results || []).map(normalizeWindowsRow);$('auto-progress-bar').max=job.total || 4;$('auto-progress-bar').value=job.completed ?? rows.length;$('auto-progress').textContent=job.message;if(job.task==='quality')renderQuality(job);else renderAuto(rows);
    if(job.gpu){$('auto-gpu').hidden=false;$('auto-gpu').textContent=job.gpu.name+' · '+count(Math.round(job.gpu.usedMiB))+' / '+count(Math.round(job.gpu.totalMiB))+' MiB VRAM används · mätt på Windows.';}
    if(job.finished)return normalizeWindowsJob(job);
    await new Promise(resolve=>setTimeout(resolve,1500));
    try{job=await api('/agent/job');failures=0;}catch(e){if(++failures>=3)throw new Error('Panelen tappade kontakten med Windows-agenten. Testet kan fortfarande köras lokalt. Anslut igen och välj Visa pågående autotest.');$('auto-progress').textContent='Försöker återansluta till Windows-agenten …';}
  }
}
$('auto-start').addEventListener('click',autoOptimize);
$('auto-task').addEventListener('change',controls);
function qualitySuiteForRun(){
  if(!state.qualitySuite)return null;
  return $('quality-budget').value==='file'?state.qualitySuite:{...state.qualitySuite,maxTokens:Number($('quality-budget').value)};
}
function qualityFileInfo(){
  const suite=qualitySuiteForRun();if(!suite)return;
  $('quality-file-info').textContent=suite.name+' · '+suite.cases.length+' uppgifter × '+(suite.repeats || 2)+' omgångar · max '+(suite.maxTokens || 2048)+' utdata-token inklusive reasoning. Sparade GPU-inställningar används. Facit valideras också av Windows-agenten.';
  if(suite.gradingVersion===2)$('quality-file-info').textContent+=' Facit v2 skiljer tre kategorier. Fria motiveringar granskas manuellt utan nyckelordspoäng.';
}
$('quality-budget').addEventListener('change',()=>{state.qualityHash=null;qualityFileInfo();renderQualityComparison();});
$('quality-file').addEventListener('change',async()=>{
  state.qualitySuite=null;state.qualityHash=null;
  try{const file=$('quality-file').files?.[0];if(!file){$('quality-file-info').textContent='Välj en kvalitetstestfil (.json).';controls();return;}
    if(file.size>500000)throw new Error('Testfilen är för stor.');
    const text=await file.text();if(text.length>200000)throw new Error('Testfilen är för stor.');const suite=JSON.parse(text);
    if(suite.format!=='ai-kontroll-quality-v1' || !Array.isArray(suite.cases) || !suite.cases.length || suite.cases.length>20 || typeof suite.name!=='string')throw new Error('Välj en testfil i formatet ai-kontroll-quality-v1.');
    state.qualitySuite=suite;qualityFileInfo();
  }catch(e){$('quality-file-info').textContent='Kunde inte läsa testfilen: '+e.message;}
  controls();renderQualityComparison();
});
$('auto-engine').addEventListener('change',controls);
$('quality-profile').addEventListener('change',()=>{
  const key=state.models.find(m=>m.id===$('model').value)?.key;if(key)state.workingSelections[key]=$('quality-profile').value;
  const profile=selectedWorkingProfile();if(profile?.generation?.reasoning)$('quality-reasoning').value=profile.generation.reasoning;
  if(profile?.generation?.maxTokens)$('quality-budget').value=String(profile.generation.maxTokens);
  renderWorkingProfiles();qualityFileInfo();controls();
});
$('auto-scope').addEventListener('change',controls);
$('queue-all').addEventListener('click',()=>{state.queueSelected=new Set(state.queueInputs.map(input=>input.value).slice(0,20));for(const input of state.queueInputs)input.checked=state.queueSelected.has(input.value);controls();});
$('queue-none').addEventListener('click',()=>{state.queueSelected.clear();for(const input of state.queueInputs)input.checked=false;controls();});
$('output-format').addEventListener('change',controls);
$('agent-connect').addEventListener('click',()=>{
  if(!bridge){
    try{
      const address=new URL(baseUrl($('base-url').value));
      if(address.port==='1234')address.port='8765';
      $('base-url').value=address.origin;
    }catch(error){notice(errorText(error));return;}
  }
  $('api-mode').value='native';invalidate();$('help').showModal();
});
$('history-export').addEventListener('click',async()=>{
  if(!state.windowsAgent?.reportExport || state.exportBusy)return;
  state.exportBusy=true;controls();
  try{
    const report=await requestJson({base:endpoint(),path:'/agent/export',body:{suite:qualitySuiteForRun()},token:$('api-token').value.trim(),bridgeToken:bridge?.token});
    if(report.format!=='ai-kontroll-report-v1' || !Array.isArray(report.runs))throw new Error('Oväntat rapportformat.');
    const url=URL.createObjectURL(new Blob([JSON.stringify(report,null,2)],{type:'application/json;charset=utf-8'}));
    const link=document.createElement('a');link.href=url;link.download='ai-kontroll-report-'+new Date().toISOString().slice(0,10)+'.json';
    document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
    notice('Exporterade '+report.runs.length+' körningar.'+(report.warnings?.length?' '+report.warnings.join(' '):''),true);
  }catch(error){notice('Exporten misslyckades: '+errorText(error));}
  finally{state.exportBusy=false;controls();}
});
$('history-clear').addEventListener('click',()=>{state.runs=[];try{localStorage.removeItem('ai-control-history-v2');}catch{}renderRuns();$('history-note').textContent='Listan på denna enhet är rensad. Windows-historiken finns kvar på agenten och hämtas vid nästa API-kontroll.';});
$('auto-stop').addEventListener('click',async()=>{state.autoStop=true;if(state.windowsAgent){try{await requestJson({base:endpoint(),path:'/agent/stop',body:{},token:$('api-token').value.trim(),bridgeToken:bridge?.token});}catch(e){notice(errorText(e));state.autoStop=false;controls();return;}}$('auto-progress').textContent='Stopp begärt. Väntar på pågående anrop och återställer sedan tidigare API-inställningar …';controls();});
window.addEventListener('beforeunload',event=>{if(state.autoBusy && !state.windowsAgent){event.preventDefault();event.returnValue='';}});
const presets={quick:{system:'Svara kort och tydligt på svenska.',prompt:'Svara med en mening: vad är skillnaden mellan ett API och en språkmodell?'},job:{system:'Svara endast med giltig JSON. Bedöm bara information som finns i underlaget. Hitta inte på erfarenheter. Använd fälten summary, requirements (krav, status, support) och questions. Status ska vara uppfyllt, okänt eller ej uppfyllt.',prompt:'Fiktivt exempel: en utvecklare bygger C#-tjänster och underhåller projektets byggpipeline. Annons: vi söker en teknisk testare med erfarenhet av automatiserade tester, C# och CI/CD. Bedöm kraven. Markera automatiserade tester som okänt om underlaget inte styrker det.'},code:{system:'Svara på svenska. Ge ett kort C#-exempel och förklara eventuella begränsningar.',prompt:'Visa en liten async-metod i C# som anropar ett lokalt HTTP-API med HttpClient, CancellationToken och hantering av felstatus. Återanvänd HttpClient.'}};
const jobSchema={type:'object',properties:{summary:{type:'string'},requirements:{type:'array',items:{type:'object',properties:{krav:{type:'string'},status:{type:'string',enum:['uppfyllt','okänt','ej uppfyllt']},support:{type:'string'}},required:['krav','status','support'],additionalProperties:false}},questions:{type:'array',items:{type:'string'}}},required:['summary','requirements','questions'],additionalProperties:false};
function chars(){$('char-count').textContent=count($('prompt').value.length)+' tecken';}
$('check').addEventListener('click',checkApi);$('prompt-form').addEventListener('submit',e=>{e.preventDefault();runTest();});$('cancel').addEventListener('click',()=>state.controller?.abort());$('model').addEventListener('change',modelInfo);$('base-url').addEventListener('input',invalidate);$('api-mode').addEventListener('change',invalidate);$('api-token').addEventListener('input',invalidate);$('temperature').addEventListener('input',()=>{$('temp-value').textContent=nf.format(Number($('temperature').value));});$('prompt').addEventListener('input',()=>{$('preset').value='custom';chars();});$('preset').addEventListener('change',()=>{const p=presets[$('preset').value];if(p){$('system-prompt').value=p.system;$('prompt').value=p.prompt;$('output-format').value=$('preset').value==='job'?'job':'text';chars();controls();}});$('help-open').addEventListener('click',()=> $('help').showModal());$('help-close').addEventListener('click',()=> $('help').close());$('help').addEventListener('click',e=>{if(e.target===$('help')){const r=$('help').getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)$('help').close();}});
$('copy').addEventListener('click',async()=>{try{await navigator.clipboard.writeText(state.last?.text || '');$('copy').textContent='✓';$('copy').setAttribute('aria-label','Svaret kopierat');}catch{notice('Kopiering blockerades av webbläsaren. Markera och kopiera texten i svaret.',true);}});
document.addEventListener('keydown',e=>{if((e.metaKey || e.ctrlKey) && e.key==='Enter' && !$('help').open && !state.busy){e.preventDefault();$('prompt-form').requestSubmit();}});
if(document.modelContext?.registerTool){const lifecycle=new AbortController();const tools=[{name:'check_local_api',title:'Kontrollera lokalt API',description:'Kontrollera tillgänglighet och uppdatera modellistan för den valda lokala servern. Inget test skickas.',inputSchema:{type:'object',properties:{},additionalProperties:false},annotations:{readOnlyHint:true},execute:async input=>{if(!input || Object.keys(input).length)throw new Error('Inga argument förväntas.');return checkApi();}},{name:'run_selected_prompt',title:'Kör vald testprompt',description:'Skicka prompten och inställningarna som visas i kontrollpanelen till det lokala API:t. Visa svaret och uppdatera körningslistan.',inputSchema:{type:'object',properties:{},additionalProperties:false},annotations:{readOnlyHint:false,untrustedContentHint:true},execute:async input=>{if(!input || Object.keys(input).length)throw new Error('Inga argument förväntas.');return runTest();}}];for(const tool of tools){try{Promise.resolve(document.modelContext.registerTool(tool,{signal:lifecycle.signal})).catch(()=>{});}catch{}}addEventListener('pagehide',()=>lifecycle.abort(),{once:true});}
chars();renderRuns();controls();
if(bridge?.windows && bridge.token)setTimeout(checkApi,0);

