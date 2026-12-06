import copy
import json
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch
import urllib.request

PROJECT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT / 'windows-agent' if (PROJECT / 'windows-agent').is_dir() else PROJECT))
import agent
from quality import model_payload, reasoning_error, validate_suite


CASE = {'id': 'ready', 'name': 'Ready', 'system': 'Return JSON.',
        'prompt': 'Return {"ready":true}.', 'weight': 1,
        'schema': {'type': 'object', 'properties': {'ready': {'type': 'boolean'}},
                   'required': ['ready'], 'additionalProperties': False},
        'rubric': [{'kind': 'equals', 'path': '/ready', 'expected': True,
                    'label': 'Ready', 'critical': True}]}
SUITE = {'format': 'ai-kontroll-quality-v1', 'id': 'smoke', 'name': 'Smoke',
         'repeats': 1, 'maxTokens': 128, 'cases': [CASE]}
KEY = 'test/qwen'
CONFIG = {'contextLength': 8192, 'gpu': {'ratio': .28}, 'evalBatchSize': 256}


class QualityReasoningTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.root_patch = patch.object(agent, 'ROOT', self.root)
        self.root_patch.start()
        self.addCleanup(self.root_patch.stop)
        self.awake_patch = patch.object(agent, 'keep_awake', return_value=False)
        self.awake_patch.start()
        self.addCleanup(self.awake_patch.stop)
        (self.root / 'checks.json').write_text('[]', encoding='utf-8')
        self.saved = {KEY: {'config': CONFIG}}
        (self.root / 'recommendations.json').write_text(json.dumps(self.saved), encoding='utf-8')
        self.suite = validate_suite(SUITE)
        self.service = agent.Service('http://unused.invalid', 'test-only', gpu_reader=lambda: None)
        self.handle = Mock()
        self.handle.identifier = KEY
        self.handle.get_load_config.return_value = CONFIG
        self.loaded = True
        self.handle.unload.side_effect = lambda: setattr(self, 'loaded', False)
        self.client = Mock()
        self.client.llm.model.return_value = self.handle
        def load(*args, **kwargs):
            self.loaded = True
            return self.handle
        self.client.llm.load_new_instance.side_effect = load
        self.service.client = Mock(return_value=self.client)
        self.options = ['off', 'on']
        self.responses = [0, 0]
        self.requests = []
        self.service.rest = self.rest
        self.service.job = {'id': 'test-run', 'model': KEY, 'date': '2026-10-11',
                            'status': 'running', 'results': []}

    def inventory(self):
        return {'models': [{'key': KEY, 'type': 'llm', 'format': 'gguf',
                           'capabilities': {'reasoning': {'allowed_options': self.options, 'default': 'on'}},
                           'loaded_instances': [{'id': KEY}] if self.loaded else []}]}

    def rest(self, path, body=None):
        if path == '/api/v1/models': return self.inventory()
        self.assertEqual(path, '/v1/chat/completions')
        self.requests.append(copy.deepcopy(body))
        tokens = self.responses.pop(0)
        usage = {'prompt_tokens': 34, 'completion_tokens': 6}
        if tokens is not None: usage['completion_tokens_details'] = {'reasoning_tokens': tokens}
        return {'choices': [{'message': {'content': '{"ready":true}', 'reasoning_content': ''},
                             'finish_reason': 'stop'}], 'usage': usage}

    def test_off_applies_to_warmup_and_cases_and_is_archived_and_exported(self):
        original = copy.deepcopy(self.suite)
        self.service.run_quality(KEY, self.suite, 'off')
        job = self.service.snapshot()
        self.assertEqual(job['status'], 'complete')
        self.assertTrue(job['quality']['comparable'])
        self.assertEqual(job['selectedConfig'], CONFIG)
        self.assertEqual(self.client.llm.load_new_instance.call_args.kwargs['config'], CONFIG)
        self.assertEqual(job['protocol'], 'quality-v1-schema-off-reasoning')
        self.assertEqual(job['generation']['reasoning_effort'], 'none')
        self.assertEqual([r['max_tokens'] for r in self.requests], [256, 128])
        for payload, response in zip(self.requests, [job['warmup'], job['results'][0]]):
            self.assertEqual(payload['reasoning_effort'], 'none')
            self.assertEqual(payload['response_format']['type'], 'json_schema')
            self.assertNotIn('rubric', json.dumps(payload))
            self.assertTrue(response['reasoningVerified'])
            self.assertEqual(response['requestSettings'], {k: v for k, v in payload.items() if k != 'messages'})
        self.assertEqual(self.suite, original)
        self.assertEqual(json.loads((self.root / 'recommendations.json').read_text()), self.saved)
        self.assertEqual(json.loads((self.root / 'test-history.json').read_text())[0]['reasoning'], 'off')
        report = self.service.export_report()
        self.assertEqual(report['runs'][0]['generation'], job['generation'])
        self.assertEqual(report['runs'][0]['reasoningCapabilities']['default'], 'on')
        self.assertEqual(len(list((self.root / 'history' / 'runs').glob('*.json'))), 1)

    def test_default_preserves_existing_protocol_and_payload(self):
        self.responses = [17, 17]
        self.service.run_quality(KEY, self.suite)
        job = self.service.snapshot()
        self.assertEqual(job['status'], 'complete')
        self.assertEqual(job['protocol'], 'quality-v1-schema-default-reasoning')
        self.assertTrue(all('reasoning_effort' not in p for p in self.requests))
        self.assertNotIn('reasoningVerified', job['results'][0])

    def test_unsupported_off_stops_before_model_change(self):
        for options in (['on'], []):
            with self.subTest(options=options):
                self.options = options
                self.service.run_quality(KEY, self.suite, 'off')
                self.assertEqual(self.service.snapshot()['status'], 'error')
                self.client.llm.load_new_instance.assert_not_called()
                self.handle.unload.assert_not_called()
                self.assertEqual(self.requests, [])

    def test_ignored_or_unverifiable_off_stops_at_warmup_and_restores(self):
        for tokens in (12, None):
            with self.subTest(tokens=tokens):
                self.responses = [tokens, 0]
                self.requests = []
                self.service.run_quality(KEY, self.suite, 'off')
                job = self.service.snapshot()
                self.assertEqual(job['status'], 'error')
                self.assertFalse(job['quality']['comparable'])
                self.assertFalse(job['warmup']['reasoningVerified'])
                self.assertEqual(job['results'], [])
                self.assertEqual(len(self.requests), 1)
                self.assertEqual(job['restoration'], 'restored')

    def test_reasoning_reappearing_in_a_case_keeps_evidence_and_excludes_run(self):
        self.responses = [0, 9]
        self.service.run_quality(KEY, self.suite, 'off')
        job = self.service.snapshot()
        self.assertEqual(job['status'], 'error')
        self.assertFalse(job['quality']['comparable'])
        self.assertFalse(job['results'][0]['reasoningVerified'])
        self.assertEqual(job['results'][0]['reasoningTokens'], 9)
        self.assertTrue(job['results'][0]['error'])
        self.assertEqual(job['restoration'], 'restored')

    def test_entire_queue_checks_reasoning_before_ejecting(self):
        other = 'test/always-thinking'
        (self.root / 'recommendations.json').write_text(json.dumps({**self.saved, other: {'config': CONFIG}}))
        inventory = self.inventory()
        inventory['models'].append({'key': other, 'type': 'llm', 'format': 'gguf',
                                   'capabilities': {'reasoning': {'allowed_options': ['on']}}})
        self.service.rest = Mock(return_value=inventory)
        self.service.eject_all = Mock()
        self.service.queue = {'id': 'queue', 'finished': False, 'records': []}
        self.service.run_queue([KEY, other], 8192, suite=self.suite, reasoning='off')
        self.assertEqual(self.service.queue['status'], 'error')
        self.service.eject_all.assert_not_called()
        self.client.llm.load_new_instance.assert_not_called()

    def test_invalid_selection_cannot_start_thread(self):
        for method, model in ((self.service.start, KEY), (self.service.start_queue, [KEY])):
            with patch.object(agent.threading, 'Thread') as thread:
                with self.assertRaises(ValueError): method(model, 8192, suite=SUITE, reasoning='low')
                with self.assertRaises(ValueError): method(model, 8192, reasoning='off')
                thread.assert_not_called()

    def test_default_and_off_headers_share_suite_hash_but_not_protocol(self):
        default = self.service.quality_header(self.suite)
        off = self.service.quality_header(self.suite, 'off')
        self.assertEqual(default['suite']['hash'], off['suite']['hash'])
        self.assertNotEqual(default['protocol'], off['protocol'])
        self.assertNotEqual(default['reasoning'], off['reasoning'])

    def test_http_route_forwards_off_for_single_model_and_queue(self):
        server = agent.AgentServer(('127.0.0.1', 0), self.service)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for selection, method in (({'model': KEY}, 'start'), ({'models': [KEY]}, 'start_queue')):
                with self.subTest(method=method), patch.object(self.service, method, return_value='accepted') as start:
                    body = {'task': 'quality', 'suite': SUITE, 'reasoning': 'off', **selection}
                    request = urllib.request.Request(server.origin + '/agent/optimize',
                        data=json.dumps(body).encode(), headers={'Content-Type': 'application/json', 'X-Bridge-Token': 'test-only'})
                    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=3) as response:
                        self.assertEqual(response.status, 202)
                    self.assertEqual(start.call_args.args[-1], 'off')
                    self.assertEqual(start.call_args.args[-2], SUITE)
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                urllib.request.Request(server.origin + '/api/v1/models', headers={'X-Bridge-Token': 'test-only'}), timeout=3) as response:
                self.assertTrue(json.load(response)['windows_agent']['qualityReasoning'])
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)
        self.client.llm.load_new_instance.assert_not_called()

    def test_start_propagates_selection_to_worker_without_running_a_model(self):
        for method, selection, worker in ((self.service.start, KEY, self.service.run_quality),
                                          (self.service.start_queue, [KEY], self.service.run_queue)):
            with self.subTest(worker=worker.__name__), patch.object(agent.threading, 'Thread') as thread:
                self.service.job = None
                method(selection, 8192, suite=SUITE, reasoning='off')
                self.assertEqual(thread.call_args.kwargs['target'], worker)
                self.assertEqual(thread.call_args.kwargs['args'][-1], 'off')
                self.assertEqual(self.service.snapshot()['reasoning'], 'off')
        self.client.llm.load_new_instance.assert_not_called()

    def test_old_result_and_backup_survive_new_off_run(self):
        old = {'id': 'old', 'model': KEY, 'task': 'quality', 'date': '2026-10-10',
               'protocol': 'quality-v1-schema-default-reasoning', 'reasoning': 'default',
               'results': [{'text': 'older answer', 'reasoningTokens': 4096}]}
        self.service.history = [copy.deepcopy(old)]
        (self.root / 'test-history.json').write_text(json.dumps([old]))
        self.service.run_quality(KEY, self.suite, 'off')
        saved = json.loads((self.root / 'test-history.json').read_text())
        self.assertEqual(saved[1], old)
        self.assertEqual(json.loads((self.root / 'test-history.json.bak').read_text()), [old])
        self.assertIn(old, [json.loads(p.read_text('utf-8')) for p in (self.root / 'history' / 'runs').glob('*.json')])

    def test_visible_reasoning_is_rejected_even_when_counter_is_zero(self):
        self.assertTrue(reasoning_error({'reasoningTokens': 0, 'reasoningCharacters': 10}, 'off'))
        self.assertIsNone(reasoning_error({'reasoningTokens': 0}, 'off'))
        self.assertTrue(reasoning_error({'reasoningTokens': False}, 'off'))

    def add_working_profile(self):
        config = copy.deepcopy(CONFIG)
        config['gpu']['ratio'] = .25
        profile = {'name': 'Qwen safer GPU 25%', 'config': config,
                   'generation': {'temperature': 0, 'seed': 42, 'maxTokens': 128,
                                  'reasoning': 'off', 'outputMode': 'schema'}}
        (self.root / 'working-profiles.json').write_text(json.dumps({KEY: {'safe25': profile}}), encoding='utf-8')
        return config

    def test_named_profile_is_loaded_verified_and_exported_without_changing_original(self):
        config = self.add_working_profile()
        self.handle.get_load_config.return_value = config
        self.service.run_quality(KEY, self.suite, 'off', 'safe25')
        job = self.service.snapshot()
        self.assertEqual(job['status'], 'complete')
        self.assertEqual(self.client.llm.load_new_instance.call_args.kwargs['config'], config)
        self.assertEqual(job['selectedConfig']['gpu']['ratio'], .25)
        self.assertEqual(job['workingProfile']['id'], 'safe25')
        self.assertEqual(self.service.export_report()['runs'][0]['workingProfile'], job['workingProfile'])
        self.assertEqual(json.loads((self.root / 'recommendations.json').read_text()), self.saved)

    def test_missing_named_profile_never_falls_back_or_changes_model(self):
        self.add_working_profile()
        self.service.run_quality(KEY, self.suite, 'off', 'deleted')
        self.assertEqual(self.service.snapshot()['status'], 'error')
        self.assertIn('saknas', self.service.snapshot()['message'])
        self.client.llm.load_new_instance.assert_not_called()
        self.handle.unload.assert_not_called()
        self.assertEqual(self.requests, [])

    def test_profile_budget_and_reasoning_mismatch_stop_before_thread(self):
        self.add_working_profile()
        self.service.job = None
        for suite, reasoning in ((SUITE, 'default'), ({**SUITE, 'maxTokens': 4096}, 'off')):
            with patch.object(agent.threading, 'Thread') as thread:
                with self.assertRaises(ValueError):
                    self.service.start(KEY, 8192, suite=suite, reasoning=reasoning, working_profile_id='safe25')
                thread.assert_not_called()

    def test_named_selection_reaches_worker_and_profile_inventory(self):
        self.add_working_profile()
        self.service.job = None
        with patch.object(agent.threading, 'Thread') as thread:
            self.service.start(KEY, 8192, suite=SUITE, reasoning='off', working_profile_id='safe25')
            self.assertEqual(thread.call_args.kwargs['args'][-2:], ('off', 'safe25'))
        option = self.service.working_profile_options()[KEY][0]
        self.assertEqual(option['id'], 'safe25')
        self.assertEqual(option['config']['gpu']['ratio'], .25)

    def test_http_named_profile_selection_and_queue_rejection(self):
        self.add_working_profile()
        server = agent.AgentServer(('127.0.0.1', 0), self.service)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            body = {'task': 'quality', 'suite': SUITE, 'reasoning': 'off', 'model': KEY, 'workingProfileId': 'safe25'}
            with patch.object(self.service, 'start', return_value='accepted') as start:
                request = urllib.request.Request(server.origin + '/agent/optimize', data=json.dumps(body).encode(), headers={'X-Bridge-Token': 'test-only'})
                with opener.open(request, timeout=3) as response: self.assertEqual(response.status, 202)
                self.assertEqual(start.call_args.args[-1], 'safe25')
            del body['model'];body['models'] = [KEY]
            with patch.object(self.service, 'start_queue') as queue:
                request = urllib.request.Request(server.origin + '/agent/optimize', data=json.dumps(body).encode(), headers={'X-Bridge-Token': 'test-only'})
                with self.assertRaises(urllib.error.HTTPError) as error: opener.open(request, timeout=3)
                self.assertEqual(error.exception.code, 400)
                queue.assert_not_called()
        finally:
            server.shutdown();server.server_close();thread.join(timeout=2)


if __name__ == '__main__': unittest.main()
