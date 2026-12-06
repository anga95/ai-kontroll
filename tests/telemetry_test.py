import copy
import importlib.util
import json
from pathlib import Path
import sys
import unittest
import tempfile
from datetime import datetime, timezone, timedelta
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'windows-agent'))
import telemetry
from telemetry import parse_gpus, SafetyPolicy, HardwareGuard


class TelemetryTest(unittest.TestCase):
    def setUp(self):
        self.rows = 'GPU-a, RTX 3070 Ti, 8192, 7000, 1192, 60, 90, 200, 65\nGPU-b, RTX 3060 Ti, 8192, 7800, 392, 65, 85, 150, 60\n'
        self.reading = {'gpus': parse_gpus(self.rows), 'cpuTemperatureC': 65, 'ramAvailableMiB': 10000}

    def test_second_gpu_is_guarded_independently(self):
        policy = SafetyPolicy(['GPU-a', 'GPU-b'])
        policy.check(self.reading)
        self.reading['gpus'][1]['freeMiB'] = 383
        with self.assertRaisesRegex(ValueError, '3060'): policy.check(self.reading)

    def test_precise_utc_sample_is_valid_even_when_coarse_clock_lags(self):
        precise = datetime(2026, 10, 18, 12, 20, 59, 224000, tzinfo=timezone.utc)
        stamp = precise - timedelta(microseconds=712)
        class CoarseDateTime(datetime):
            @classmethod
            def now(cls, tz=None): return precise - timedelta(milliseconds=7.572)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cpu.json'
            path.write_text(json.dumps({'Timestamp': stamp.isoformat(), 'MaximumCelsius': 59, 'Temperatures': []}))
            with patch.object(telemetry, 'utc_now_precise', return_value=precise), \
                 patch.object(telemetry, 'datetime', CoarseDateTime), \
                 patch.object(telemetry, 'read_gpus', return_value=self.reading['gpus']):
                self.assertEqual(telemetry.read_hardware(path)['cpuTemperatureC'], 59)

    def test_precise_clock_keeps_strict_future_and_four_second_limits(self):
        precise = datetime(2026, 10, 18, 12, 20, 59, 224000, tzinfo=timezone.utc)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'cpu.json'
            with patch.object(telemetry, 'utc_now_precise', return_value=precise), \
                 patch.object(telemetry, 'read_gpus', return_value=self.reading['gpus']):
                for age in (-.001, 4.000001):
                    path.write_text(json.dumps({'Timestamp': (precise - timedelta(seconds=age)).isoformat(),
                                                'MaximumCelsius': 59, 'Temperatures': []}))
                    with self.assertRaisesRegex(telemetry.TelemetryError, 'ageSeconds'):
                        telemetry.read_hardware(path)
                path.write_text(json.dumps({'Timestamp': (precise - timedelta(seconds=4)).isoformat(),
                                            'MaximumCelsius': 59, 'Temperatures': []}))
                self.assertEqual(telemetry.read_hardware(path)['cpuTemperatureC'], 59)

    def test_missing_device_is_not_silently_ignored(self):
        policy = SafetyPolicy(['GPU-a', 'GPU-b'])
        self.reading['gpus'].pop()
        with self.assertRaisesRegex(ValueError, 'disappeared'): policy.check(self.reading)

    def test_temperature_duration_resets_after_cooling(self):
        now = [0]
        policy = SafetyPolicy(['GPU-a', 'GPU-b'], lambda: now[0])
        self.reading['cpuTemperatureC'] = 90
        policy.check(self.reading)
        now[0] = 4
        policy.check(self.reading)
        self.reading['cpuTemperatureC'] = 89
        policy.check(self.reading)
        now[0] = 5
        self.reading['cpuTemperatureC'] = 90
        policy.check(self.reading)
        now[0] = 10
        with self.assertRaisesRegex(ValueError, 'five seconds'): policy.check(self.reading)

    def test_missing_temperature_is_an_error(self):
        with self.assertRaises(ValueError): parse_gpus(self.rows.replace(', 65, 85', ', [N/A], 85'))

    def test_duplicate_device_id_is_an_error(self):
        with self.assertRaises(ValueError): parse_gpus(self.rows.replace('GPU-b', 'GPU-a'))

    def test_temperature_throttling_flags_and_clocks_are_not_utilization(self):
        rows = '\n'.join(row + ', 1500, 7000, P2, Not Active, Active' for row in self.rows.splitlines())
        gpu = parse_gpus(rows)[1]
        self.assertEqual(gpu['smClockMHz'], 1500)
        self.assertFalse(gpu['softwareThermalSlowdown'])
        self.assertTrue(gpu['hardwareThermalSlowdown'])

    def test_thermal_throttling_stops_even_when_core_temperature_is_below_limit(self):
        now = [0]
        policy = SafetyPolicy(['GPU-a', 'GPU-b'], lambda: now[0])
        self.reading['gpus'][1]['hardwareThermalSlowdown'] = True
        policy.check(self.reading)
        now[0] = 5
        with self.assertRaisesRegex(ValueError, 'thermal throttling'): policy.check(self.reading)

    def test_unsafe_sample_is_preserved_in_the_audit(self):
        self.reading['gpus'][1]['freeMiB'] = 383
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / 'samples.jsonl'
            stops = []
            guard = HardwareGuard('unused', log, stops.append, lambda path: copy.deepcopy(self.reading))
            guard.policy = SafetyPolicy(['GPU-a', 'GPU-b'])
            with self.assertRaises(ValueError): guard.sample()
            lines = log.read_text().splitlines()
            self.assertEqual(json.loads(lines[0])['gpus'][1]['freeMiB'], 383)
            self.assertIn('3060', json.loads(lines[1])['safetyStop'])
            self.assertEqual(guard.minimum_free['GPU-b'], 383)
            self.assertIn('3060', guard.summary()['safetyStop'])
            with self.assertRaises(ValueError): guard.sample()
            self.assertEqual(len(stops), 1)


if __name__ == '__main__': unittest.main()
