import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'windows-agent'))
import campaign
from telemetry import HardwareGuard


class CampaignTest(unittest.TestCase):
    def setup_supervisor(self, directory):
        root = Path(directory)
        (root / 'plan.json').write_text(json.dumps({'maxCalls': 90, 'maxSeconds': 21600, 'steps': []}))
        return campaign.Supervisor(root)

    def test_stop_interrupts_a_real_blocked_child_and_preserves_signal(self):
        with tempfile.TemporaryDirectory() as directory:
            supervisor = self.setup_supervisor(directory)
            script = Path(directory) / 'blocked.py'
            script.write_text('import time\ntime.sleep(300)\n')
            process = supervisor.spawn([script], Path(directory) / 'log.txt')
            (Path(directory) / 'STOP').write_text('explicit stop')
            try:
                with self.assertRaisesRegex(InterruptedError, 'User STOP'):
                    supervisor.monitor(process)
            finally: supervisor.cleanup(None)
            process.wait(timeout=5)
            self.assertIsNotNone(process.poll())
            self.assertTrue((Path(directory) / 'STOP').exists())

    def test_expired_deadline_interrupts_a_hung_call_independently_of_http(self):
        with tempfile.TemporaryDirectory() as directory:
            supervisor = self.setup_supervisor(directory)
            supervisor.state['deadlineUtc'] = '2000-01-01T00:00:00+00:00'
            with self.assertRaisesRegex(InterruptedError, 'deadline'):
                supervisor.monitor(object())

    def test_resume_skips_finished_steps_and_keeps_interrupted_attempts(self):
        with tempfile.TemporaryDirectory() as directory:
            supervisor = self.setup_supervisor(directory)
            supervisor.state['attempts'] = [{'stepId': 'done', 'status': 'complete'},
                {'stepId': 'failed', 'status': 'error'}, {'stepId': 'retry', 'status': 'interrupted'}]
            supervisor.save()
            resumed = campaign.Supervisor(directory)
            resumed.plan['steps'] = [{'id': key} for key in ('done', 'failed', 'retry')]
            called = []
            with patch.object(campaign, 'ROOT', Path(directory)), patch.object(campaign, 'empty_baseline'), \
                 patch.object(campaign, 'file_hash', return_value='unchanged'), patch.object(campaign, 'keep_awake'), \
                 patch.object(campaign, 'HardwareGuard') as guard, patch.object(campaign, 'export'), \
                 patch.object(resumed, 'step', side_effect=lambda spec: called.append(spec['id'])):
                guard.return_value.summary.return_value = {}
                guard.return_value.fault = None
                resumed.run()
            self.assertEqual(called, ['retry'])
            self.assertEqual(resumed.state['attempts'][2]['status'], 'interrupted')

    def test_failed_or_unknown_attempts_still_consume_call_budget(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'attempts/aborted'
            path.mkdir(parents=True)
            (path / 'requests.jsonl').write_text('{"attempt":1}\n{"attempt":2}\n')
            self.assertEqual(campaign.request_count(directory), 2)

    def test_exclusive_lock_released_after_owner_exits(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'lock'
            with campaign.RunLock(path):
                with self.assertRaisesRegex(RuntimeError, 'Another campaign'):
                    with campaign.RunLock(path): pass
            with campaign.RunLock(path): pass

    def test_invalid_or_stale_telemetry_stops_parent_monitor(self):
        with tempfile.TemporaryDirectory() as directory:
            supervisor = self.setup_supervisor(directory)
            def bad_reader(_): raise ValueError('CPU temperature missing, invalid, or stale')
            guard = HardwareGuard('missing', Path(directory) / 'telemetry.jsonl',
                lambda reason: setattr(supervisor, 'cancel_reason', 'Safety stop: ' + reason), reader=bad_reader)
            supervisor.guard = guard
            with self.assertRaises(ValueError): guard.sample()
            with self.assertRaisesRegex(InterruptedError, 'Safety stop.*stale'):
                supervisor.monitor(object())

    def test_initial_guard_failure_is_retained_even_before_first_sample(self):
        with tempfile.TemporaryDirectory() as directory:
            stops = []
            def stale(_): raise ValueError('CPU temperature missing, invalid, or stale')
            guard = HardwareGuard('missing', Path(directory) / 'telemetry.jsonl', stops.append, reader=stale)
            with self.assertRaisesRegex(ValueError, 'stale'): guard.start()
            self.assertEqual(guard.summary()['samples'], 0)
            self.assertIn('stale', guard.summary()['safetyStop'])
            self.assertEqual(len(stops), 1)
            self.assertIn('stale', (Path(directory) / 'telemetry.jsonl').read_text())

    def test_legacy_child_with_initial_read_failure_stops_the_queue(self):
        child = {'status': 'error', 'error': 'CPU temperature missing, invalid, or stale',
                 'telemetry': {'samples': 0, 'safetyStop': None}}
        with self.assertRaisesRegex(InterruptedError, 'never verified'):
            campaign.Supervisor.verify_worker_safety(child)

    def test_loader_safety_fault_is_not_an_isolated_model_load_error(self):
        with self.assertRaisesRegex(campaign.TelemetryError, 'stale CPU'):
            campaign.Supervisor.verify_loader_safety({'status': 'error', 'telemetry': {'safetyStop': 'stale CPU'}})
        campaign.Supervisor.verify_loader_safety({'status': 'error', 'error': 'Model checksum mismatch'})

    def test_parent_preflight_failure_saves_stopped_status_without_spawning_models(self):
        with tempfile.TemporaryDirectory() as directory:
            supervisor = self.setup_supervisor(directory)
            with patch.object(campaign, 'ROOT', Path(directory)), \
                 patch.object(campaign, 'file_hash', return_value='unchanged'), \
                 patch.object(campaign, 'empty_baseline', side_effect=campaign.TelemetryError('stale CPU')), \
                 patch.object(campaign, 'keep_awake'), patch.object(campaign, 'export'), \
                 patch.object(supervisor, 'spawn') as spawn:
                supervisor.run()
            spawn.assert_not_called()
            self.assertEqual(supervisor.state['status'], 'stopped')
            self.assertIn('stale CPU', supervisor.state['stopReason'])


if __name__ == '__main__': unittest.main()
