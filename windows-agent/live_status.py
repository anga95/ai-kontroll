"""Read-only loopback progress view for private experiments and disk diagnostics."""
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
from pathlib import Path
import threading
import time

from telemetry import read_gpus

ROOT = Path(__file__).resolve().parents[2]
EXPERIMENTS = ROOT / 'experiments' / 'dual-gpu-20261017'
DISKS = ROOT / 'disk-health-20261017'
PROFILES = ('gemma-reference', 'strata', 'strata-iq2', 'strata-swift-iq2', 'qwen-reference', 'qwen38-q4', 'qwen38-iq4', 'gemma26-q4', 'gemma26-iq4')
job_cache = {}


def read_json(path):
    try:
        # Close the file before parsing; Windows readers can briefly block replacement.
        document = path.read_text('utf-8-sig')
        return json.loads(document)
    except (OSError, ValueError):
        return None


def age(stamp):
    try: return (datetime.now(timezone.utc) - datetime.fromisoformat(stamp.replace('Z', '+00:00'))).total_seconds()
    except (ValueError, TypeError, AttributeError): return None


def preparation_status():
    state = read_json(ROOT / 'strata-preparation-status.json')
    if not state or state.get('status') != 'preparing': return state
    specs = read_json(ROOT / 'strata-model-additions.json') or []
    spec = next((row for row in specs if row['id'] == state.get('profile')), {})
    tag = 'swift-IQ2_XS' if state.get('profile') == 'strata-swift-iq2' else 'IQ2_XS'
    downloaded = total = 0
    for row in spec.get('files', []):
        total += row['size']
        path = ROOT / 'Strata-data/models' / tag / Path(row['filename']).name
        try: downloaded += min(row['size'], (path if path.exists() else path.with_suffix('.gguf.part')).stat().st_size)
        except OSError: pass
    return {**state, 'downloadedBytes': downloaded, 'totalBytes': total}


def lmstudio_progress(path, identifier, checkpoint_unix, now=None):
    """Optional progress bound to the active request; never return prompt or thought text."""
    try:
        with path.open('rb') as stream:
            stream.seek(0, 2)
            stream.seek(max(0, stream.tell() - 128 * 1024))
            lines = stream.read().decode('utf-8', errors='replace').splitlines()
        starts = [(index, re.search(r'^\[([^]]+)\].*\[INFO\]\[([^]]+)\] Running chat completion', line))
                  for index, line in enumerate(lines) if 'Running chat completion' in line]
        starts = [(index, match) for index, match in starts if match]
        if not starts: return None
        index, start = starts[-1]
        if start[2] != identifier: return None
        began = datetime.strptime(start[1], '%Y-%m-%d %H:%M:%S').timestamp()
        if abs(began - checkpoint_unix) > 3: return None
        task, latest = None, None
        for line in lines[index + 1:]:
            launch = re.search(r'slot launch_slot_.*\| task\s+(\d+) \|', line)
            if launch and task is None: task = launch[1]
            match = re.search(r'^\[([^]]+)\].*\| task\s+(\d+) \| n_gen =\s+(\d+), tg =\s+([0-9.]+) t/s', line)
            if match and match[2] == task:
                stamp = datetime.strptime(match[1], '%Y-%m-%d %H:%M:%S').timestamp()
                latest = {'generatedTokens': int(match[3]), 'tokensPerSecond': float(match[4]),
                          'ageSeconds': (time.time() if now is None else now) - stamp}
        return latest if latest and 0 <= latest['ageSeconds'] <= 15 else None
    except (OSError, ValueError, TypeError):
        return None


def strata_progress(path, checkpoint_unix, budget, now=None):
    """Read counters only, bound to this request by its start time and output budget."""
    try:
        with path.open('rb') as stream:
            modified = path.stat().st_mtime
            stream.seek(0, 2)
            stream.seek(max(0, stream.tell() - 16 * 1024))
            lines = stream.read().decode('utf-8', errors='replace').splitlines()
        match = re.fullmatch(r'\[strata\] thinking: (\d+) of budget (\d+) \(max (\d+)\) tokens, ([0-9.]+) tok/s, ([0-9.]+) s', lines[-1]) if lines else None
        age_seconds = (time.time() if now is None else now) - modified
        if not match or not 0 <= age_seconds <= 15: return None
        if int(match[3]) != budget or abs(modified - float(match[5]) - checkpoint_unix) > 3: return None
        return {'generatedTokens': int(match[1]), 'tokensPerSecond': float(match[4]),
                'ageSeconds': age_seconds, 'reasoningOnly': True}
    except (OSError, ValueError, TypeError):
        return None


def stability_response_checks(results):
    valid = [row for row in results if row.get('strictJson') and not row.get('error') and not row.get('tokenLimited')]
    return {'attempted': len(results), 'validJson': len(valid), 'failedAttempts': len(results) - len(valid),
            'criticalFailuresInValidAnswers': sum(row.get('criticalFailures') or 0 for row in valid)}


def state():
    rows = []
    for file in EXPERIMENTS.glob('dual-*/job.json'):
        try: modified = file.stat().st_mtime_ns
        except OSError: continue
        cached = job_cache.get(file)
        # A case completion and next-case publication can be adjacent. Read settled files once.
        if cached and (cached[0] == modified or time.time() - modified / 1e9 < .25):
            job = cached[1]
        elif time.time() - modified / 1e9 < .25:
            continue
        else:
            job = read_json(file)
            if job: job_cache[file] = (modified, job)
        if not job: continue
        review = read_json(file.parent / 'manual-review-codex.json') or {}
        rows.append({'id': job['id'], 'profile': job['modelProfile'], 'date': job.get('date'),
            'requestCheckpointUnix': modified / 1e9,
            'status': job.get('status'), 'phase': job.get('phase'), 'finishedAt': job.get('finishedAt'),
            'completed': len(job.get('results', [])), 'total': len(job.get('suiteDefinition', {}).get('cases', [])) or 8,
            'reasoning': job.get('reasoning'), 'context': job.get('contextLength'), 'budget': job.get('maxTokens'),
            'task': job.get('task', 'quality'), 'quality': job.get('quality'), 'error': job.get('error'),
            'review': review.get('summary'), 'elapsedSeconds': age(job.get('date')),
            'workloadSeconds': age(job.get('workloadStartedAt')),
            'responseChecks': stability_response_checks(job.get('results', [])) if job.get('task') == 'stability' else None,
            'stability': job.get('stability')})
    rows.sort(key=lambda item: item.get('date') or '')
    active = next((row for row in reversed(rows) if not row['finishedAt'] and row['status'] in ('preflight', 'running')), None)
    if active and not active['profile'].startswith('strata') and (active.get('phase') or '').startswith('v2-'):
        log = Path.home() / '.lmstudio/server-logs' / datetime.now().strftime('%Y-%m/%Y-%m-%d.1.log')
        active['generationProgress'] = lmstudio_progress(log, active['id'], active['requestCheckpointUnix'])
    loader_state = read_json(EXPERIMENTS / 'strata-loader' / 'status.json')
    if active and active['profile'].startswith('strata') and (active.get('phase') or '').startswith('v2-'):
        active_job = next((entry[1] for entry in job_cache.values() if entry[1]['id'] == active['id']), {})
        directory = (active_job.get('strataLoader') or {}).get('resultDirectory')
        if directory and (loader_state or {}).get('resultDirectory') == directory:
            active['generationProgress'] = strata_progress(Path(directory) / 'server.log', active['requestCheckpointUnix'], active['budget'])
    cpu = read_json(ROOT / 'monitoring' / 'cpu-latest.json') or {}
    cpu_age = age(cpu.get('Timestamp'))
    try:
        gpus, gpu_error = read_gpus(), None
    except Exception as error:
        gpus, gpu_error = [], str(error)
    latest = {}
    for row in rows:
        if row['task'] == 'quality': latest[row['profile']] = row
    collection = read_json(DISKS / 'collection-status.json') or {}
    recheck = read_json(DISKS / 'hdd-recheck-status.json') or {}
    disk_rows = []
    for number in (1, 2, 3):
        data = read_json(DISKS / ('pd%d-initial.json' % number)) or {}
        record = next((entry for entry in collection.get('completed', []) if entry['device'] == '/dev/pd%d' % number), {})
        if number in (1, 3) and recheck.get('status') == 'complete':
            fresh = next((entry for entry in recheck.get('completed', []) if entry['device'] == '/dev/pd%d' % number), None)
            if fresh:
                record = fresh
                data = read_json(Path(recheck['folder']) / ('pd%d.json' % number)) or {}
        attributes = {entry['id']: entry for entry in data.get('ata_smart_attributes', {}).get('table', [])}
        raw = lambda key: attributes.get(key, {}).get('raw', {}).get('value', 0)
        capacity = data.get('user_capacity', {}).get('bytes')
        disk_rows.append({'number': number, 'model': data.get('model_name'),
            'serialSuffix': (data.get('serial_number') or '')[-4:], 'capacityBytes': capacity,
            'pendingSectors': raw(197), 'uncorrectableSectors': raw(198), 'reportedUncorrectable': raw(187),
            'reallocated': raw(5), 'unavailable': bool(record.get('error')) or not capacity,
            'mediaErrors': any(raw(key) > 0 for key in (5, 187, 197, 198))})
    pointer = read_json(ROOT / 'experiments/active-campaign.json') or {}
    campaign_dir = Path(pointer['directory']) if pointer.get('directory') else None
    campaign = read_json(campaign_dir / 'status.json') if campaign_dir else None
    if campaign and campaign_dir:
        campaign = dict(campaign)
        current_id = (campaign.get('current') or {}).get('id')
        job = read_json(campaign_dir / 'attempts' / current_id / 'job.json') if current_id else None
        campaign['activeJob'] = {key: job.get(key) for key in ('phase', 'modelProfile', 'reasoning', 'contextLength', 'maxTokens', 'results', 'total')} if job else None
        campaign['directory'] = str(campaign_dir)
    return {'updatedAt': datetime.now(timezone.utc).isoformat(), 'active': active, 'campaign': campaign,
        'profiles': [{'profile': key, 'run': latest.get(key)} for key in PROFILES], 'recent': rows[-7:][::-1],
        'cpu': {'temperatureC': cpu.get('MaximumCelsius') if cpu_age is not None and cpu_age <= 4 else None,
                'ageSeconds': cpu_age, 'error': cpu.get('Error')},
        'gpus': gpus, 'gpuError': gpu_error,
        'diskCollection': collection, 'diskAssessments': disk_rows,
        'samsungTest': read_json(DISKS / 'samsung-test-status.json'),
        'selection': read_json(EXPERIMENTS / 'selected-profile.json'),
        'strataPreparation': preparation_status(),
        'strataLoader': loader_state}


cache = {'at': 0, 'value': None}
lock = threading.Lock()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get('Host') not in ('127.0.0.1:8766', 'localhost:8766'):
            self.send_error(403)
            return
        route = self.path.split('?', 1)[0]
        if route == '/':
            data = Path(__file__).with_name('status-view.html').read_bytes()
            mime = 'text/html; charset=utf-8'
        elif route == '/api/status':
            with lock:
                if time.monotonic() - cache['at'] > 2:
                    cache.update(at=time.monotonic(), value=state())
                data = json.dumps(cache['value'], ensure_ascii=False, allow_nan=False).encode('utf-8')
            mime = 'application/json; charset=utf-8'
        elif route == '/nas-report.md' and (DISKS / 'SMART-DS220-underlag.md').is_file():
            data = (DISKS / 'SMART-DS220-underlag.md').read_bytes()
            mime = 'text/plain; charset=utf-8'
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args): pass


if __name__ == '__main__':
    print('Live status: http://127.0.0.1:8766', flush=True)
    ThreadingHTTPServer(('127.0.0.1', 8766), Handler).serve_forever()
