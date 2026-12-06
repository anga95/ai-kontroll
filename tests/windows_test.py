import copy
import importlib.util
import json
import tempfile
import sys
import threading
import time
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0,str(Path(__file__).parent.parent/'windows-agent'))
spec=importlib.util.spec_from_file_location('agent',Path(__file__).parent.parent/'windows-agent/agent.py')
agent=importlib.util.module_from_spec(spec);spec.loader.exec_module(agent)

class SDKStruct:
    """LM Studio SDK's public serialization interface, rather than a plain dict."""
    def __init__(self,data): self.data=data
    def to_dict(self): return copy.deepcopy(self.data)

class FakeHandle:
    def __init__(self, owner, identifier, config, key='qwen3-8b'): self.owner=owner;self.identifier=identifier;self.config=config;self.key=key
    def get_load_config(self): return SDKStruct(self.config)
    def unload(self): self.owner.events.append(('sdk_unload',self.key));self.owner.handle=None
class FakeClient:
    def __init__(self):
        self.llm=self;self.counter=0;self.closed=False;self.events=[];self.extras={}
        self.original={'contextLength':8192,'gpu':{'ratio':.3},'evalBatchSize':256,'flashAttention':False,'numExperts':8,'offloadKVCacheToGpu':False,'gpuStrictVramCap':True}
        self.handle=FakeHandle(self,'original',self.original)
        self.loads=[]
    def model(self,id): assert id=='original';return self.handle
    def load_new_instance(self,key,identifier=None,config=None):
        self.counter+=1;self.loads.append(copy.deepcopy(config));self.events.append(('load',key))
        defaults={'numExperts':8,'offloadKVCacheToGpu':False,'gpuStrictVramCap':True}
        self.handle=FakeHandle(self,identifier or 'new'+str(self.counter),{**defaults,**copy.deepcopy(config)},key);return self.handle
    def close(self): self.closed=True

class WindowsTest(unittest.TestCase):
    def make_service(self, bad=False, stop=False, lose=False, models=None, bad_models=()):
        client=FakeClient();service=agent.Service('http://127.0.0.1:1234','secret',sdk_factory=lambda:client,gpu_reader=lambda:{'name':'RTX 3060 Ti','totalMiB':8192,'usedMiB':6000,'freeMiB':2192})
        service.job={'id':'test','status':'running','message':'','results':[]};calls=[0]
        def rest(path,body=None):
            if body is None:return {'models':[{'type':'llm','key':key,'format':'gguf','size_bytes':5*1024**3,'max_context_length':32768,'loaded_instances':([{'id':client.handle.identifier}] if client.handle and client.handle.key==key else [])+([{'id':client.extras[key]}] if key in client.extras else []),'capabilities':{'reasoning':{'allowed_options':['off']}}} for key in (models or ['qwen3-8b'])]}
            if lose and calls[0]>0:raise agent.Uncertain('lost connection')
            calls[0]+=1
            if path=='/api/v1/models/unload':
                client.events.append(('eject',body['instance_id']))
                if client.handle and client.handle.identifier==body['instance_id']:client.handle=None
                client.extras={key:value for key,value in client.extras.items() if value!=body['instance_id']}
                return {'instance_id':body['instance_id']}
            if stop and calls[0]==6:service.stop.set()
            if path=='/v1/completions':
                client.events.append(('probe',client.handle.key))
                return {'choices':[{'text':'Measurement '*40}], 'usage':{'prompt_tokens':80,'completion_tokens':body['max_tokens']}, 'stats':{'tokens_per_second':30+client.handle.config['gpu']['ratio']*100}}
            expected=next((c['expected'] for c in service.checks if c['prompt']==(body.get('input') or body.get('messages', [{}])[-1].get('content'))),None)
            client.events.append(('json',client.handle.key));content=json.dumps({} if (bad or client.handle.key in bad_models) and expected else expected) if expected else '{}';self.last_body=body
            return {'choices':[{'message':{'content':content}}], 'usage':{'prompt_tokens':30,'completion_tokens':20}, 'stats':{'tokens_per_second':30}} if body.get('response_format') else {'output':[{'type':'message','content':content}],'stats':{'input_tokens':30,'total_output_tokens':20,'tokens_per_second':30}}
        service.rest=rest
        return service,client
    def test_success_real_config_preserved(self):
        service,client=self.make_service();service.run('qwen3-8b',4096)
        self.assertEqual(service.job['status'],'complete');self.assertTrue(service.job['finished']);self.assertEqual(service.job['winner']['passed'],4)
        self.assertTrue(client.closed);self.assertEqual(self.last_body['response_format']['type'],'json_schema');self.assertEqual(self.last_body['temperature'],0);self.assertTrue(all(c['numExperts']==8 for c in client.loads));self.assertEqual(client.handle.identifier,'original')
        self.assertTrue(all(c['gpuStrictVramCap'] is True for c in client.loads));self.assertTrue(any(c['offloadKVCacheToGpu'] is True for c in client.loads));self.assertEqual(client.loads[0]['gpu']['ratio'],0)
    def test_sdk_structs_nested_gpu_and_false_values(self):
        config=agent.sdk_config(SDKStruct({'contextLength':4096,'gpu':SDKStruct({'ratio':.34}),'offloadKVCacheToGpu':False,'gpuStrictVramCap':True,'seed':None}))
        self.assertEqual(config,{'contextLength':4096,'gpu':{'ratio':.34},'offloadKVCacheToGpu':False,'gpuStrictVramCap':True})
        self.assertEqual(agent.sdk_config({'offload_kv_cache_to_gpu':False}),{'offloadKVCacheToGpu':False})
        with self.assertRaises(agent.ConfigReadError): agent.sdk_config(object())
    def test_unreadable_sdk_config_stops_before_more_profiles_or_json(self):
        service,client=self.make_service();rest=service.rest
        def no_loaded(path,body=None):
            data=rest(path,body)
            if body is None: data['models'][0]['loaded_instances']=[]
            else: self.fail('JSON test must not be sent after unreadable settings')
            return data
        service.rest=no_loaded;load=client.load_new_instance
        def unreadable(*args,**kwargs):
            handle=load(*args,**kwargs);handle.get_load_config=lambda:object();return handle
        client.load_new_instance=unreadable;service.run('qwen3-8b',4096)
        self.assertEqual(service.job['status'],'error');self.assertEqual(len(client.loads),1);self.assertEqual(len(service.job['results']),1);self.assertEqual(service.job['results'][0]['checks'],[]);self.assertIsNone(client.handle)
    def test_stop_and_bad_results_restore_original_gpu(self):
        for kwargs in ({'bad':True},{'stop':True}):
            service,client=self.make_service(**kwargs);service.run('qwen3-8b',4096)
            self.assertIn(service.job['status'],('stopped','no_winner'));self.assertEqual(service.job['restoration'],'restored' if client.loads else 'unchanged');self.assertEqual(client.handle.config,client.original)
    def test_transport_loss_does_not_send_more_loads(self):
        service,client=self.make_service(lose=True);service.run('qwen3-8b',4096)
        self.assertEqual(service.job['restoration'],'unknown');self.assertEqual(len(client.loads),1,'After a lost probe, no further load or rollback may be sent')
    def test_memory_margin_and_boolean_types(self):
        rows=[{'passed':4,'elapsed':.1,'minFreeMiB':200},{'passed':4,'elapsed':1,'minFreeMiB':1000}]
        self.assertIs(agent.choose_winner(rows),rows[1]);self.assertNotEqual(json.dumps(False),json.dumps(0))
    def test_search_refines_memory_boundary_without_higher_retries(self):
        search=agent.OffloadSearch(25*1024**3,8192);seen=[]
        while (percent:=search.next_percent()) is not None:
            seen.append(percent);search.record(percent,percent<=21,10+percent)
        self.assertEqual(seen[0],0);self.assertEqual(search.low,21);self.assertEqual(search.high,22)
        first_unsafe=next(i for i,p in enumerate(seen) if p>21)
        self.assertTrue(all(p<seen[first_unsafe] for p in seen[first_unsafe+1:]));self.assertLessEqual(len(seen),24)
    def test_search_stops_on_repeated_speed_decline_or_budget(self):
        search=agent.OffloadSearch(25*1024**3,8192)
        for speed in (10,12,15,11,10):search.record(search.next_percent(),True,speed)
        self.assertIsNone(search.next_percent());self.assertIn('15 %',search.reason)
        search=agent.OffloadSearch(25*1024**3,8192,budget=2)
        for _ in range(2):search.record(search.next_percent(),True,10)
        self.assertIsNone(search.next_percent());self.assertIn('Sökbudgeten',search.reason)
    def test_actual_sweep_and_cache_variants_respect_synthetic_vram_boundary(self):
        service,client=self.make_service()
        def memory():
            config=client.handle.config if client.handle else {};p=config.get('gpu',{}).get('ratio',0)*100
            free=3000-p*100-(128 if config.get('evalBatchSize')==512 else 0)-(700 if config.get('offloadKVCacheToGpu') else 0)
            return {'name':'RTX 3060 Ti','totalMiB':8192,'usedMiB':8192-free,'freeMiB':free}
        service.gpu_reader=memory;service.run('qwen3-8b',4096)
        self.assertEqual(service.job['status'],'complete');self.assertGreaterEqual(service.job['winner']['minFreeMiB'],384)
        samples=service.job['searchSamples'];self.assertEqual(samples[0]['percent'],0);self.assertIn({'percent':26,'safe':True,'speed':56},samples)
        first_unsafe=next(i for i,s in enumerate(samples) if not s['safe']);self.assertTrue(all(s['percent']<samples[first_unsafe]['percent'] for s in samples[first_unsafe+1:]))
        self.assertTrue(any('minst 384' in r['selectionReason'] for r in service.job['results']))
        self.assertEqual(sum(bool(r['checks']) for r in service.job['results']),3)
    def test_known_oom_refines_but_missing_memory_stops_and_restores(self):
        service,client=self.make_service();load=client.load_new_instance
        def with_oom(key,identifier=None,config=None):
            if config.get('contextLength')==4096 and config.get('gpu',{}).get('ratio',0)>=.3:raise RuntimeError('CUDA out of memory')
            return load(key,identifier,config)
        client.load_new_instance=with_oom;service.run('qwen3-8b',4096)
        self.assertEqual(service.job['status'],'complete');self.assertTrue(any(r.get('outOfMemory') for r in service.job['results']));self.assertLess(service.job['winner']['config']['gpu']['ratio'],.3)
        service,client=self.make_service();reads=[0]
        def vanished():
            reads[0]+=1
            return {'name':'RTX','totalMiB':8192,'usedMiB':1000,'freeMiB':7192} if reads[0]==1 else None
        service.gpu_reader=vanished;service.run('qwen3-8b',4096)
        self.assertEqual(service.job['status'],'error');self.assertEqual(service.job['restoration'],'restored');self.assertEqual(len(service.job['results']),1)
    def margin_service(self, all_unsafe=False, vanished=False, interrupt=None):
        service,client=self.make_service();rest=service.rest;load=client.load_new_instance
        client.quality_phase=False;client.quality_calls=0
        def reload(key,identifier=None,config=None):
            handle=load(key,identifier,config)
            client.quality_phase=service.job['message'].startswith('JSON-kontroll:')
            client.quality_calls=0
            return handle
        def requests(path,body=None):
            result=rest(path,body)
            if body is None:
                for model in result['models']:
                    model.update(size_bytes=25*1024**3,display_name='Qwen UD',quantization={'name':'Q4_K_M'})
            elif body.get('response_format') and body.get('max_tokens')==1024:
                client.quality_calls+=1
                if service.job.get('fallbackProfiles') and interrupt:
                    if interrupt=='lost':raise agent.Uncertain('lost during fallback')
                    service.stop.set()
            return result
        def memory():
            config=client.handle.config if client.handle else {}
            percent=round(config.get('gpu',{}).get('ratio',0)*100)
            free={0:4677,5:3743,10:2696,15:1685,20:661,22:450,23:420,24:130,25:76}.get(percent,100)
            batch=config.get('evalBatchSize')==512
            if batch:free-=20
            if config.get('offloadKVCacheToGpu'):free-=700
            if client.quality_phase:
                if vanished:return None
                if all_unsafe or percent==22:free=382
                elif percent==23 and client.quality_calls>=(2 if batch else 4):free=332 if batch else 382
            return {'name':'RTX 3060 Ti','totalMiB':8192,'usedMiB':8192-free,'freeMiB':free}
        client.load_new_instance=reload;service.rest=requests;service.gpu_reader=memory
        return service,client
    def test_json_vram_growth_falls_back_to_measured_safe_20_percent_profile(self):
        service,client=self.margin_service();service.run('qwen3-8b',4096)
        self.assertEqual(service.job['status'],'complete');winner=service.job['winner']
        self.assertEqual(winner['config']['gpu']['ratio'],.2);self.assertEqual(winner['passed'],4)
        self.assertEqual(winner['minFreeMiB'],661);self.assertEqual(len(service.job['fallbackProfiles']),1)
        rejected=next(r for r in service.job['results'] if r['config']['gpu']['ratio']==.23 and r['config']['evalBatchSize']==256)
        self.assertEqual(rejected['passed'],4);self.assertEqual(rejected['minFreeMiB'],382)
        self.assertIn('Bortvald',rejected['selectionReason']);self.assertEqual(service.job['modelInfo']['key'],'qwen3-8b')
        report=json.loads((agent.ROOT/'recommended.json').read_text())
        self.assertEqual(report['modelInfo']['quantization'],'Q4_K_M');self.assertTrue(report['fallbackProfiles'])
        self.assertEqual(client.handle.config['gpu']['ratio'],.2)
    def test_memory_fallback_is_bounded_and_never_relaxes_reserve(self):
        service,client=self.margin_service(all_unsafe=True);service.run('qwen3-8b',4096)
        self.assertEqual(service.job['status'],'error');self.assertIsNone(service.job.get('winner'))
        self.assertEqual(len(service.job['fallbackProfiles']),3)
        self.assertEqual(sum(r['stage']=='quality' for r in service.job['results']),6)
        self.assertEqual(service.job['restoration'],'restored');self.assertEqual(client.handle.config,client.original)
    def test_missing_measurement_during_json_stops_before_other_finalists_or_fallback(self):
        service,client=self.margin_service(vanished=True);service.run('qwen3-8b',4096)
        self.assertEqual(service.job['status'],'error');self.assertIsNone(service.job.get('fallbackProfiles'))
        self.assertEqual(sum(r['stage']=='quality' for r in service.job['results']),1)
        self.assertEqual(service.job['restoration'],'restored')
    def test_fallback_stop_and_transport_loss_do_not_start_another_profile(self):
        for kind in ('stop','lost'):
            with self.subTest(kind=kind):
                service,client=self.margin_service(interrupt=kind);service.run('qwen3-8b',4096)
                self.assertEqual(service.job['status'],'stopped' if kind=='stop' else 'error')
                self.assertEqual(len(service.job['fallbackProfiles']),1);self.assertIsNone(service.job.get('winner'))
                self.assertEqual(service.job['restoration'],'restored' if kind=='stop' else 'unknown')
                if kind=='lost':self.assertEqual(client.loads[-1]['gpu']['ratio'],.2)
    def test_legacy_rejection_explains_113_mib_not_latency(self):
        rows=[{'name':'GPU 19 %','passed':4,'elapsed':91.5,'minFreeMiB':835},{'name':'GPU 25 %','passed':4,'elapsed':57.8,'minFreeMiB':113}]
        winner=agent.choose_winner(rows);reason=agent.selection_reasons(rows,winner)
        self.assertEqual(winner['name'],'GPU 19 %');self.assertIn('113',rows[1]['selectionReason']);self.assertIn('GPU-minne',reason)
    def test_queue_ejects_all_and_runs_models_sequentially_with_saved_settings(self):
        keys=['qwen3-8b','qwen-27b','unused-model'];service,client=self.make_service(models=keys,bad_models=('qwen3-8b',));client.extras={'unused-model':'extra'}
        service.job=None;queue_id=service.start_queue(keys[:2],4096)
        deadline=time.monotonic()+5
        while not service.snapshot()['finished'] and time.monotonic()<deadline:time.sleep(.01)
        job=service.snapshot();self.assertTrue(job['finished']);self.assertEqual(job['queue']['id'],queue_id);self.assertEqual(job['queue']['status'],'complete')
        self.assertEqual([r['model'] for r in job['queue']['records']],keys[:2]);self.assertEqual(job['queue']['records'][0]['status'],'no_winner');self.assertEqual(job['queue']['records'][1]['status'],'complete')
        first_probe=next(i for i,e in enumerate(client.events) if e[0]=='probe');self.assertIn(('eject','original'),client.events[:first_probe]);self.assertIn(('eject','extra'),client.events[:first_probe])
        second_start=next(i for i,e in enumerate(client.events) if e==('load','qwen-27b'))
        self.assertFalse(any(e[0] in ('probe','json') and e[1]=='qwen3-8b' for e in client.events[second_start:]));self.assertEqual(client.handle.key,'qwen-27b');self.assertFalse(client.extras)
        saved=[r for r in service.history_snapshot() if r.get('batchId')==queue_id];self.assertEqual(len(saved),2);self.assertEqual(sum(r['status']=='complete' for r in saved),1)
    def test_queue_rejects_bad_selection_before_eject_and_stops_if_ejection_not_confirmed(self):
        service,client=self.make_service(models=['qwen3-8b','qwen-27b']);service.job=None;service.start_queue(['missing'],4096)
        deadline=time.monotonic()+5
        while not service.snapshot()['finished'] and time.monotonic()<deadline:time.sleep(.01)
        self.assertEqual(service.snapshot()['queue']['status'],'error');self.assertFalse(client.loads);self.assertEqual(client.handle.identifier,'original')
        with self.assertRaises(ValueError):service.start_queue(['qwen3-8b','qwen3-8b'],4096)
        service,client=self.make_service(models=['qwen3-8b','qwen-27b']);rest=service.rest
        service.rest=lambda path,body=None: {'instance_id':body['instance_id']} if path.endswith('/unload') else rest(path,body)
        service.job=None;service.start_queue(['qwen3-8b','qwen-27b'],4096);deadline=time.monotonic()+5
        while not service.snapshot()['finished'] and time.monotonic()<deadline:time.sleep(.01)
        self.assertEqual(service.snapshot()['queue']['status'],'error');self.assertFalse(client.loads)
    def test_queue_preserves_recommendations_for_both_successful_models(self):
        service,client=self.make_service(models=['qwen3-8b','qwen-27b']);service.job=None
        queue_id=service.start_queue(['qwen3-8b','qwen-27b'],4096);deadline=time.monotonic()+5
        while not service.snapshot()['finished'] and time.monotonic()<deadline:time.sleep(.01)
        self.assertEqual(service.snapshot()['queue']['status'],'complete')
        all_reports=json.loads((agent.ROOT/'recommendations.json').read_text())
        for key in ('qwen3-8b','qwen-27b'):
            self.assertEqual(all_reports[key]['batchId'],queue_id);self.assertEqual(all_reports[key]['config']['contextLength'],4096);self.assertNotIn('results',all_reports[key])
        self.assertEqual(json.loads((agent.ROOT/'recommended.json').read_text())['model'],'qwen-27b')
    def test_queue_stop_and_isolation_failure_do_not_start_next_model(self):
        for isolation in (False,True):
            service,client=self.make_service(models=['qwen3-8b','qwen-27b','foreign'])
            if isolation:
                load=client.load_new_instance
                def foreign(*args,**kwargs):
                    h=load(*args,**kwargs);client.extras={'foreign':'outsider'};return h
                client.load_new_instance=foreign
            else:
                save=service.save_history
                def stop_after_model():save();service.stop.set()
                service.save_history=stop_after_model
            service.job=None;service.start_queue(['qwen3-8b','qwen-27b'],4096);deadline=time.monotonic()+5
            while not service.snapshot()['finished'] and time.monotonic()<deadline:time.sleep(.01)
            self.assertEqual(service.snapshot()['queue']['status'],'error' if isolation else 'stopped');self.assertEqual(len(service.snapshot()['queue']['records']),1)
            self.assertFalse(any(e==('load','qwen-27b') for e in client.events))
    def test_history_survives_restart_and_failed_profiles_are_saved(self):
        service,client=self.make_service(bad=True);service.job['date']='2026-10-09T09:00:00+0200';service.job['model']='qwen3-8b';service.run('qwen3-8b',4096)
        restarted=agent.Service('http://127.0.0.1:1234','secret')
        saved=next(j for j in restarted.history_snapshot() if j['id']=='test');self.assertEqual(saved['status'],'no_winner');self.assertEqual(sum(r['stage']=='quality' for r in saved['results']),3);self.assertTrue(any(r['passed'] is None for r in saved['results']))
        self.assertIsNone(service.job.get('fallbackReason'),'Content errors alone must not expand the profile test')
    def test_fences_are_not_silently_accepted(self):
        good=agent.assess('```json\n'+json.dumps({'azureCertified':False})+'\n```',{'azureCertified':False})
        self.assertTrue(good['contentCorrect']);self.assertFalse(good['strictJson']);self.assertFalse(good['passed'])
        bad=agent.assess('{"csharp":"uppfylt"}',{'csharp':'uppfyllt'});self.assertFalse(bad['contentCorrect']);self.assertTrue(bad['strictJson']);self.assertIn('uppfylt',bad['issues'][0])
    @patch.object(agent, 'SITE_ORIGIN', 'https://panel.example')
    def test_auth_cors_and_no_token_in_lan_html(self):
        service,client=self.make_service();service.job=None
        server=agent.AgentServer(('127.0.0.1',0),service);threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            with self.assertRaises(urllib.error.HTTPError) as e:urllib.request.urlopen(server.origin+'/api/v1/models')
            self.assertEqual(e.exception.code,401)
            req=urllib.request.Request(server.origin+'/api/v1/models',headers={'Authorization':'Bearer secret','Origin':agent.SITE_ORIGIN})
            with urllib.request.urlopen(req) as r:
                self.assertEqual(r.headers['Access-Control-Allow-Origin'],agent.SITE_ORIGIN);metadata=json.load(r)['windows_agent'];self.assertEqual(metadata['version'],agent.AGENT_VERSION);self.assertTrue(metadata['qualityBench']);self.assertTrue(metadata['modelQueue'])
            req=urllib.request.Request(server.origin+'/agent/job',headers={'Authorization':'Bearer secret','Origin':'https://evil.example'})
            with self.assertRaises(urllib.error.HTTPError) as e:urllib.request.urlopen(req)
            self.assertEqual(e.exception.code,403)
            req=urllib.request.Request(server.origin+'/agent/job',headers={'Authorization':'Bearer secret','Host':'evil.example'})
            with self.assertRaises(urllib.error.HTTPError) as e:urllib.request.urlopen(req)
            self.assertEqual(e.exception.code,403)
        finally:server.shutdown();server.server_close()

if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:
        previous=agent.ROOT;root=Path(tmp)
        for name in ('checks.json','index.html','style.css','app.mjs','api.mjs','optimizer.mjs','history.mjs'):
            source=previous/name if name=='checks.json' else previous.parent/'dist'/name
            (root/name).write_bytes(source.read_bytes())
        agent.ROOT=root
        unittest.main()

