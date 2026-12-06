"""Read-only, per-device telemetry and fail-closed experiment safety checks."""
import csv
from datetime import datetime, timezone
import io
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

import psutil

GPU_FIELDS = ('uuid', 'name', 'memory.total', 'memory.used', 'memory.free',
              'temperature.gpu', 'utilization.gpu', 'power.draw', 'fan.speed',
              'clocks.sm', 'clocks.mem', 'pstate',
              'clocks_event_reasons.sw_thermal_slowdown', 'clocks_event_reasons.hw_thermal_slowdown')


class TelemetryError(ValueError):
    """A failed hardware reading must stop the whole campaign, including at startup."""


def utc_now_precise():
    """Match the monitor's precise UTC clock without accepting future/stale samples.

    Python3.12 Windows datetime.now can lag the precise system clock by a tick.
    GetSystemTimePreciseAsFileTime is UTC; interval guards still use monotonic.
    """
    if sys.platform != 'win32': return datetime.now(timezone.utc)
    import ctypes
    ticks = ctypes.c_ulonglong()
    getter = ctypes.windll.kernel32.GetSystemTimePreciseAsFileTime
    getter.argtypes = [ctypes.POINTER(ctypes.c_ulonglong)]
    getter.restype = None
    getter(ctypes.byref(ticks))
    seconds, fraction = divmod(ticks.value - 116444736000000000, 10000000)
    return datetime.fromtimestamp(seconds, timezone.utc).replace(microsecond=fraction // 10)


def parse_gpus(text):
    devices = []
    for fields in csv.reader(io.StringIO(text)):
        if not fields: continue
        if len(fields) not in (9, len(GPU_FIELDS)): raise ValueError('Incomplete GPU telemetry row')
        fields = [value.strip() for value in fields]
        values = []
        for value in fields[2:9]:
            try: number = float(value)
            except ValueError: number = None
            values.append(number if number is not None and math.isfinite(number) else None)
        device = dict(zip(('totalMiB', 'usedMiB', 'freeMiB', 'temperatureC', 'utilizationPercent', 'powerW', 'fanPercent'), values))
        device.update(uuid=fields[0], name=fields[1])
        if len(fields) == len(GPU_FIELDS):
            for key, value in zip(('smClockMHz', 'memoryClockMHz'), fields[9:11]):
                try: device[key] = float(value)
                except ValueError: device[key] = None
            device['performanceState'] = fields[11]
            flags = {'Active': True, 'Not Active': False}
            device['softwareThermalSlowdown'] = flags.get(fields[12])
            device['hardwareThermalSlowdown'] = flags.get(fields[13])
        if not device['uuid'] or any(device[key] is None for key in ('totalMiB', 'usedMiB', 'freeMiB', 'temperatureC')):
            raise ValueError('Missing GPU identity, memory, or temperature')
        if device['totalMiB'] <= 0 or device['freeMiB'] < 0 or not 0 <= device['temperatureC'] <= 130:
            raise ValueError('Invalid GPU telemetry value')
        devices.append(device)
    if not devices or len({d['uuid'] for d in devices}) != len(devices):
        raise ValueError('Missing or duplicate GPUs')
    return devices


def read_gpus():
    binary = shutil.which('nvidia-smi') or r'C:\Windows\System32\nvidia-smi.exe'
    result = subprocess.run([binary, '--query-gpu=' + ','.join(GPU_FIELDS), '--format=csv,noheader,nounits'],
        capture_output=True, text=True, timeout=3, check=True,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return parse_gpus(result.stdout)


def legacy_gpu_info():
    """Legacy summary describes the least-free card; `gpus` retains every card."""
    try:
        devices = read_gpus()
        worst = min(devices, key=lambda value: value['freeMiB'])
        return {**worst, 'gpus': devices, 'deviceCount': len(devices),
                'summaryMode': 'least_free_device', 'combinedTotalMiB': sum(d['totalMiB'] for d in devices)}
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def read_hardware(cpu_file):
    try:
        return _read_hardware(cpu_file)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        raise TelemetryError(str(error)) from error


def _read_hardware(cpu_file):
    data = json.loads(Path(cpu_file).read_text('utf-8-sig'))
    if data.get('Error'): raise ValueError('CPU monitor: ' + data['Error'])
    stamp = datetime.fromisoformat(data['Timestamp'].replace('Z', '+00:00'))
    age = (utc_now_precise() - stamp).total_seconds()
    cpu = data.get('MaximumCelsius')
    if not 0 <= age <= 4 or not isinstance(cpu, (int, float)) or not 0 <= cpu <= 130:
        raise ValueError(f'CPU temperature missing, invalid, or stale: ageSeconds={age:.6f}, temperature={cpu}, timestamp={data.get("Timestamp")}')
    memory = psutil.virtual_memory()
    return {'timestamp': utc_now_precise().isoformat(), 'gpus': read_gpus(),
            'cpuTelemetryClock': 'GetSystemTimePreciseAsFileTime' if sys.platform == 'win32' else 'UTC system clock',
            'cpuTemperatureC': cpu, 'cpuSensors': data['Temperatures'],
            'cpuUtilizationPercent': psutil.cpu_percent(), 'ramAvailableMiB': memory.available / 1048576,
            'ramUsedMiB': memory.used / 1048576}


class SafetyPolicy:
    def __init__(self, device_uuids, clock=time.monotonic):
        self.uuids = frozenset(device_uuids)
        self.clock = clock
        self.hot_since = {}

    def check(self, reading):
        if {g['uuid'] for g in reading['gpus']} != self.uuids:
            raise ValueError('GPU identity changed or a GPU disappeared')
        for gpu in reading['gpus']:
            if gpu['freeMiB'] < 384:
                raise ValueError('VRAM below 384 MiB on ' + gpu['name'])
        if reading['ramAvailableMiB'] < 2048:
            raise ValueError('Less than 2 GiB system RAM available')
        temperatures = {'cpu': (reading['cpuTemperatureC'], 90)}
        temperatures.update({g['uuid']: (g['temperatureC'], 85) for g in reading['gpus']})
        now = self.clock()
        for key, (value, threshold) in temperatures.items():
            if value >= threshold:
                self.hot_since.setdefault(key, now)
                if now - self.hot_since[key] >= 5:
                    raise ValueError('Temperature limit sustained for five seconds: ' + key)
            else:
                self.hot_since.pop(key, None)
        for gpu in reading['gpus']:
            key = gpu['uuid'] + ':thermal_slowdown'
            if gpu.get('softwareThermalSlowdown') or gpu.get('hardwareThermalSlowdown'):
                self.hot_since.setdefault(key, now)
                if now - self.hot_since[key] >= 5:
                    raise ValueError('GPU thermal throttling sustained for five seconds: ' + gpu['name'])
            else:
                self.hot_since.pop(key, None)


class HardwareGuard:
    def __init__(self, cpu_file, log_path, emergency_stop, reader=read_hardware):
        self.cpu_file, self.log_path, self.emergency_stop, self.reader = cpu_file, Path(log_path), emergency_stop, reader
        self.fault = None
        self.latest = None
        self.minimum_free = {}
        self.peak_temperature = {}
        self.thermal_slowdown_samples = {}
        self.thermal_flag_unknown_samples = {}
        self.cpu_peak = 0
        self.samples = 0
        self._stop = threading.Event()
        self._sample_lock = threading.RLock()
        self.thread = None
        self.policy = None

    def sample(self):
        with self._sample_lock:
            try:
                return self._sample_locked()
            except Exception as error:
                self.trip(error)
                raise

    def trip(self, error):
        if self.fault is not None: return
        self.fault = str(error)
        try:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open('a', encoding='utf-8') as output:
                output.write(json.dumps({'safetyStop': self.fault, 'timestamp': datetime.now(timezone.utc).isoformat()}) + '\n')
        finally:
            self.emergency_stop(self.fault)

    def _sample_locked(self):
        reading = self.reader(self.cpu_file)
        for gpu in reading['gpus']:
            key = gpu['uuid']
            self.minimum_free[key] = min(self.minimum_free.get(key, float('inf')), gpu['freeMiB'])
            self.peak_temperature[key] = max(self.peak_temperature.get(key, 0), gpu['temperatureC'])
            self.thermal_slowdown_samples[key] = self.thermal_slowdown_samples.get(key, 0) + int(
                bool(gpu.get('softwareThermalSlowdown') or gpu.get('hardwareThermalSlowdown')))
            self.thermal_flag_unknown_samples[key] = self.thermal_flag_unknown_samples.get(key, 0) + int(
                gpu.get('softwareThermalSlowdown') is None or gpu.get('hardwareThermalSlowdown') is None)
        self.cpu_peak = max(self.cpu_peak, reading['cpuTemperatureC'])
        self.latest = reading
        self.samples += 1
        with self.log_path.open('a', encoding='utf-8') as output:
            output.write(json.dumps(reading, ensure_ascii=False) + '\n')
        self.policy.check(reading)
        return reading

    def start(self):
        try:
            initial = self.reader(self.cpu_file)
            if len(initial['gpus']) != 2: raise ValueError('This experiment requires both GPUs')
            self.policy = SafetyPolicy([g['uuid'] for g in initial['gpus']])
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            self.sample()
        except Exception as error:
            self.trip(error)
            raise
        def loop():
            while not self._stop.wait(1):
                try: self.sample()
                except Exception:
                    return
        self.thread = threading.Thread(target=loop, daemon=True)
        self.thread.start()

    def check(self):
        if self.fault: raise RuntimeError('Safety stop: ' + self.fault)
        if self.thread and not self.thread.is_alive(): raise RuntimeError('Hardware monitor stopped')

    def close(self):
        self._stop.set()
        if self.thread: self.thread.join(timeout=5)

    def summary(self):
        return {'samples': self.samples, 'minimumFreeMiBByGpu': self.minimum_free,
                'maximumTemperatureCByGpu': self.peak_temperature, 'maximumCpuTemperatureC': self.cpu_peak,
                'thermalSlowdownSamplesByGpu': self.thermal_slowdown_samples,
                'thermalFlagUnknownSamplesByGpu': self.thermal_flag_unknown_samples,
                'safetyStop': self.fault}
