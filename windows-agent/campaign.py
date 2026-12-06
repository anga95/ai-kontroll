"""Bounded, resumable process supervisor. No paid APIs or automatic model selection."""
import argparse
from datetime import datetime, timezone, timedelta
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

import psutil
import requests

from agent import keep_awake
from reporting import atomic_json
from telemetry import HardwareGuard, TelemetryError, read_hardware

ROOT = Path(__file__).resolve().parents[2]
FAN_CONFIG = Path(r'C:\Program Files (x86)\FanControl\Configurations\userConfig.json')


def now(): return datetime.now(timezone.utc).isoformat()


def read(path, default=None):
    try: return json.loads(Path(path).read_text('utf-8-sig'))
    except FileNotFoundError: return default


def file_hash(path): return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def request_count(directory):
    # Each line is written before HTTP is attempted. Crashed/unknown attempts count too.
    return sum(len(p.read_text('utf-8').splitlines()) for p in Path(directory).glob('attempts/*/requests.jsonl'))


class RunLock:
    def __init__(self, path): self.path, self.stream = Path(path), None
    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.stream = self.path.open('a+b', buffering=0)
        if self.path.stat().st_size == 0: self.stream.write(b'0')
        self.stream.seek(0)
        try:
            if sys.platform == 'win32':
                import msvcrt
                msvcrt.locking(self.stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.stream.close()
            raise RuntimeError('Another campaign owns the benchmark lock')
        return self
    def __exit__(self, *_):
        if sys.platform == 'win32':
            import msvcrt
            self.stream.seek(0)
            msvcrt.locking(self.stream.fileno(), msvcrt.LK_UNLCK, 1)
        self.stream.close()


def terminate_owned(process, expected_created):
    """Never kill an old/reused PID or an unrelated model host."""
    try:
        parent = psutil.Process(process.pid)
        if abs(parent.create_time() - expected_created) > .01: return
        children = parent.children(recursive=True)
        for child in reversed(children):
            try: child.kill()
            except psutil.NoSuchProcess: pass
        parent.kill()
        psutil.wait_procs(children + [parent], timeout=3)
    except psutil.NoSuchProcess: pass


def empty_baseline():
    inventory = requests.get('http://127.0.0.1:1234/api/v1/models', timeout=3)
    inventory.raise_for_status()
    if any(model.get('loaded_instances') for model in inventory.json()['models']):
        raise RuntimeError('LM Studio has a loaded model; refusing to take over')
    import socket
    with socket.socket() as sock:
        sock.settimeout(.5)
        if sock.connect_ex(('127.0.0.1', 8080)) == 0:
            raise RuntimeError('Port8080 is still occupied; refusing to take over')
    return read_hardware(ROOT / 'monitoring/cpu-latest.json')


class Supervisor:
    def __init__(self, directory, clock=time.monotonic):
        self.directory, self.clock = Path(directory), clock
        self.plan = read(self.directory / 'plan.json')
        if not 0 < self.plan['maxCalls'] <= 90 or not 0 < self.plan['maxSeconds'] <= 21600:
            raise ValueError('Campaign exceeds the fixed 90-call/six-hour limits')
        self.state = read(self.directory / 'status.json', {'attempts': [], 'createdAt': now()})
        self.processes = []
        self.guard = None
        self.cancel_reason = None
        self.current = None
        self.active_since = None

    def save(self):
        self.state.update(lastActiveAt=now(), pid=psutil.Process().pid, callsUsed=request_count(self.directory),
                          callsLimit=self.plan['maxCalls'], current=self.current)
        self.state['callsPlanned'] = sum(1 + len(s.get('cases') or range(10 if s.get('suite') else 8)) * s.get('repeats', 1) for s in self.plan['steps'])
        self.state['elapsedBenchmarkSeconds'] = self.state.get('benchmarkSeconds', 0) + (
            (datetime.now(timezone.utc) - datetime.fromisoformat(self.current['startedAt'])).total_seconds() if self.current else 0)
        atomic_json(self.directory / 'status.json', self.state)

    def reason(self):
        if self.cancel_reason: return self.cancel_reason
        if self.guard and self.guard.fault: return 'Safety stop: ' + self.guard.fault
        for stop in (ROOT / 'experiments/STOP', self.directory / 'STOP'):
            if stop.exists(): return 'User STOP: ' + stop.read_text('utf-8-sig')[:500]
        deadline = self.state.get('deadlineUtc')
        if deadline and datetime.now(timezone.utc) >= datetime.fromisoformat(deadline): return 'Six-hour deadline reached'
        return None

    def spawn(self, arguments, log):
        stream = log.open('a', encoding='utf-8')
        try:
            process = subprocess.Popen([sys.executable, '-u', *map(str, arguments)], cwd=Path(__file__).parent,
                stdout=stream, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        finally: stream.close()
        created = psutil.Process(process.pid).create_time()
        self.processes.append((process, created))
        return process

    def monitor(self, process, ready=None, limit=7200):
        started = self.clock()
        while True:
            reason = self.reason()
            if reason: raise InterruptedError(reason)
            if ready and ready(): return
            if process.poll() is not None:
                if ready: raise RuntimeError('Loader exited before ready')
                return process.returncode
            if self.clock() - started >= limit: raise TimeoutError('Step time limit reached')
            if self.current and not self.current.get('gpuAuxStarted') and self.plan.get('powerShellExe'):
                job_dir = self.directory / 'attempts' / self.current['id']
                if (job_dir / 'job.json').exists():
                    log = (job_dir / 'gpu-aux-process.log').open('a', encoding='utf-8')
                    try:
                        auxiliary = subprocess.Popen([self.plan['powerShellExe'], '-NoProfile', '-File',
                            str(ROOT / 'monitoring/gpu-secondary-monitor.ps1'), '-RunDirectory', str(job_dir)],
                            stdout=log, stderr=subprocess.STDOUT, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                    finally: log.close()
                    self.processes.append((auxiliary, psutil.Process(auxiliary.pid).create_time()))
                    self.current['gpuAuxStarted'] = True
            self.save()
            time.sleep(.5)

    def cleanup(self, identifier):
        # LM Studio itself is not owned. Unload only the unique instance we requested.
        try:
            if identifier:
                subprocess.run([str(Path.home() / '.lmstudio/bin/lms.exe'), 'unload', identifier],
                               capture_output=True, timeout=15, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        finally:
            for process, created in reversed(self.processes): terminate_owned(process, created)
            self.processes.clear()

    def step(self, spec):
        if request_count(self.directory) >= self.plan['maxCalls']: raise InterruptedError('Call limit reached')
        identifier = 'campaign-' + spec['id'] + '-' + str(time.time_ns())
        record = {'stepId': spec['id'], 'id': identifier, 'profile': spec['profile'], 'reasoning': spec['reasoning'],
                  'startedAt': now(), 'status': 'running', 'spec': spec}
        self.state['attempts'].append(record)
        self.current = record
        self.save()
        attempt_root = self.directory / 'attempts'
        logs = self.directory / 'supervisor-logs'
        logs.mkdir(exist_ok=True)
        started = self.clock()
        try:
            baseline = empty_baseline()
            if {gpu['uuid'] for gpu in baseline['gpus']} != set(self.plan['gpuUuids']):
                raise TelemetryError('Hardware differs from frozen plan')
            if spec['profile'].startswith('strata'):
                loader_args = [Path(__file__).with_name('strata_loader.py'), '--profile', spec['profile'],
                               '--context', '16384', '--output-root', attempt_root]
                if spec.get('layerSplit'): loader_args += ['--layer-split', spec['layerSplit']]
                if spec.get('prefill'): loader_args += ['--prefill', spec['prefill']]
                loader = self.spawn(loader_args, logs / (identifier + '-loader.log'))
                def ready():
                    status = read(attempt_root / 'strata-loader/status.json', {})
                    if status.get('status') == 'error':
                        self.verify_loader_safety(status)
                        raise RuntimeError('Strata load failure: ' + str(status.get('error')))
                    return (status.get('status') == 'ready' and status.get('profile') == spec['profile']
                            and status.get('startedAt', '') >= record['startedAt'])
                self.monitor(loader, ready, limit=1000)
            args = [Path(__file__).with_name('experiment.py'), spec['profile'], '--extended', '--reasoning', spec['reasoning'],
                    '--run-id', identifier, '--output-root', attempt_root, '--stop-file', self.directory / 'STOP',
                    '--max-calls', str(self.plan['maxCalls'] - request_count(self.directory)),
                    '--suite-file', self.directory / spec.get('suite', 'frozen-v2.json'),
                    '--suite-hash', spec.get('suiteHash', self.plan['v2Hash']),
                    '--case-repeats', str(spec.get('repeats', 1))]
            if spec.get('cases'): args += ['--case-ids', *spec['cases']]
            worker = self.spawn(args, logs / (identifier + '-worker.log'))
            self.monitor(worker)
            job = read(attempt_root / identifier / 'job.json', {})
            record.update(status=job.get('status', 'error'), error=job.get('error'), jobPath=f'attempts/{identifier}/job.json')
            self.verify_worker_safety(job)
        except TelemetryError as error:
            record.update(status='interrupted', error='Safety stop: ' + str(error))
            raise InterruptedError(record['error']) from error
        except InterruptedError as error:
            record.update(status='interrupted', error=str(error))
            raise
        except Exception as error:
            record.update(status='error', error=str(error))
        finally:
            try: self.cleanup(identifier if not spec['profile'].startswith('strata') else None)
            except Exception as error: record['cleanupError'] = str(error)
            record.update(finishedAt=now(), wallSeconds=self.clock() - started)
            self.state['benchmarkSeconds'] = self.state.get('benchmarkSeconds', 0) + record['wallSeconds']
            self.current = None
            self.save()
        # Never continue after a hardware/monitor fault, cleanup failure or unverified empty baseline.
        if self.reason(): raise InterruptedError(self.reason())
        if record.get('cleanupError'): raise InterruptedError('Cleanup not verified: ' + record['cleanupError'])
        empty_baseline()
        self.guard.sample()

    @staticmethod
    def verify_worker_safety(job):
        telemetry = job.get('telemetry') or {}
        if telemetry.get('safetyStop'):
            raise InterruptedError('Safety stop: ' + telemetry['safetyStop'])
        if not job or (job.get('status') != 'complete' and not telemetry.get('samples')):
            raise InterruptedError('Safety stop: worker hardware monitoring was never verified; ' + str(job.get('error')))

    @staticmethod
    def verify_loader_safety(status):
        fault = (status.get('telemetry') or {}).get('safetyStop')
        if fault: raise TelemetryError('Strata loader safety stop: ' + str(fault))

    def run(self):
        with RunLock(ROOT / 'experiments/benchmark.lock'):
            if self.reason(): raise RuntimeError(self.reason())
            self.state.pop('stopReason', None)
            self.state.pop('finishedAt', None)
            self.state.update(status='preflight', fanHashBefore=file_hash(FAN_CONFIG))
            self.save()
            self.guard = HardwareGuard(ROOT / 'monitoring/cpu-latest.json', self.directory / 'supervisor-telemetry.jsonl',
                                       lambda reason: setattr(self, 'cancel_reason', 'Safety stop: ' + reason))
            try:
                empty_baseline()
                self.guard.start()
                keep_awake(True)
                if not self.state.get('deadlineUtc'):
                    self.state.update(startedAt=now(), deadlineUtc=(datetime.now(timezone.utc) +
                                      timedelta(seconds=self.plan['maxSeconds'])).isoformat())
                self.state['status'] = 'running'
                done = {r['stepId'] for r in self.state['attempts'] if r['status'] in ('complete', 'error')}
                for spec in self.plan['steps']:
                    if spec['id'] not in done: self.step(spec)
                self.state['status'] = 'awaiting_review' if self.plan.get('requiresReview') else 'complete'
            except Exception as error:
                self.state.update(status='stopped', stopReason=str(error))
            finally:
                for process, created in reversed(self.processes): terminate_owned(process, created)
                self.guard.close()
                keep_awake(False)
                self.state.update(telemetry=self.guard.summary(), fanHashAfter=file_hash(FAN_CONFIG), finishedAt=now())
                if self.state['fanHashAfter'] != self.state['fanHashBefore']:
                    self.state['fanConfigurationChanged'] = True
                self.save()
                export(self.directory)


def export(directory):
    import csv
    directory = Path(directory)
    state, plan = read(directory / 'status.json', {}), read(directory / 'plan.json', {})
    records = []
    for attempt in state.get('attempts', []):
        job = read(directory / attempt.get('jobPath', f"attempts/{attempt['id']}/job.json"), {})
        requests_file = directory / 'attempts' / attempt['id'] / 'requests.jsonl'
        payloads = [json.loads(line) for line in requests_file.read_text('utf-8').splitlines()] if requests_file.exists() else []
        raw = {str(p.relative_to(directory)): read(p) for p in (directory / 'attempts' / attempt['id']).glob('response-*.json')}
        records.append({'attempt': attempt, 'job': job, 'requests': payloads, 'rawResponses': raw})
    atomic_json(directory / 'report.json', {'schemaVersion': 1, 'generatedAt': now(), 'plan': plan, 'status': state,
        'attempts': records, 'review': read(directory / 'review.json'),
        'frozenV2': read(directory / 'frozen-v2.json'), 'frozenNewAds': read(directory / 'frozen-new-ads.json'),
        'holdoutFreeze': read(directory / 'holdout-freeze.json'),
        'limitations': ['Automatic scores do not approve semantics', 'AI review is not human approval',
                        'Strata JSON is extracted/validated after generation', 'GPU power is not whole-PC power']})
    with (directory / 'comparison.csv.tmp').open('w', encoding='utf-8-sig', newline='') as out:
        writer = csv.writer(out)
        writer.writerow(['step', 'profile', 'reasoning', 'status', 'calls', 'automaticScore', 'criticalErrors',
                         'loadSeconds', 'summedApiSeconds', 'medianApiSeconds', 'wallSeconds', 'error'])
        for row in records:
            a, j = row['attempt'], row['job']
            times = [r['elapsed'] for r in j.get('results', []) if isinstance(r.get('elapsed'), (int, float))]
            import statistics
            writer.writerow([a['stepId'], a['profile'], a['reasoning'], a['status'], len(row['requests']),
                j.get('quality', {}).get('score'), j.get('quality', {}).get('criticalFailures'), j.get('loadSeconds'),
                sum(times), statistics.median(times) if times else None, a.get('wallSeconds'), a.get('error')])
    (directory / 'comparison.csv.tmp').replace(directory / 'comparison.csv')
    lines = ['# Avgränsad modelljämförelse', '', 'Status: ' + state.get('status', 'not_started'),
             f"Anrop: {request_count(directory)}/{plan.get('maxCalls', 90)}.",
             'Ingen profil godkänns för automatiskt bortval. Faktagranskning och slutval återstår tills review.json finns.',
             '', 'Detaljer: report.json, comparison.csv och attempts/. Misslyckade/avbrutna försök bevaras.']
    (directory / 'SLUTRESULTAT.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['run', 'status', 'stop', 'clear-stop', 'export'])
    parser.add_argument('directory', type=Path)
    args = parser.parse_args()
    if args.command == 'run': Supervisor(args.directory).run()
    elif args.command == 'stop': (args.directory / 'STOP').write_text(now(), encoding='utf-8')
    elif args.command == 'clear-stop':
        stop = args.directory / 'STOP'
        if stop.exists():
            with (args.directory / 'stop-clear-history.jsonl').open('a', encoding='utf-8') as log:
                log.write(json.dumps({'clearedAt': now(), 'previousStop': stop.read_text('utf-8')}) + '\n')
            stop.unlink()
    elif args.command == 'export': export(args.directory)
    else: print(json.dumps(read(args.directory / 'status.json', {}), ensure_ascii=False, indent=2))


if __name__ == '__main__': main()
