import test from 'node:test';import assert from 'node:assert/strict';
import {readHistory,writeHistory,mergeHistory,autoRecord,qualityComparison,normalizeQualityResult} from '../dist/history.mjs';
test('Autotests with no winner survive refresh, with model and diagnostics',()=>{
 let value;const storage={getItem:()=>value,setItem:(k,v)=>value=v};
 const result={status:'no_winner',outputMode:'schema',results:[{name:'GPU 30 %',passed:0,elapsed:4.5,speed:11.3,checks:[{strictJson:false,contentCorrect:true,issues:['Kodblock'],text:'```json\n{}\n```'}]}]};
 const record=autoRecord({id:'test',name:'Qwen3-8B',key:'qwen3-8b',result});assert.equal(writeHistory(storage,[record]),true);
 const rows=readHistory(storage);assert.equal(rows.length,1);assert.equal(rows[0].name,'Qwen3-8B');assert.equal(rows[0].result.status,'no_winner');assert.ok(rows[0].date instanceof Date);assert.equal(rows[0].result.results[0].checks[0].contentCorrect,true);
});
test('Quality history groups by file and protocol, excludes incomplete latest runs, and prioritizes no critical errors',()=>{
 const make=(key,date,score,criticalFailures=0,comparable=true,hash='same',maxTokens=2048)=>autoRecord({id:key+date,name:key,key,date,result:{task:'quality',windows:true,status:comparable?'complete':'error',suite:{hash,name:'Test'},protocol:'v1',temperature:0,maxTokens,seed:42,reasoning:'default',quality:{score,criticalFailures,comparable,elapsed:score,jsonPassed:18,total:18},results:[{input:100,output:200}]}});
 const runs=[make('small','2026-10-09T12:05Z',94),make('large','2026-10-09T12:04Z',100,1),make('aborted','2026-10-09T12:03Z',100,0,false),make('aborted','2026-10-09T12:02Z',100),make('otherfile','2026-10-09T12:01Z',100,0,true,'other'),make('budget','2026-10-09T12:00Z',100,0,true,'same',4096)];
 const comparison=qualityComparison(runs,'same');assert.deepEqual(comparison.rows.map(r=>r.key),['small','large']);assert.equal(comparison.excluded,1);
 assert.match(runs[0].prompt,/94\/100/);assert.equal(runs[0].input,100);assert.equal(runs[0].result.winner,undefined);
 assert.deepEqual(qualityComparison(runs,'missing').rows,[]);
});
test('Repeated agent history does not duplicate tests and retains both models',()=>{
 const a=autoRecord({id:'windows-a',name:'Qwen8B',key:'q8',date:'2026-10-09T09:00:00Z',result:{status:'no_winner'}}),b=autoRecord({id:'windows-b',name:'Qwen35B',key:'q35',date:'2026-10-09T09:01:00Z',result:{status:'complete'}});
 assert.deepEqual(mergeHistory([a,b],[a,b]).map(r=>r.name),['Qwen35B','Qwen8B']);
 assert.equal(readHistory({getItem:()=>'{broken'}).length,0);assert.equal(writeHistory({setItem:()=>{throw Error('blocked')}},[]),false);
});
test('Legacy token-limited quality scores are unscored and never ranked, without mutating the raw result',()=>{
 const result={task:'quality',status:'complete',finished:true,restoration:'unchanged',suite:{hash:'same',name:'Test'},protocol:'v1',temperature:0,maxTokens:2048,seed:42,reasoning:'default',quality:{score:0,criticalFailures:3,comparable:true,completed:1,total:1,jsonPassed:0},results:[{caseId:'ad',text:'',finishReason:'length',reasoningTokens:2048,score:0,criticalFailures:3,strictJson:false,checks:[{passed:false}],error:null,elapsed:60}]};
 const before=JSON.stringify(result),raw={id:'legacy',key:'qwen',name:'Qwen',date:'2026-10-09T12:00Z',kind:'auto',result,prompt:'Kvalitet · 0/100'};
 const fixed=normalizeQualityResult(result);assert.equal(fixed.quality.score,null);assert.equal(fixed.quality.comparable,false);assert.equal(fixed.results[0].criticalFailures,null);assert.deepEqual(fixed.results[0].checks,[]);assert.match(fixed.results[0].error,/2048/);assert.equal(fixed.restoration,'unchanged');assert.equal(fixed.quality.attempted,1);
 assert.equal(JSON.stringify(result),before);assert.equal(qualityComparison([raw]).rows.length,0);assert.equal(qualityComparison([raw]).excluded,1);
 const loaded=readHistory({getItem:()=>JSON.stringify([raw])});assert.match(loaded[0].prompt,/tokengräns/);assert.equal(loaded[0].result.results[0].text,'');assert.equal(loaded[0].result.results[0].reasoningTokens,2048);
 assert.equal(autoRecord({id:'new',name:'Qwen',key:'qwen',result}).result.quality.score,null);
});


test('Context diagnostics explain a full context and preserve an independent VRAM failure',async()=>{
 const {normalizeQualityResult,responseDiagnostics}=await import('../dist/history.mjs');
 const row={finishReason:'length',input:1921,output:2175,reasoningTokens:2175,text:'',score:0};
 const job={task:'quality',status:'error',message:'VRAM-marginalen blev för liten.',maxTokens:4096,selectedConfig:{contextLength:4096},results:[row]};
 const result=normalizeQualityResult(job);
 assert.equal(result.message,job.message);assert.match(result.limitMessage,/högre utdata-budget ensam hjälper inte/);
 assert.equal(result.results[0].diagnostics.status,'context_limit');assert.equal(result.results[0].diagnostics.reasoningOnly,true);
 assert.equal(responseDiagnostics(row,8192,2175).status,'output_limit');assert.equal(row.score,0);
});

test('V2 automatic scores retain pending manual review and stay separate from v1',()=>{
 const make=(id,hash,protocol,date)=>autoRecord({id,key:'model',name:'Model',date,result:{task:'quality',status:'complete',suite:{hash,name:id},protocol,temperature:0,maxTokens:4096,seed:42,reasoning:'off',quality:{score:100,criticalFailures:0,comparable:true,elapsed:1,scoreKind:protocol.includes('v2')?'automated_only':undefined,semanticApproval:'pending_manual_review',manualReviewPending:true},results:[]}});
 const old=make('old','old-hash','quality-v1-schema-off-reasoning','2026-10-10T12:00Z');
 const next=make('next','new-hash','quality-v2-schema-off-reasoning','2026-10-11T12:00Z');
 assert.match(next.prompt,/automatiska kontroller/);
 const group=qualityComparison([old,next]);assert.deepEqual(group.rows.map(r=>r.id),['next']);
 assert.equal(group.rows[0].result.quality.semanticApproval,'pending_manual_review');
 assert.deepEqual(qualityComparison([old,next],'old-hash').rows.map(r=>r.id),['old']);
});
