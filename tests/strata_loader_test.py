import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'windows-agent'))
import strata_loader


class StrataLoaderTest(unittest.TestCase):
    def test_bad_checksum_records_failure_without_contacting_or_loading_model_servers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'Strata').mkdir()
            (root / 'Strata/config.json').write_text('{}')
            weights = root / 'weights.gguf'
            weights.write_bytes(b'incorrect model bytes')
            spec = ('config.json', 0, 'pinned-revision', [{'path': weights, 'sha256': '0' * 64}])
            with patch.object(strata_loader, 'ROOT', root), patch.object(strata_loader, 'OUT', root / 'attempts'), \
                 patch.object(strata_loader, 'model_spec', return_value=spec), \
                 patch.object(sys, 'argv', ['strata_loader.py', '--profile', 'strata-iq2']), \
                 patch.object(strata_loader.requests, 'get') as request, \
                 patch.object(strata_loader, 'HardwareGuard') as guard, contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(strata_loader.main(), 1)
            request.assert_not_called()
            guard.assert_not_called()
            status = json.loads((root / 'attempts/status.json').read_text())
            self.assertEqual(status['profile'], 'strata-iq2')
            self.assertEqual(status['status'], 'error')
            self.assertIn('checksum differs', status['error'])
            saved = Path(status['resultDirectory']) / 'status.json'
            self.assertEqual(json.loads(saved.read_text()), status)


if __name__ == '__main__': unittest.main()
