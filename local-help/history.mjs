export const historyKey='ai-control-history-v2';
export function responseDiagnostics(row,context,budget){
  const number=v=>Number.isFinite(v)&&v>=0?v:null;
  const input=number(row.input),output=number(row.output);
  context=number(context);budget=number(budget);
  const used=input!==null && output!==null?input+output:null;
  const limited=row.tokenLimited || row.finishReason==='length',contextHit=used!==null && context!==null && used>=context,budgetHit=output!==null && budget!==null && output>=budget;
  return {status:limited?(contextHit && budgetHit?'context_and_output_limit':contextHit?'context_limit':budgetHit?'output_limit':'length_unknown'):row.error?'technical_error':!row.text?'empty_answer':'answer_received',contextLength:context,requestedMaxTokens:budget,inputPlusOutputTokens:used,availableOutputTokens:context!==null && input!==null?Math.max(0,context-input):null,reasoningOnly:!!(limited && !row.text && Number.isFinite(row.reasoningTokens) && row.reasoningTokens===output)};
}
export function normalizeQualityResult(result){
  if(result?.task!=='quality')return result;
  const original=result.results || [],limited=original.filter(r=>r.tokenLimited || r.finishReason==='length');
  if(!limited.length)return result;
  const budget=result.maxTokens || result.suite?.maxTokens || 'vald budget';
  const rows=original.map(r=>{
    const diagnostics=responseDiagnostics(r,result.selectedConfig?.contextLength,result.maxTokens || result.suite?.maxTokens);
    if(!r.tokenLimited && r.finishReason!=='length')return {...r,diagnostics};
    const error=diagnostics.status.startsWith('context_')?'Kontextgränsen nåddes enligt tokenstatistiken: '+r.input+' in + '+r.output+' ut = '+diagnostics.inputPlusOutputTokens+' token. Kontext: '+diagnostics.contextLength+'. En högre utdata-budget ensam hjälper inte. Uppgiften poängsätts inte.':r.tokenLimited && r.error?r.error:'Längdgränsen nåddes innan svaret avslutades (vald utdata-budget '+budget+').'+(Number.isFinite(r.reasoningTokens)?' '+r.reasoningTokens+' token användes till reasoning.':'')+' Uppgiften poängsätts inte.';
    return {...r,diagnostics,tokenLimited:true,error,score:null,criticalFailures:null,strictJson:false,checks:[]};
  });
  const graded=rows.filter(r=>!r.error && Number.isFinite(r.score));
  const contextLimited=rows.filter(r=>r.diagnostics.status.startsWith('context_')).length;
  const limitMessage=limited.length+' uppgifter avbröts av en längdgräns. Ingen sammanlagd kvalitetspoäng ges. '+(contextLimited?contextLimited+' svar fyllde den sparade kontexten enligt tokenstatistiken. En högre utdata-budget ensam hjälper inte.':'Kontrollera både utdata-budget och sparad kontext före omkörning.');
  return {...result,status:result.status==='complete'?'error':result.status,message:result.status==='complete' || !result.message?limitMessage:result.message,limitMessage,results:rows,quality:{...result.quality,score:null,comparable:false,tokenLimited:limited.length,attempted:rows.length,completed:graded.length,criticalFailures:graded.reduce((n,r)=>n+(r.criticalFailures || 0),0),jsonPassed:graded.filter(r=>r.strictJson).length}};
}
export function mergeHistory(current,incoming){
  const byId=new Map();
  for(const r of [...current,...incoming])if(r?.id && (r.kind==='auto'||r.kind==='prompt') && Number.isFinite(new Date(r.date).getTime())){const result=normalizeQualityResult(r.result);byId.set(r.id,{...r,date:new Date(r.date),...(result?{result}:{}),...(result?.quality?.tokenLimited?{prompt:'Kvalitet · tokengräns · ej poängsatt'}:{})});}
  return [...byId.values()].sort((a,b)=>b.date-a.date).slice(0,20);
}
export function readHistory(storage){try{const rows=JSON.parse(storage.getItem(historyKey)||'[]');return Array.isArray(rows)?mergeHistory([],rows):[];}catch{return [];}}
export function writeHistory(storage,rows){try{storage.setItem(historyKey,JSON.stringify(rows));return true;}catch{return false;}}
export function autoRecord({id,name,key,result,date=new Date()}){
  result=normalizeQualityResult(result);
  const rows=result.results || [],best=result.winner || rows.filter(r=>Number.isFinite(r.elapsed)).sort((a,b)=>b.passed-a.passed||a.elapsed-b.elapsed)[0];
  const med=values=>{const n=values.filter(Number.isFinite).sort((a,b)=>a-b);return n.length?(n[Math.floor((n.length-1)/2)]+n[Math.floor(n.length/2)])/2:null;};
  if(result.task==='quality')return {id,kind:'auto',name,key,date,mode:'windows',prompt:(result.quality?.scoreKind==='automated_only'?'Kvalitet · automatiska kontroller · ':'Kvalitet · ')+(result.quality?.tokenLimited?'tokengräns · ej poängsatt':result.quality?.comparable?result.quality.score+'/100 · '+result.quality.criticalFailures+' kritiska fel':'ofullständigt'),elapsed:result.quality?.elapsed ?? null,speed:result.quality?.speed ?? null,input:med(rows.map(c=>c.input)),output:med(rows.map(c=>c.output)),result};
  return {id,kind:'auto',name,key,date,mode:result.windows?'windows':'native',prompt:'Autotest · '+(result.outputMode==='schema'?'JSON-schema':'promptstyrd JSON')+' · '+(best?best.passed+'/4':'avbrutet'),elapsed:best?.elapsed ?? null,speed:best?.speed ?? null,input:med((best?.checks || []).map(c=>c.input)),output:med((best?.checks || []).map(c=>c.output)),result};
}
export function qualityComparison(runs,hash=null){
  const candidates=runs.map(r=>({...r,result:normalizeQualityResult(r.result)})).filter(r=>r.result?.task==='quality' && r.result.suite?.hash && (!hash || r.result.suite.hash===hash)).sort((a,b)=>new Date(b.date)-new Date(a.date));
  const signature=r=>JSON.stringify([r.suite.hash,r.protocol,r.temperature,r.maxTokens,r.seed,r.reasoning]);
  const latest=candidates[0];if(!latest)return {reference:null,rows:[],excluded:0};
  const group=candidates.filter(r=>signature(r.result)===signature(latest.result)),models=new Map();
  for(const run of group)if(!models.has(run.key))models.set(run.key,run);
  const all=[...models.values()],rows=all.filter(r=>r.result.status==='complete' && r.result.quality?.comparable);
  rows.sort((a,b)=>Number(a.result.quality.criticalFailures>0)-Number(b.result.quality.criticalFailures>0)||b.result.quality.score-a.result.quality.score||(a.result.quality.elapsed ?? Infinity)-(b.result.quality.elapsed ?? Infinity));
  return {reference:latest.result,rows,excluded:all.length-rows.length};
}

