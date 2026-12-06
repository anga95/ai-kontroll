import test from 'node:test';
import assert from 'node:assert/strict';
import http from 'node:http';
import {baseUrl,parseModels,makePayload,parseResponse,requestJson} from '../dist/api.mjs';

test('Local addresses and endpoint normalization',()=>{
  assert.equal(baseUrl('http://10.0.0.12:1234/v1/'),'http://10.0.0.12:1234');
  assert.equal(baseUrl('http://127.0.0.1:8765'),'http://127.0.0.1:8765');
  assert.equal(baseUrl('https://server.local:443'),'https://server.local');
  for(const value of ['https://example.com','http://192.168.256.1','http://u:p@192.168.0.1','file:///tmp/a','http://10.0.0.12:1234/api/v1/chat','http://172.32.0.1']) assert.throws(()=>baseUrl(value));
});
test('Real native model shape, loaded instance, embedding filtering',()=>{
  const models=parseModels({models:[{type:'llm',key:'qwen3-8b',display_name:'Qwen3 8B',loaded_instances:[{id:'qwen-running',config:{context_length:4096}}],quantization:{name:'Q4_K_M'},size_bytes:5*1024**3},{type:'llm',key:'qwen3.6-35b-a3b',loaded_instances:[]},{type:'embedding',key:'nomic-embed'}]},'native');
  assert.equal(models.length,2);assert.equal(models[0].id,'qwen-running');assert.equal(models[0].context,4096);assert.equal(models[0].size,5);assert.equal(models[1].loaded,false);
  assert.equal(parseModels({data:[{id:'qwen3-8b'},{id:'text-embedding-nomic'}]},'openai').length,1);
  assert.throws(()=>parseModels({data:[]},'native'));
});
test('Native and OpenAI payloads preserve multiline text and use correct fields',()=>{
  const config={mode:'native',model:'qwen3-8b',prompt:'Test\nrad 2',system:'Svara på svenska.\nJSON tack.',temperature:.2,maxTokens:512,reasoning:'off'};
  const n=makePayload(config);assert.equal(n.reasoning,'off');assert.equal(n.max_output_tokens,512);assert.equal(n.store,false);assert.equal(n.system_prompt,config.system);assert.deepEqual(JSON.parse(JSON.stringify(n)),n);
  const o=makePayload({...config,mode:'openai'});assert.equal(o.max_tokens,512);assert.equal(o.messages[1].content,config.prompt);assert.equal(o.reasoning,undefined);assert.equal(makePayload({...config,reasoning:'default'}).reasoning,undefined);
  for(const maxTokens of [0,31,8193,512.5,NaN])assert.throws(()=>makePayload({...config,maxTokens}));
});
test('Token and timing normalization keeps real zeroes and missing metrics',()=>{
  const n=parseResponse({output:[{type:'reasoning',content:'Tänker'},{type:'message',content:'Hej\nGabbe'}],stats:{input_tokens:24,total_output_tokens:60,reasoning_output_tokens:0,tokens_per_second:20,time_to_first_token_seconds:1.2,model_load_time_seconds:2}},'native');assert.equal(n.text,'Hej\nGabbe');assert.equal(n.input,24);assert.equal(n.output,60);assert.equal(n.speed,20);assert.equal(n.reasoningTokens,0);
  const o=parseResponse({choices:[{message:{content:'Ja'},finish_reason:'length'}],usage:{prompt_tokens:0,completion_tokens:10}},'openai');assert.equal(o.input,0);assert.equal(o.speed,null);assert.equal(o.finish,'length');
  const missing=parseResponse({choices:[{message:{content:'Test'}}]},'openai');assert.equal(missing.output,null);
  assert.throws(()=>parseResponse({},'native'));assert.throws(()=>parseResponse({},'openai'));
});
test('HTTP integration: correct requests, auth, response parsing, error and cancellation',async()=>{
  const seen=[];const server=http.createServer(async(req,res)=>{
    let body='';for await(const c of req)body+=c;seen.push({url:req.url,method:req.method,body,auth:req.headers.authorization});
    if(req.url==='/unauthorized'){res.writeHead(401);res.end(JSON.stringify({error:{message:'Bad token'}}));return;}
    if(req.url==='/invalid'){res.end('<html>Wrong server</html>');return;}
    if(req.url==='/slow'){await new Promise(r=>setTimeout(r,150));res.end('{}');return;}
    res.setHeader('Content-Type','application/json');res.end(req.method==='POST' ? JSON.stringify({output:[{type:'message',content:'Fungerar'}],stats:{input_tokens:10,total_output_tokens:2}}) : JSON.stringify({models:[{type:'llm',key:'qwen3-8b'}]}));
  });await new Promise(r=>server.listen(0,'127.0.0.1',r));const base='http://127.0.0.1:'+server.address().port;
  try{assert.equal(parseModels(await requestJson({base,path:'/api/v1/models',token:'example'}),'native')[0].id,'qwen3-8b');
    const raw=await requestJson({base,path:'/api/v1/chat',body:{input:'Prompt\nTvå'},token:'example'});assert.equal(parseResponse(raw,'native').text,'Fungerar');assert.equal(seen[1].auth,'Bearer example');assert.equal(JSON.parse(seen[1].body).input,'Prompt\nTvå');
    await assert.rejects(requestJson({base,path:'/unauthorized'}),e=>e.status===401 && /API-token/.test(e.message));
    await assert.rejects(requestJson({base,path:'/invalid'}),/inte JSON/);
    const controller=new AbortController();const pending=requestJson({base,path:'/slow',signal:controller.signal});setTimeout(()=>controller.abort(),20);await assert.rejects(pending,e=>e.name==='AbortError');
  }finally{server.closeAllConnections();await new Promise(r=>server.close(r));}
});
