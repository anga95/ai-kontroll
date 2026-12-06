import importlib.util
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'windows-agent'))
import live_status
from reporting import atomic_json


class LiveStatusTest(unittest.TestCase):
    def test_stability_view_separates_failed_requests_from_valid_but_wrong_answers(self):
        rows = [{'strictJson': True, 'criticalFailures': 1},
                {'strictJson': False, 'error': 'schema rejected', 'criticalFailures': 6},
                {'strictJson': True, 'criticalFailures': 0}]
        self.assertEqual(live_status.stability_response_checks(rows),
                         {'attempted': 3, 'validJson': 2, 'failedAttempts': 1, 'criticalFailuresInValidAnswers': 1})

    def test_repeated_control_failures_are_counted_per_attempt_and_pending_is_not_a_failure(self):
        self.assertEqual(live_status.stability_response_checks([])['failedAttempts'], 0)
        rows = [{'strictJson': True, 'criticalFailures': 1}] * 2
        self.assertEqual(live_status.stability_response_checks(rows)['criticalFailuresInValidAnswers'], 2)

    def test_viewer_closes_the_file_before_parsing_the_document(self):
        with tempfile.TemporaryDirectory() as directory:
            current = Path(directory) / 'current.json'
            replacement = Path(directory) / 'replacement.json'
            current.write_text('{"value":"old"}', encoding='utf-8')
            replacement.write_text('{"value":"new"}', encoding='utf-8')
            loads = json.loads
            def replace_during_parse(document):
                replacement.replace(current)
                return loads(document)
            with patch.object(live_status.json, 'loads', side_effect=replace_during_parse):
                self.assertEqual(live_status.read_json(current), {'value': 'old'})
            self.assertEqual(json.loads(current.read_text()), {'value': 'new'})

    @unittest.skipUnless(os.name == 'nt', 'Windows file-sharing semantics')
    def test_result_publication_survives_a_brief_windows_reader_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            current = Path(directory) / 'current.json'
            current.write_text('{"value":"old"}', encoding='utf-8')
            reader = current.open('r')
            timer = threading.Timer(.1, reader.close)
            timer.start()
            try: atomic_json(current, {'value': 'new'})
            finally:
                timer.join()
                reader.close()
            self.assertEqual(json.loads(current.read_text()), {'value': 'new'})


if __name__ == '__main__': unittest.main()
