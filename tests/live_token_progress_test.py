from datetime import datetime, timedelta
import os
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'windows-agent'))
from live_status import lmstudio_progress, strata_progress


class TokenProgressTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'server.log'
        self.when = datetime(2026, 10, 17, 18, 0, 0)
        self.base = self.when.timestamp()
        self.text = (
            f'[{self.when:%Y-%m-%d %H:%M:%S}][INFO][active-model] Running chat completion on conversation with 2 messages.\n'
            'SECRET PROMPT CONTENT MUST NOT BE RETURNED\n'
            f'[{self.when:%Y-%m-%d %H:%M:%S}][DEBUG] slot launch_slot_: id 1 | task 12 | processing task\n'
            f'[{self.when + timedelta(seconds=2):%Y-%m-%d %H:%M:%S}][DEBUG] slot print_timing: id 1 | task 12 | n_gen = 23, tg = 4.25 t/s, tg_3s = 4.0 t/s\n')

    def parse(self, extra='', checkpoint=None, now=None):
        self.path.write_text(self.text + extra, encoding='utf-8')
        return lmstudio_progress(self.path, 'active-model', self.base if checkpoint is None else checkpoint,
                                 self.base + 5 if now is None else now)

    def test_current_request_returns_counters_without_prompt_text(self):
        result = self.parse()
        self.assertEqual(result['generatedTokens'], 23)
        self.assertEqual(result['tokensPerSecond'], 4.25)
        self.assertNotIn('SECRET', str(result))

    def test_different_task_does_not_overwrite_active_request_progress(self):
        extra = f'[{self.when + timedelta(seconds=3):%Y-%m-%d %H:%M:%S}][DEBUG] slot print_timing: id 2 | task 17 | n_gen = 900, tg = 50.0 t/s\n'
        self.assertEqual(self.parse(extra)['generatedTokens'], 23)

    def test_other_model_or_old_request_never_claims_current_progress(self):
        extra = f'[{self.when:%Y-%m-%d %H:%M:%S}][INFO][other-model] Running chat completion on conversation with 2 messages.\n'
        self.assertIsNone(self.parse(extra))
        self.assertIsNone(self.parse(checkpoint=self.base + 30))

    def test_old_or_unavailable_log_is_not_live_progress(self):
        self.assertIsNone(self.parse(now=self.base + 30))
        self.path.unlink()
        self.assertIsNone(lmstudio_progress(self.path, 'active-model', self.base, self.base + 5))


class StrataTokenProgressTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'server.log'
        self.path.write_text('PRIVATE PROMPT MUST NOT BE RETURNED\n[strata] thinking: 170 of budget 6144 (max 8192) tokens, 17.0 tok/s, 10 s\n', encoding='utf-8')
        os.utime(self.path, (1010, 1010))

    def test_current_request_exposes_only_counters(self):
        result = strata_progress(self.path, 1000, 8192, 1011)
        self.assertEqual(result['generatedTokens'], 170)
        self.assertTrue(result['reasoningOnly'])
        self.assertNotIn('PRIVATE', str(result))

    def test_previous_request_and_different_budget_are_hidden(self):
        self.assertIsNone(strata_progress(self.path, 1005, 8192, 1011))
        self.assertIsNone(strata_progress(self.path, 1000, 4096, 1011))

    def test_stale_missing_or_future_log_is_hidden(self):
        self.assertIsNone(strata_progress(self.path, 1000, 8192, 1030))
        self.assertIsNone(strata_progress(self.path, 1000, 8192, 1009))
        self.path.unlink()
        self.assertIsNone(strata_progress(self.path, 1000, 8192, 1011))

    def test_completed_request_does_not_keep_its_thinking_counter(self):
        with self.path.open('a', encoding='utf-8') as stream:
            stream.write('[strata] thinking complete\n')
        os.utime(self.path, (1010, 1010))
        self.assertIsNone(strata_progress(self.path, 1000, 8192, 1011))


if __name__ == '__main__': unittest.main()
