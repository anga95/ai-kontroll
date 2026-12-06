import copy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import urllib.request
import urllib.error
import threading

sys.path.insert(0, str(Path(__file__).parent.parent / 'windows-agent'))
from reporting import atomic_json, build_report, response_diagnostics
from quality import validate_suite
from quality_test import suite_fixture
import agent


class ReportingTest(unittest.TestCase):
    def test_suite_snapshot_preserves_hash_when_default_values_were_omitted(self):
        original = suite_fixture()
        del original['maxTokens']; del original['repeats']
        checked = validate_suite(original)
        job = {'id': 'defaults', **agent.Service.quality_header(checked)}
        report = build_report([job])
        self.assertEqual(report['suites'][checked['hash']], original)
        self.assertEqual(report['missingSuiteHashes'], [])

    def test_context_exhaustion_is_distinct_from_requested_output_budget(self):
        row = {'input': 1921, 'output': 2175, 'reasoningTokens': 2175, 'text': '', 'finishReason': 'length'}
        result = response_diagnostics(row, 4096, 4096)
        self.assertEqual(result['status'], 'context_limit')
        self.assertEqual(result['availableOutputTokens'], 2175)
        self.assertTrue(result['reasoningOnly'])
        self.assertEqual(response_diagnostics(row, 8192, 2175)['status'], 'output_limit')
        self.assertEqual(response_diagnostics(row, 4096, 2175)['status'], 'context_and_output_limit')
        self.assertEqual(response_diagnostics(row)['status'], 'length_unknown')
        self.assertEqual(response_diagnostics({'text': '{}', 'finishReason': 'stop'}, 4096, 4096)['status'], 'answer_received')

    def test_export_preserves_raw_scores_and_attaches_only_matching_definitions(self):
        suite = validate_suite(suite_fixture())
        jobs = [{'id': 'one', 'task': 'quality', 'suite': {'hash': suite['hash']},
                 'token': 'DO_NOT_EXPORT', 'lm_token': 'DO_NOT_EXPORT', 'results': [
                     {'score': 0, 'finishReason': 'length', 'input': 1921, 'output': 2175, 'text': ''}],
                 'selectedConfig': {'contextLength': 4096}, 'maxTokens': 4096}]
        before = copy.deepcopy(jobs)
        report = build_report(jobs, 2.6, suite_fixture())
        self.assertEqual(jobs, before)
        self.assertNotIn('DO_NOT_EXPORT', json.dumps(report))
        self.assertEqual(report['missingSuiteHashes'], [])
        self.assertEqual(report['suites'][suite['hash']], suite_fixture())
        self.assertEqual(report['runs'][0]['results'][0]['score'], 0)
        self.assertEqual(report['runs'][0]['delivery']['counts'], {'context_limit': 1})
        changed = suite_fixture(); changed['maxTokens'] = 4096
        self.assertEqual(build_report(jobs, supplied_suite=changed)['missingSuiteHashes'], [suite['hash']])

    def test_failed_atomic_replace_keeps_previous_json_and_cleans_temp(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'result.json'
            atomic_json(path, {'old': 'åäö'})
            with patch('reporting.os.replace', side_effect=OSError('disk failure')):
                with self.assertRaises(OSError): atomic_json(path, {'new': True})
            self.assertEqual(json.loads(path.read_text()), {'old': 'åäö'})
            self.assertEqual(list(Path(directory).glob('*.tmp')), [])


class ArchiveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_root = agent.ROOT
        agent.ROOT = Path(self.tmp.name)
        (agent.ROOT / 'checks.json').write_text('[]')
    def tearDown(self):
        agent.ROOT = self.old_root
        self.tmp.cleanup()
    def service(self):
        return agent.Service('http://127.0.0.1:1234', 'SECRET', gpu_reader=lambda: None)

    def test_archive_retains_more_than_twenty_and_migrates_existing_jobs(self):
        service = self.service()
        for i in range(22):
            service.job = {'id': str(i), 'finished': True, 'date': str(i), 'task': 'quality'}
            service.save_history()
        self.assertEqual(len(service.history_snapshot()), 20)
        restarted = self.service()
        self.assertEqual(len(restarted.export_report()['runs']), 22)
        self.assertTrue((agent.ROOT / 'test-history.json.bak').exists())
        (agent.ROOT / 'history' / 'runs' / 'broken.json').write_bytes(b'\0')
        self.assertTrue(any('broken.json' in w for w in restarted.export_report()['warnings']))
        restarted.job = {'id': '../../escape', 'finished': True}
        restarted.save_history()
        self.assertEqual(len(list((agent.ROOT / 'history' / 'runs').glob('*.json'))), 24)

    def test_corrupt_history_recovers_backup_and_preserves_original_bytes(self):
        path = agent.ROOT / 'test-history.json'
        path.write_bytes(b'\0' * 30)
        atomic_json(path.with_suffix('.json.bak'), [{'id': 'backup', 'finished': True}])
        service = self.service()
        self.assertEqual(service.history_snapshot()[0]['id'], 'backup')
        self.assertTrue(service.export_report()['warnings'])
        service.job = {'id': 'new', 'finished': True}; service.save_history()
        copies = list(agent.ROOT.glob('test-history.corrupt-*.json'))
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].read_bytes(), b'\0' * 30)
        self.assertEqual(len(json.loads(path.read_text())), 2)

    def test_export_endpoint_requires_auth_and_never_calls_lm(self):
        service = self.service(); service.history = [{'id': 'fixture', 'finished': True}]
        service.rest = lambda *a: self.fail('Export must not call LM Studio')
        server = agent.AgentServer(('127.0.0.1', 0), service)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with self.assertRaises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(server.origin + '/agent/export')
            self.assertEqual(error.exception.code, 401)
            request = urllib.request.Request(server.origin + '/agent/export',
                data=json.dumps({'suite': suite_fixture()}).encode(),
                headers={'Authorization': 'Bearer SECRET', 'Content-Type': 'application/json'})
            with urllib.request.urlopen(request) as response:
                report = json.load(response)
            self.assertEqual(report['format'], 'ai-kontroll-report-v1')
            self.assertEqual(len(report['runs']), 1)
            self.assertEqual(len(report['suites']), 1)
            self.assertNotIn('Bearer SECRET', json.dumps(report))
        finally:
            server.shutdown(); server.server_close()
