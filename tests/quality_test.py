import copy
import io
import json
import sys
import tempfile
import time
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0,str(Path(__file__).parent.parent/'windows-agent'))
from quality import validate_suite, grade, grade_response, summary, model_payload, fits
import windows_test as support
agent = support.agent

def suite_fixture():
    return {'format':'ai-kontroll-quality-v1','id':'fixture','name':'Fixture','repeats':2,'maxTokens':512,'cases':[{'id':'facts','name':'Facts','weight':100,'system':'Svara med JSON enligt schemat.','prompt':'Ange count och status från underlaget.','schema':{'type':'object','properties':{'count':{'type':'integer'},'status':{'type':'string'}},'required':['count','status'],'additionalProperties':False},'rubric':[{'label':'Calendermonths','path':'/count','kind':'equals','expected':6,'critical':True},{'label':'SECRET_FACIT','path':'/status','kind':'equals','expected':'okänt'}]}]}

class GradingTest(unittest.TestCase):
    def test_facit_is_not_in_payload_and_signature_tracks_changed_files(self):
        suite=validate_suite(suite_fixture());body=model_payload(suite['cases'][0],'model-id',suite['maxTokens'])
        self.assertNotIn('SECRET_FACIT',json.dumps(body));self.assertEqual(body['temperature'],0);self.assertEqual(body['max_tokens'],512)
        original=suite['hash'];changed=suite_fixture();changed['cases'][0]['rubric'][0]['expected']=3
        self.assertNotEqual(original,validate_suite(changed)['hash'])
        changed['cases'][0]['schema']['$ref']='#/anything'
        with self.assertRaises(ValueError):validate_suite(changed)
    def test_json_types_duplicate_keys_and_fences_are_not_accepted(self):
        case=suite_fixture()['cases'][0]
        self.assertEqual(grade('{"count":6,"status":"okänt"}',case)['score'],100)
        self.assertFalse(fits(True,{'type':'integer'}))
        for text in ('{"count":true,"status":"okänt"}','{"count":6,"count":3,"status":"okänt"}','{"count":NaN,"status":"okänt"}','```json\n{"count":6,"status":"okänt"}\n```'):
            result=grade(text,case);self.assertFalse(result['strictJson']);self.assertGreater(result['criticalFailures'],0)
    def test_requirement_multiset_and_support_review(self):
        case=suite_fixture()['cases'][0];case['schema']={'type':'object','properties':{'mandatory':{'type':'array','items':{'type':'object','properties':{'requirement':{'type':'string'},'support':{'type':'string'}},'required':['requirement','support'],'additionalProperties':False}}},'required':['mandatory'],'additionalProperties':False}
        case['rubric']=[{'label':'Exact requirements','path':'/mandatory','kind':'requirements','expected':['A','B'],'critical':True},{'label':'Six months at 50 percent','path':'/mandatory','select':{'requirement':'A','field':'support'},'kind':'concepts','groups':[['sex månader','6 månader'],['50 procent','50 %']]}]
        good={'mandatory':[{'requirement':'B','support':'Saknas'},{'requirement':'A','support':'Sex månader med 50 procent testning.'}]}
        result=grade(json.dumps(good),case);self.assertEqual(result['score'],100);self.assertTrue(result['reviewSuggested']);self.assertEqual(result['checks'][2]['expected'],case['rubric'][1]['groups'])
        good['mandatory'][0]['requirement']='A';self.assertGreater(grade(json.dumps(good),case)['criticalFailures'],0)
    def test_incomplete_and_unsafe_runs_are_excluded_and_missing_tasks_are_not_100(self):
        suite=validate_suite(suite_fixture());row={'caseId':'facts','elapsed':1,'speed':30,**grade('{"count":6,"status":"okänt"}',suite['cases'][0])}
        result=summary([row],suite);self.assertEqual(result['score'],50);self.assertFalse(result['comparable'])
        self.assertTrue(summary([row,row],suite,384)['comparable']);self.assertFalse(summary([row,row],suite,383)['comparable'])
    def test_untrusted_suite_is_data_only_and_bounded(self):
        for key,value in [('repeats',100),('maxTokens',99999),('cases',[])]:
            s=suite_fixture();s[key]=value
            with self.assertRaises(ValueError):validate_suite(s)
        s=suite_fixture();s['cases'][0]['rubric'][0]['kind']='python'
        with self.assertRaises(ValueError):validate_suite(s)

    def test_token_limit_is_not_a_failed_facit_even_with_parseable_json(self):
        suite=validate_suite(suite_fixture());case=suite['cases'][0]
        for text in ('', '{"count":6', '{"count":6,"status":"okänt"}'):
            response={'text':text,'finishReason':'length','reasoningTokens':2048}
            result=grade_response(response,case,2048)
            self.assertTrue(result['tokenLimited']);self.assertIsNone(result['score']);self.assertIsNone(result['criticalFailures']);self.assertEqual(result['checks'],[])
            self.assertIn('2048',result['error'])
            row={'caseId':'facts','elapsed':60,**response,**result}
            total=summary([row,row],suite)
            self.assertFalse(total['comparable']);self.assertIsNone(total['score']);self.assertEqual(total['tokenLimited'],2);self.assertEqual(total['attempted'],2);self.assertEqual(total['completed'],0)
        legacy={'caseId':'facts','elapsed':60,'finishReason':'length','error':None,**grade('',case)}
        self.assertFalse(summary([legacy,legacy],suite)['comparable']);self.assertIsNone(summary([legacy,legacy],suite)['score'])
        finished={'caseId':'facts','elapsed':60,**grade_response({'text':'','finishReason':'stop'},case,2048)}
        self.assertEqual(finished['score'],0);self.assertTrue(summary([finished,finished],suite)['comparable'])

    def test_changed_budget_has_distinct_signature_and_does_not_change_facit(self):
        original=suite_fixture();modified={**original,'maxTokens':4096}
        self.assertNotEqual(validate_suite(original)['hash'],validate_suite(modified)['hash'])
        self.assertEqual(original['maxTokens'],512);self.assertEqual(original['cases'],modified['cases'])

class QualityAgentTest(unittest.TestCase):
    make_service=support.WindowsTest.make_service
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.original_root=agent.ROOT;agent.ROOT=Path(self.tmp.name)
        (agent.ROOT/'checks.json').write_bytes((self.original_root/'checks.json').read_bytes())
        self.suite=validate_suite(suite_fixture())
    def tearDown(self):
        agent.ROOT=self.original_root;self.tmp.cleanup()
    def quality_service(self,keys=None):
        keys=keys or ['qwen3-8b'];service,client=self.make_service(models=keys)
        configs={key:{'config':{**client.original,'contextLength':4096,'gpu':{'ratio':.25+i*.01}}} for i,key in enumerate(keys)}
        self.profile_bytes=json.dumps(configs).encode();(agent.ROOT/'recommendations.json').write_bytes(self.profile_bytes)
        (agent.ROOT/'recommended.json').write_text('{"keep":"hardware result"}')
        rest=service.rest;self.calls=[]
        def quality_rest(path,body=None):
            if body is None or path.endswith('/unload'):return rest(path,body)
            self.assertEqual(path,'/v1/chat/completions','Quality must not rerun GPU probes')
            self.assertNotIn('SECRET_FACIT',json.dumps(body));self.calls.append(body)
            return {'choices':[{'message':{'content':json.dumps({'ready':True} if body['max_tokens']==256 else {'count':6,'status':'okänt'})},'finish_reason':'stop'}],'usage':{'prompt_tokens':50,'completion_tokens':20,'completion_tokens_details':{'reasoning_tokens':0}},'stats':{'tokens_per_second':40}}
        service.rest=quality_rest
        return service,client
    def test_saved_profile_used_history_saved_hardware_recommendations_unchanged(self):
        service,client=self.quality_service();service.run_quality('qwen3-8b',self.suite)
        self.assertEqual(service.job['status'],'complete');self.assertEqual(service.job['quality']['score'],100);self.assertTrue(service.job['quality']['comparable'])
        self.assertEqual(len(client.loads),1);self.assertEqual(client.loads[0]['gpu']['ratio'],.25);self.assertEqual(service.job['selectedConfig']['numExperts'],8)
        self.assertEqual((agent.ROOT/'recommendations.json').read_bytes(),self.profile_bytes);self.assertEqual(json.loads((agent.ROOT/'recommended.json').read_text()),{'keep':'hardware result'})
        self.assertEqual(service.history_snapshot()[0]['task'],'quality');self.assertEqual(len(self.calls),3);self.assertTrue(client.closed)
    def test_quality_queue_ejects_prior_models_and_uses_each_saved_profile(self):
        keys=['qwen3-8b','qwen-27b'];service,client=self.quality_service(keys);service.job=None
        service.start_queue(keys,4096,suite=suite_fixture());self.await_queue(service)
        job=service.snapshot();self.assertEqual(job['queue']['status'],'complete');self.assertEqual(len(job['queue']['records']),2)
        self.assertEqual([r['quality']['score'] for r in job['queue']['records']],[100,100]);self.assertEqual([c['gpu']['ratio'] for c in client.loads],[.25,.26])
        self.assertEqual(sum(e[0]=='eject' for e in client.events),2);self.assertEqual(client.handle.key,'qwen-27b');self.assertEqual((agent.ROOT/'recommendations.json').read_bytes(),self.profile_bytes)
    def await_queue(self,service):
        deadline=time.monotonic()+5
        while not service.snapshot().get('finished') and time.monotonic()<deadline:time.sleep(.01)
        self.assertTrue(service.snapshot()['finished'])
    def test_missing_saved_profile_queue_rejected_before_eject(self):
        service,client=self.quality_service(['qwen3-8b','qwen-27b']);(agent.ROOT/'recommendations.json').write_text('{}');service.job=None
        service.start_queue(['qwen3-8b','qwen-27b'],4096,suite=suite_fixture());self.await_queue(service)
        self.assertEqual(service.snapshot()['queue']['status'],'error');self.assertFalse(client.loads);self.assertFalse(client.events);self.assertEqual(client.handle.identifier,'original')
    def test_technical_request_errors_not_ranked_and_original_profile_restored(self):
        service,client=self.quality_service();rest=service.rest
        def fail(path,body=None):
            if body and body.get('max_tokens')==512:raise urllib.error.HTTPError('local',400,'context',{},io.BytesIO(b'context too small'))
            return rest(path,body)
        service.rest=fail;service.run_quality('qwen3-8b',self.suite)
        self.assertEqual(service.job['status'],'error');self.assertFalse(service.job['quality']['comparable']);self.assertEqual(service.job['restoration'],'restored');self.assertEqual(client.handle.config,client.original)

    def test_reasoning_exhaustion_is_unscored_saved_and_restores_profile(self):
        service,client=self.quality_service();rest=service.rest;self.suite['maxTokens']=2048
        def limited(path,body=None):
            if body and body.get('max_tokens')==2048:
                return {'choices':[{'message':{'content':''},'finish_reason':'length'}],'usage':{'prompt_tokens':1200,'completion_tokens':2048,'completion_tokens_details':{'reasoning_tokens':2048}}}
            return rest(path,body)
        service.rest=limited;service.run_quality('qwen3-8b',self.suite)
        self.assertEqual(service.job['status'],'error');self.assertFalse(service.job['quality']['comparable']);self.assertIsNone(service.job['quality']['score']);self.assertEqual(service.job['quality']['tokenLimited'],2)
        self.assertEqual(service.job['restoration'],'restored');self.assertEqual(client.handle.config,client.original)
        self.assertIn('tokengränsen 2048',service.job['message'])
        row=service.history_snapshot()[0]['results'][0];self.assertIsNone(row['score']);self.assertIsNone(row['criticalFailures']);self.assertEqual(row['checks'],[]);self.assertEqual(row['reasoningTokens'],2048)
        self.assertEqual((agent.ROOT/'recommendations.json').read_bytes(),self.profile_bytes);self.assertEqual(json.loads((agent.ROOT/'recommended.json').read_text()),{'keep':'hardware result'})
    def test_stop_restores_and_lost_contact_does_not_send_more_mutations(self):
        for lost in (False,True):
            service,client=self.quality_service();rest=service.rest
            def stop_or_lose(path,body=None):
                if body and body.get('max_tokens')==512:
                    if lost:raise agent.Uncertain('lost transport')
                    service.stop.set()
                return rest(path,body)
            service.rest=stop_or_lose;service.run_quality('qwen3-8b',self.suite)
            self.assertFalse(service.job['quality']['comparable']);self.assertEqual(service.job['restoration'],'unknown' if lost else 'restored')
            self.assertEqual(len(client.loads),1 if lost else 2)
    def test_extra_model_stops_quality_queue_before_next_model(self):
        service,client=self.quality_service(['qwen3-8b','qwen-27b','foreign']);rest=service.rest
        def extra(path,body=None):
            result=rest(path,body)
            if body and body.get('max_tokens')==256:client.extras={'foreign':'foreign-id'}
            return result
        service.rest=extra;service.job=None;service.start_queue(['qwen3-8b','qwen-27b'],4096,suite=suite_fixture());self.await_queue(service)
        self.assertEqual(service.snapshot()['queue']['status'],'error');self.assertTrue(service.job['isolationFailed']);self.assertFalse(any(e==('load','qwen-27b') for e in client.events))
    def test_vram_measurement_loss_and_unsafe_profile_are_technical_failures(self):
        for loss in (False,True):
            service,client=self.quality_service();reads=[0]
            def gpu():
                reads[0]+=1
                if loss and reads[0]>1:return None
                return {'name':'RTX','freeMiB':500 if loss else 100,'usedMiB':7692 if loss else 8092,'totalMiB':8192}
            service.gpu_reader=gpu;service.run_quality('qwen3-8b',self.suite)
            self.assertEqual(service.job['status'],'error');self.assertFalse(service.job['quality']['comparable']);self.assertEqual(service.job['restoration'],'restored')
    def test_authenticated_http_dispatch_rejects_invalid_file_and_runs_quality(self):
        service,client=self.quality_service();service.job=None
        server=agent.AgentServer(('127.0.0.1',0),service);threading.Thread(target=server.serve_forever,daemon=True).start()
        try:
            def request(body):
                return urllib.request.Request(server.origin+'/agent/optimize',data=json.dumps(body).encode(),headers={'Authorization':'Bearer secret','Origin':server.origin,'Content-Type':'application/json'})
            with self.assertRaises(urllib.error.HTTPError) as error:urllib.request.urlopen(request({'task':'quality','model':'qwen3-8b','suite':{}}))
            self.assertEqual(error.exception.code,400);self.assertFalse(client.loads)
            with urllib.request.urlopen(request({'task':'quality','model':'qwen3-8b','suite':suite_fixture()})) as response:self.assertEqual(response.status,202)
            self.await_queue(service)
            with urllib.request.urlopen(urllib.request.Request(server.origin+'/agent/job',headers={'Authorization':'Bearer secret'})) as response:
                job=json.load(response);self.assertEqual(job['task'],'quality');self.assertEqual(job['status'],'complete');self.assertEqual(job['quality']['score'],100)
        finally:server.shutdown();server.server_close()

if __name__=='__main__':unittest.main()
