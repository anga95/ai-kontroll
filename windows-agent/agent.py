#!/usr/bin/env python3
"""Private LAN companion; local LM Studio SDK tuning plus loopback REST proxy."""
import argparse
import copy
import ctypes
from collections.abc import Mapping
from dataclasses import asdict, is_dataclass
import ipaddress
import json
import importlib.metadata
import math
import os
import platform
import secrets
import shutil
import statistics
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
from quality import validate_suite, grade_response as grade_quality, summary as quality_summary, model_payload as quality_payload, validate_reasoning, check_reasoning_support, reasoning_error
from reporting import atomic_json, read_jobs, archived_path, build_report, response_diagnostics
from pathlib import Path
from telemetry import legacy_gpu_info
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = Path(__file__).resolve().parent
SITE_ORIGIN = os.environ.get('AI_KONTROLL_SITE_ORIGIN')
AGENT_VERSION = 2.6
VRAM_RESERVE_MIB = 384
PROBE_TOKENS = 96
PROBE_PROMPT = ('Continue this engineering notebook with numbered observations. Write at least 200 words. '
                'Describe measurements of temperature, time, memory and throughput without a conclusion.\n'
                'Observation 1: A computer runs the same fixed workload repeatedly. '
                'Each measurement records elapsed time and available memory.\nObservation 2:')
ASSETS = {'/index.html': 'text/html; charset=utf-8', '/style.css': 'text/css; charset=utf-8', '/app.mjs': 'text/javascript; charset=utf-8', '/api.mjs': 'text/javascript; charset=utf-8', '/optimizer.mjs': 'text/javascript; charset=utf-8'}
PROXY_GET = {'/api/v1/models', '/v1/models'}
PROXY_POST = {'/api/v1/chat', '/v1/chat/completions'}
LOAD_KEYS = {'gpu', 'contextLength', 'evalBatchSize', 'flashAttention', 'keepModelInMemory', 'seed', 'useFp16ForKVCache', 'tryMmap', 'numExperts', 'ropeFrequencyBase', 'ropeFrequencyScale', 'llamaKCacheQuantizationType', 'llamaVCacheQuantizationType', 'offloadKVCacheToGpu', 'gpuStrictVramCap'}
ASSETS['/history.mjs'] = 'text/javascript; charset=utf-8'


class ConfigReadError(ValueError): pass


def keep_awake(enabled):
    if os.name != 'nt': return False
    try:
        # Keep Windows running while allowing the display to turn off. Thread-scoped.
        return bool(ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if enabled else 0x80000000))
    except (AttributeError, OSError): return False


def plain(value):
    # lmstudio 1.5 returns SDK structs, whose public serializer is to_dict().
    if callable(getattr(value, 'to_dict', None)):
        value = value.to_dict()
    elif callable(getattr(value, 'model_dump', None)):
        value = value.model_dump(by_alias=True, exclude_none=True)
    elif is_dataclass(value) and not isinstance(value, type):
        value = asdict(value)
    if isinstance(value, Mapping):
        return {k: plain(v) for k, v in value.items() if v is not None}
    if isinstance(value, (list, tuple)):
        return [plain(v) for v in value]
    if hasattr(value, 'value'):
        return value.value
    return value


def sdk_config(value):
    raw = plain(value)
    if not isinstance(raw, dict):
        raise ConfigReadError('Agenten kunde inte tolka SDK-inställningarna (' + type(value).__name__ + '). Inget kvalitetstest kunde köras.')
    aliases = {'context_length': 'contextLength', 'eval_batch_size': 'evalBatchSize', 'flash_attention': 'flashAttention', 'keep_model_in_memory': 'keepModelInMemory', 'num_experts': 'numExperts', 'try_mmap': 'tryMmap', 'use_fp16_for_kv_cache': 'useFp16ForKVCache', 'llama_k_cache_quantization_type': 'llamaKCacheQuantizationType', 'llama_v_cache_quantization_type': 'llamaVCacheQuantizationType', 'rope_frequency_base': 'ropeFrequencyBase', 'rope_frequency_scale': 'ropeFrequencyScale'}
    aliases.update({'offload_kv_cache_to_gpu': 'offloadKVCacheToGpu', 'gpu_strict_vram_cap': 'gpuStrictVramCap'})
    return {aliases.get(k, k): v for k, v in raw.items() if aliases.get(k, k) in LOAD_KEYS}


def gpu_info():
    return legacy_gpu_info()


def profiles(size_bytes, context, gpu=None, original=None):
    total = (gpu or {}).get('totalMiB', 8192) * 1024**2
    ratio = min(1.0, max(.05, math.floor(total * .70 / max(size_bytes or total, 1) * 100) / 100))
    lower = max(.05, round(ratio * .75, 2))
    # Preserve all SDK-readable original settings, including MoE expert count.
    base = {**(original or {}), 'contextLength': context, 'flashAttention': True}
    gpu_base = original.get('gpu', {}) if original and isinstance(original.get('gpu'), dict) else {}
    rows = ([{'name': 'Nuvarande inställningar', 'config': original, 'baseline': True}] if original else [])
    rows += [
        {'name': f'GPU {round(lower*100)} % · batch 256', 'config': {**base, 'gpu': {**gpu_base, 'ratio': lower}, 'evalBatchSize': 256}},
        {'name': f'GPU {round(ratio*100)} % · batch 256', 'config': {**base, 'gpu': {**gpu_base, 'ratio': ratio}, 'evalBatchSize': 256}},
        {'name': f'GPU {round(ratio*100)} % · batch 512', 'config': {**base, 'gpu': {**gpu_base, 'ratio': ratio}, 'evalBatchSize': 512}},
    ]
    unique = []
    for row in rows:
        if not any(row['config'] == r['config'] for r in unique): unique.append(row)
    return unique


def choose_winner(rows):
    valid = [r for r in rows if not r.get('error') and r.get('passed') == 4 and r.get('elapsed') is not None and (r.get('minFreeMiB') is None or r['minFreeMiB'] >= VRAM_RESERVE_MIB)]
    if not valid: return None
    fastest = min(r['elapsed'] for r in valid)
    nearby = [r for r in valid if r['elapsed'] <= fastest * 1.1]
    return next((r for r in nearby if r.get('baseline')), None) or max(nearby, key=lambda r: r.get('minFreeMiB') or 0)


def model_identity(model):
    quantization = model.get('quantization') or {}
    return {'key': model['key'], 'name': model.get('display_name') or model['key'],
            'file': model.get('selected_variant') or model['key'],
            'quantization': quantization.get('name') if isinstance(quantization, dict) else None,
            'sizeBytes': model.get('size_bytes')}


class OffloadSearch:
    """Bounded coarse sweep, then bisection below the first unsafe VRAM point."""
    def __init__(self, size_bytes, total_mib, budget=24):
        estimate = total_mib * 1024**2 * .70 / max(size_bytes or total_mib * 1024**2, 1) * 100
        self.step = min(10, max(5, int(estimate / 5)))
        self.budget, self.samples, self.low, self.high = budget, [], None, None
        self.best_speed, self.declines, self.reason = 0, 0, None

    def next_percent(self):
        if self.reason: return None
        if len(self.samples) >= self.budget:
            self.reason = 'Sökbudgeten nåddes; resultatet gäller de provade profilerna.'
            return None
        if not self.samples: return 0
        if self.high is not None:
            if self.low is None or self.high - self.low <= 1:
                self.reason = 'Minnesgränsen hittades och förfinades till en procentenhet.'
                return None
            return (self.low + self.high) // 2
        previous = self.samples[-1]['percent']
        if previous == 100:
            self.reason = 'Sökningen nådde 100 % GPU offload.'
            return None
        return min(100, previous + self.step)

    def record(self, percent, safe, speed=None):
        self.samples.append({'percent': percent, 'safe': safe, 'speed': speed})
        if not safe:
            self.high = percent if self.high is None else min(self.high, percent)
            return
        self.low = percent if self.low is None else max(self.low, percent)
        if self.high is not None: return
        if isinstance(speed, (int, float)) and speed > 0:
            self.declines = self.declines + 1 if speed < self.best_speed * .85 else 0
            self.best_speed = max(self.best_speed, speed)
            if self.declines >= 2:
                self.reason = 'Två högre GPU-steg var över 15 % långsammare än bästa prestandaprovet; sökningen stoppades.'


def selection_reasons(rows, winner):
    for row in rows:
        free = row.get('minFreeMiB')
        if row.get('error'):
            reason = 'Tekniskt fel: ' + row['error']
        elif free is not None and free < VRAM_RESERVE_MIB:
            reason = f'Bortvald: bara {round(free)} MiB ledigt; minst {VRAM_RESERVE_MIB} MiB krävs.'
        elif row is winner:
            reason = 'Vald: 4/4 rätt och tillräcklig minnesmarginal.'
        elif row.get('passed') is None:
            reason = 'Prestandaprov; fyra JSON-test har inte körts för denna profil.'
        elif row.get('passed') != 4:
            reason = f"Bortvald: {row.get('passed', 0)}/4 JSON-test klarades."
        elif winner and row['elapsed'] <= winner['elapsed'] * 1.1 and winner['elapsed'] <= row['elapsed'] * 1.1:
            reason = 'Liknande svarstid (inom 10 %); nuvarande profil eller större minnesmarginal prioriterades.'
        else:
            reason = 'Godkänd men långsammare än den valda profilen.' if winner else 'Ingen vinnare kunde väljas.'
        row['selectionReason'] = reason
    if not winner:
        if any(r.get('passed') == 4 and r.get('minFreeMiB') is not None and r['minFreeMiB'] < VRAM_RESERVE_MIB for r in rows):
            return 'Fyra JSON-test klarades, men ingen provad profil klarade både testen och minnesmarginalen på minst 384 MiB.'
        return 'Ingen provad profil klarade fyra JSON-test med tillräcklig minnesmarginal.'
    fastest = min((r['elapsed'] for r in rows if r.get('passed') == 4 and not r.get('error') and r.get('elapsed') is not None and (r.get('minFreeMiB') is None or r['minFreeMiB'] >= VRAM_RESERVE_MIB)), default=winner['elapsed'])
    reason = f'Minst {VRAM_RESERVE_MIB} MiB ledigt och 4/4 rätt krävdes. '
    reason += 'Bland profiler inom 10 % av den snabbaste prioriterades nuvarande profil, sedan större minnesmarginal.' if winner['elapsed'] > fastest else 'Profilen var snabbast bland de godkända profilerna.'
    unsafe = [r for r in rows if not r.get('error') and r.get('minFreeMiB') is not None and r['minFreeMiB'] < VRAM_RESERVE_MIB]
    if unsafe: reason += f' {len(unsafe)} provade profiler valdes bort på grund av för lite ledigt GPU-minne.'
    return reason


class StopRequested(Exception): pass
class Uncertain(Exception): pass


def assess(text, expected):
    import re
    trimmed = str(text or '').strip()
    fence = re.fullmatch(r'```(?:json)?\s*\n?([\s\S]*?)\n?```', trimmed, re.I)
    issues = []
    try: value = json.loads(fence.group(1) if fence else trimmed)
    except (ValueError, TypeError): return {'passed': False, 'strictJson': False, 'contentCorrect': False, 'issues': ['Svaret kunde inte tolkas som JSON.']}
    if fence: issues.append('JSON ligger i ett kodblock; API-svaret är inte ren JSON.')
    canonical = lambda v: json.dumps(v, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    correct = canonical(value) == canonical(expected)
    if not correct:
        if not isinstance(value, dict): issues.append('Förväntade ett JSON-objekt.')
        else:
            for key, wanted in expected.items():
                if key not in value or canonical(value[key]) != canonical(wanted):
                    issues.append(key + ': förväntat ' + canonical(wanted) + ', fick ' + (canonical(value[key]) if key in value else 'saknat fält') + '.')
            for key in value.keys() - expected.keys(): issues.append('Oväntat fält: ' + key + '.')
    return {'passed': not bool(fence) and correct, 'strictJson': not bool(fence), 'contentCorrect': correct, 'issues': issues}


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Service:
    def __init__(self, target, token, sdk_factory=None, gpu_reader=gpu_info):
        self.target, self.token = target, token
        self.lm_token = os.environ.get('LM_API_TOKEN', '')
        self.sdk_factory, self.gpu_reader = sdk_factory, gpu_reader
        self.lock = threading.RLock()
        self.job = None
        self.queue = None
        self.stop = threading.Event()
        self.checks = json.loads((ROOT / 'checks.json').read_text('utf-8'))
        self.history_path = ROOT / 'test-history.json'
        self.history_warnings = []
        try:
            self.history = read_jobs(self.history_path)[:20]
        except FileNotFoundError:
            self.history = []
        except (OSError, ValueError) as error:
            self.history_warnings.append('Historiken kunde inte läsas: ' + str(error))
            try:
                self.history = read_jobs(self.history_path.with_suffix('.json.bak'))[:20]
                self.history_warnings.append('Senaste läsbara säkerhetskopian används.')
            except (OSError, ValueError):
                self.history = []
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())

    def rest(self, path, body=None):
        headers = {'Content-Type': 'application/json'}
        if self.lm_token: headers['Authorization'] = 'Bearer ' + self.lm_token
        req = urllib.request.Request(self.target + path, data=json.dumps(body, ensure_ascii=False).encode() if body is not None else None, headers=headers)
        try:
            with self.opener.open(req, timeout=590 if body else 12) as response:
                return json.loads(response.read(16 * 1024**2))
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
            raise Uncertain('Tappade kontakt med LM Studio: ' + str(error)) from error

    def snapshot(self):
        with self.lock:
            job = copy.deepcopy(self.job)
            if job is not None and self.queue:
                job['queue'] = copy.deepcopy(self.queue)
                job['modelFinished'] = job.get('finished', False)
                job['finished'] = job.get('finished', False) and self.queue.get('finished', False)
                if self.queue.get('phase') == 'ejecting': job['message'] = 'Laddar ur alla modeller inför nästa test …'
            return job

    def history_snapshot(self):
        with self.lock: return copy.deepcopy(self.history)

    def save_history(self):
        with self.lock:
            # Archive before the 20-job display window drops an older result.
            for job in self.history:
                path = archived_path(ROOT, job)
                if not path.exists(): atomic_json(path, job)
            atomic_json(archived_path(ROOT, self.job), self.job)
            if self.history_path.exists():
                try:
                    previous = read_jobs(self.history_path)
                except ValueError:
                    # Preserve corrupt bytes for recovery instead of silently replacing them.
                    shutil.copyfile(self.history_path, self.history_path.with_name('test-history.corrupt-' + uuid.uuid4().hex + '.json'))
                else:
                    atomic_json(self.history_path.with_suffix('.json.bak'), previous)
            self.history = [copy.deepcopy(self.job)] + [r for r in self.history if r.get('id') != self.job['id']]
            self.history = self.history[:20]
            atomic_json(self.history_path, self.history)

    def export_report(self, suite=None):
        with self.lock:
            jobs, warnings = [], list(self.history_warnings)
            for path in sorted((ROOT / 'history' / 'runs').glob('*.json')):
                try:
                    job = json.loads(path.read_text('utf-8'))
                    if not isinstance(job, dict) or not job.get('id'): raise ValueError('Saknar jobb-id')
                    jobs.append(job)
                except (OSError, ValueError) as error:
                    warnings.append('Kunde inte läsa arkiverat jobb ' + path.name + ': ' + str(error))
            jobs.extend(copy.deepcopy(self.history))
            if self.job and not self.job.get('finished'):
                warnings.append('Ett jobb pågår. Exporten innehåller bara sparade jobb; exportera igen när det är klart.')
            return build_report(jobs, AGENT_VERSION, suite, warnings)

    def update(self, **fields):
        with self.lock: self.job.update(fields)

    def start(self, model, context, output_mode='schema', suite=None, reasoning='default', working_profile_id=None):
        if not isinstance(model, str) or not model or not isinstance(context, int) or isinstance(context, bool) or context not in (2048, 4096, 8192):
            raise ValueError('Välj modell och 2048, 4096 eller 8192 kontext-token.')
        if output_mode not in ('schema', 'prompt'): raise ValueError('Ogiltigt JSON-läge.')
        if suite is not None: suite = validate_suite(suite)
        validate_reasoning(reasoning)
        if suite is None and reasoning != 'default': raise ValueError('Reasoning-valet gäller bara kvalitetstest.')
        if working_profile_id is not None:
            if suite is None: raise ValueError('Arbetsprofilvalet gäller kvalitetstest.')
            self.working_profile(model, working_profile_id, suite, reasoning)
        with self.lock:
            if (self.job and not self.job.get('finished', False)) or (self.queue and not self.queue.get('finished', False)): raise ValueError('Ett autotest körs redan.')
            self.queue = None
            self.stop.clear()
            self.job = {'id': uuid.uuid4().hex, 'status': 'running', 'model': model, 'date': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'outputMode': output_mode, 'benchmarkVersion': 2, 'message': 'Läser modell och GPU …', 'results': [], 'winner': None, 'total': 24, 'gpu': self.gpu_reader()}
            if suite: self.job.update(self.quality_header(suite, reasoning))
            job_id = self.job['id']
        args = (model, suite, reasoning) if suite else (model, context, output_mode)
        if working_profile_id is not None: args += (working_profile_id,)
        threading.Thread(target=self.run_quality if suite else self.run, args=args, daemon=False).start()
        return job_id

    def start_queue(self, models, context, output_mode='schema', suite=None, reasoning='default'):
        if not isinstance(models, list) or not 1 <= len(models) <= 20 or any(not isinstance(m, str) or not m for m in models) or len(set(models)) != len(models):
            raise ValueError('Välj 1–20 olika modeller till kön.')
        if not isinstance(context, int) or isinstance(context, bool) or context not in (2048, 4096, 8192) or output_mode not in ('schema', 'prompt'):
            raise ValueError('Ogiltig kontext eller JSON-läge.')
        if suite is not None: suite = validate_suite(suite)
        validate_reasoning(reasoning)
        if suite is None and reasoning != 'default': raise ValueError('Reasoning-valet gäller bara kvalitetstest.')
        with self.lock:
            if (self.job and not self.job.get('finished', False)) or (self.queue and not self.queue.get('finished', False)): raise ValueError('Ett autotest eller en modellkö körs redan.')
            self.stop.clear()
            queue_id = uuid.uuid4().hex
            self.queue = {'id': queue_id, 'models': models[:], 'index': 0, 'status': 'running', 'phase': 'preflight', 'finished': False, 'records': [], 'message': 'Kontrollerar modellkön …'}
            self.job = {'id': uuid.uuid4().hex, 'model': models[0], 'status': 'running', 'date': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'message': 'Kontrollerar modellkön …', 'results': [], 'winner': None, 'batchId': queue_id}
            if suite: self.job.update(self.quality_header(suite, reasoning))
        threading.Thread(target=self.run_queue, args=(models[:], context, output_mode, suite, reasoning), daemon=False).start()
        return queue_id

    def eject_all(self):
        inventory = self.rest('/api/v1/models')
        instances = [i['id'] for m in inventory['models'] for i in m.get('loaded_instances', [])]
        for identifier in instances:
            if self.stop.is_set(): raise StopRequested()
            self.rest('/api/v1/models/unload', {'instance_id': identifier})
        remaining = [i['id'] for m in self.rest('/api/v1/models')['models'] for i in m.get('loaded_instances', [])]
        if remaining: raise ValueError('Urladdning kunde inte verifieras. Modellkön stoppades före nästa modell.')

    def run_queue(self, models, context, output_mode='schema', suite=None, reasoning='default'):
        with self.lock: self.queue['awakeProtection'] = keep_awake(True)
        try:
            inventory = self.rest('/api/v1/models')['models']
            recommendations = self.saved_profiles() if suite else None
            for key in models:
                model = next((m for m in inventory if m.get('key') == key and m.get('type') == 'llm'), None)
                if not model or model.get('format') not in (None, 'gguf') or (not suite and model.get('max_context_length', context) < context):
                    raise ValueError('Modellkön kunde inte starta: ' + key + ' saknas eller stöder inte GGUF/vald kontext. Ingen modell laddades ur.')
                if suite and (not isinstance(recommendations, dict) or not isinstance(recommendations.get(key, {}).get('config'), dict)):
                    raise ValueError('Saknar sparade GPU-inställningar för ' + key + '. Kör GPU-optimeringen först. Ingen modell laddades ur.')
                if suite:
                    check_reasoning_support(model, reasoning)
                    self.saved_config(key, model, recommendations)
            for index, key in enumerate(models):
                if self.stop.is_set(): raise StopRequested()
                with self.lock:
                    self.queue.update(index=index, phase='ejecting')
                    self.job = {'id': uuid.uuid4().hex, 'status': 'running', 'model': key, 'date': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'outputMode': output_mode, 'benchmarkVersion': 2, 'message': 'Laddar ur alla modeller …', 'results': [], 'winner': None, 'total': 24, 'batchId': self.queue['id'], 'batchIndex': index, 'batchTotal': len(models)}
                    if suite: self.job.update(self.quality_header(suite, reasoning))
                self.eject_all()
                if self.stop.is_set(): raise StopRequested()
                with self.lock: self.queue['phase'] = 'testing'
                if suite: self.run_quality(key, suite, reasoning)
                else: self.run(key, context, output_mode)
                with self.lock:
                    job = copy.deepcopy(self.job)
                    self.queue['records'].append({'id': job['id'], 'model': key, 'status': job['status'], 'task': job.get('task'), 'quality': job.get('quality'), 'profile': (job.get('winner') or {}).get('name'), 'elapsed': (job.get('quality') or job.get('winner') or {}).get('elapsed'), 'message': job['message']})
                if job.get('restoration') in ('unknown', 'failed') or job.get('isolationFailed'):
                    raise ValueError('Modellkön stoppades eftersom modellens tillstånd inte kunde bekräftas. ' + job['message'])
                if self.stop.is_set() or job['status'] == 'stopped': raise StopRequested()
            with self.lock: self.queue.update(status='complete', message='Kvalitetskön är klar. Se jämförelsen och granska motiveringarna. Sista testmodellen är laddad om körningen slutfördes; tidigare modeller är urladdade.' if suite else 'Modellkön är klar. Resultaten finns under Senaste körningar. Sista modellens profil är laddad om den blev godkänd; tidigare modeller är urladdade.')
        except StopRequested:
            with self.lock: self.queue.update(status='stopped', message='Modellkön stoppades. Återstående modeller kördes inte.')
            if not self.job.get('finished'): self.update(status='stopped', message='Modellkön stoppades mellan modeller.', finished=True)
        except Exception as error:
            with self.lock: self.queue.update(status='error', message=str(error))
            if not self.job.get('finished'):
                self.update(status='error', message=str(error), finished=True)
                try: self.save_history()
                except OSError: pass
        finally:
            with self.lock: self.queue.update(finished=True, phase='finished')
            keep_awake(False)

    def client(self):
        if self.sdk_factory: return self.sdk_factory()
        import lmstudio as lms
        lms.set_sync_api_timeout(590)
        kwargs = {'api_token': self.lm_token} if self.lm_token else {}
        return lms.Client(urllib.parse.urlsplit(self.target).netloc, **kwargs)

    def saved_profiles(self):
        try: value = json.loads((ROOT / 'recommendations.json').read_text('utf-8'))
        except (OSError, ValueError) as error:
            raise ValueError('Sparade GPU-profiler kunde inte läsas. Kör GPU-optimeringen först. Ingen modell laddades ur.') from error
        if not isinstance(value, dict): raise ValueError('recommendations.json ska innehålla sparade profiler per modell.')
        return value

    def working_profiles(self):
        """Optional named profiles; never replace the optimizer recommendations."""
        path = ROOT / 'working-profiles.json'
        try:
            if path.stat().st_size > 200000: raise ValueError('Arbetsprofilfilen är för stor.')
            value = json.loads(path.read_text('utf-8'))
        except FileNotFoundError: return {}
        if not isinstance(value, dict): raise ValueError('working-profiles.json ska innehålla profiler per modell.')
        result = {}
        for key, profiles in value.items():
            if not isinstance(key, str) or not isinstance(profiles, dict): raise ValueError('Ogiltig arbetsprofilfil.')
            result[key] = {}
            for identifier, profile in profiles.items():
                if not isinstance(identifier, str) or not identifier or len(identifier) > 100 or not isinstance(profile, dict): raise ValueError('Ogiltigt arbetsprofil-id.')
                name, raw = profile.get('name'), profile.get('config')
                if not isinstance(name, str) or not name or len(name) > 180 or not isinstance(raw, dict): raise ValueError('Arbetsprofilen saknar namn eller inställningar.')
                config = sdk_config(raw)
                ratio = config.get('gpu', {}).get('ratio') if isinstance(config.get('gpu'), dict) else None
                if len(config) != len(raw) or config.get('contextLength') not in (2048, 4096, 8192) or type(ratio) not in (int, float) or not math.isfinite(ratio) or not 0 <= ratio <= 1:
                    raise ValueError('Arbetsprofilen har ogiltiga laddningsinställningar.')
                generation = profile.get('generation', {})
                if not isinstance(generation, dict): raise ValueError('Ogiltiga genereringsinställningar i arbetsprofilen.')
                result[key][identifier] = {'name': name, 'config': config, 'generation': copy.deepcopy(generation)}
        return result

    def working_profile(self, key, identifier, suite=None, reasoning='default'):
        if not isinstance(identifier, str) or not identifier: raise ValueError('Ogiltigt arbetsprofil-id.')
        profile = self.working_profiles().get(key, {}).get(identifier)
        if not profile: raise ValueError('Den valda arbetsprofilen saknas för modellen. Ingen originalprofil används som ersättning.')
        if suite is not None:
            expected = {'temperature': 0, 'seed': 42, 'maxTokens': suite['maxTokens'], 'reasoning': reasoning, 'outputMode': 'schema'}
            if any(k in profile['generation'] and profile['generation'][k] != v for k, v in expected.items()):
                raise ValueError('Kvalitetstestets genereringsinställningar matchar inte den valda arbetsprofilen.')
        return profile

    def working_profile_options(self):
        return {key: [{'id': identifier, **profile} for identifier, profile in profiles.items()]
                for key, profiles in self.working_profiles().items()}

    @staticmethod
    def quality_header(suite, reasoning='default'):
        validate_reasoning(reasoning)
        try: sdk_version = importlib.metadata.version('lmstudio')
        except importlib.metadata.PackageNotFoundError: sdk_version = None
        version = suite.get('gradingVersion', 1)
        return {'task': 'quality', 'agentVersion': AGENT_VERSION, 'runtime': {'python': platform.python_version(), 'sdkVersion': sdk_version}, 'suiteDefinition': copy.deepcopy(suite.get('_source', {k: v for k, v in suite.items() if k != 'hash'})), 'suite': {k: suite[k] for k in ('id', 'name', 'hash', 'repeats', 'maxTokens')}, 'protocol': f'quality-v{version}-schema-' + reasoning + '-reasoning', **({'gradingVersion': 2} if version == 2 else {}), 'outputMode': 'schema', 'temperature': 0, 'seed': 42, 'reasoning': reasoning, 'maxTokens': suite['maxTokens'], 'total': len(suite['cases']) * suite['repeats'], 'completed': 0, 'quality': quality_summary([], suite), 'generation': {'endpoint': '/v1/chat/completions', 'temperature': 0, 'seed': 42, 'max_tokens': suite['maxTokens'], 'stream': False, 'outputMode': 'schema', **({'reasoning_effort': 'none'} if reasoning == 'off' else {})}}

    def saved_config(self, key, model, profiles=None):
        report = (profiles if profiles is not None else self.saved_profiles()).get(key, {})
        config = sdk_config(report.get('config', {}))
        if not config.get('contextLength') or not isinstance(config.get('gpu'), dict) or not isinstance(config['gpu'].get('ratio'), (int, float)):
            raise ValueError('Saknar bekräftad GPU-profil för ' + key + '. Kör GPU-optimeringen först. Ingen modell laddades ur.')
        if model.get('max_context_length', config['contextLength']) < config['contextLength']:
            raise ValueError('Den sparade profilens kontext stöds inte längre av ' + key + '.')
        return config

    def run_quality(self, key, suite, reasoning='default', working_profile_id=None):
        results, client, handle, original, original_id = [], None, None, None, None
        changed, uncertain, complete = False, False, False
        sampler_stop, sampler = threading.Event(), None
        memory_lock, minimum, peak = threading.Lock(), None, None
        memory_problem = None
        total = len(suite['cases']) * suite['repeats']
        self.update(**self.quality_header(suite, reasoning), phase='loading', results=[], winner=None, awakeProtection=keep_awake(True))

        def sample_once():
            nonlocal minimum, peak, memory_problem
            value = self.gpu_reader()
            with memory_lock:
                if minimum is not None and (not value or not isinstance(value.get('freeMiB'), (int, float))): memory_problem = 'VRAM-mätningen försvann under körningen. Körningen jämförs inte.'
            if value:
                with memory_lock:
                    free, used = value.get('freeMiB'), value.get('usedMiB')
                    if isinstance(free, (int, float)): minimum = free if minimum is None else min(minimum, free)
                    if isinstance(used, (int, float)): peak = used if peak is None else max(peak, used)
                self.update(gpu=value)

        def boundary():
            if self.stop.is_set(): raise StopRequested()
            if handle:
                instances = [i['id'] for m in self.rest('/api/v1/models')['models'] for i in m.get('loaded_instances', [])]
                if instances != [handle.identifier]:
                    self.update(isolationFailed=True)
                    raise ValueError('Testmodellen är inte ensam laddad. Körningen stoppades för att undvika missvisande resultat.')
            with memory_lock: free, problem = minimum, memory_problem
            if problem: raise ValueError(problem)
            if free is not None and free < 384: raise ValueError('VRAM-marginalen blev mindre än 384 MiB. Detta är ett tekniskt avbrott, ingen kvalitetsbedömning.')

        def load(config, identifier=None):
            nonlocal handle, changed, uncertain
            if handle:
                try: handle.unload()
                except Exception as error:
                    uncertain = True
                    raise Uncertain('Urladdning kunde inte bekräftas: ' + str(error)) from error
                handle = None
            changed = True
            try:
                handle = client.llm.load_new_instance(model_path, identifier, config=config) if identifier else client.llm.load_new_instance(model_path, config=config)
            except Exception as error:
                if any(s in type(error).__name__.lower() + ' ' + str(error).lower() for s in ('timeout', 'timed out', 'connection', 'communication', 'websocket', 'transport')):
                    uncertain = True
                    raise Uncertain('Laddning kunde inte bekräftas: ' + str(error)) from error
                raise
            actual = sdk_config(handle.get_load_config())
            if any(actual.get(k) != v for k, v in config.items()): raise ValueError('SDK bekräftade inte hela den sparade profilen. Testet jämförs inte.')
            return actual

        def chat(case, budget):
            boundary()
            start = time.perf_counter()
            payload = quality_payload(case, handle.identifier, budget, reasoning=reasoning)
            raw = self.rest('/v1/chat/completions', payload)
            elapsed = time.perf_counter() - start
            choice, usage, stats = raw.get('choices', [{}])[0], raw.get('usage', {}), raw.get('stats', {})
            message = choice.get('message', {})
            text = message.get('content', '')
            reasoning_text = message.get('reasoning_content') or message.get('reasoning')
            sample_once()
            response = {'text': text, 'elapsed': elapsed, 'speed': stats.get('tokens_per_second'), 'input': usage.get('prompt_tokens'), 'output': usage.get('completion_tokens'), 'reasoningTokens': usage.get('completion_tokens_details', {}).get('reasoning_tokens'), 'reasoningCharacters': len(reasoning_text) if isinstance(reasoning_text, str) else None, 'finishReason': choice.get('finish_reason'), 'requestSettings': {k: copy.deepcopy(v) for k, v in payload.items() if k != 'messages'}}
            if reasoning == 'off': response['reasoningVerified'] = reasoning_error(response, reasoning) is None
            return response

        try:
            inventory = self.rest('/api/v1/models')['models']
            model = next((m for m in inventory if m.get('key') == key and m.get('type') == 'llm'), None)
            if not model or model.get('format') not in (None, 'gguf'): raise ValueError('Kvalitetstestet kräver en tillgänglig GGUF-språkmodell.')
            check_reasoning_support(model, reasoning)
            self.update(modelInfo=model_identity(model), reasoningCapabilities=copy.deepcopy((model.get('capabilities') or {}).get('reasoning')))
            if working_profile_id is None:
                config = self.saved_config(key, model)
            else:
                profile = self.working_profile(key, working_profile_id, suite, reasoning)
                config = profile['config']
                if model.get('max_context_length', config['contextLength']) < config['contextLength']:
                    raise ValueError('Den valda arbetsprofilens kontext stöds inte av modellen.')
                self.update(workingProfile={'id': working_profile_id, 'name': profile['name']})
            loaded = model.get('loaded_instances', [])
            instances = [i for m in inventory for i in m.get('loaded_instances', [])]
            if len(loaded) > 1 or len(instances) > len(loaded): raise ValueError('Andra modeller är laddade. Ejecta dem eller använd modellkön; ingen ändring gjordes.')
            boundary()
            client, model_path = self.client(), model.get('selected_variant') or key
            if loaded:
                original_id = loaded[0]['id']
                handle = client.llm.model(original_id)
                original = sdk_config(handle.get_load_config())
                if not original.get('contextLength') or 'gpu' not in original: raise ValueError('Tidigare inställningar kunde inte läsas för återställning.')
            self.update(message='Laddar modellens sparade GPU-profil …')
            selected = load(config, original_id)
            self.update(selectedConfig=selected, instanceId=handle.identifier)
            sample_once()
            def sample_loop():
                while not sampler_stop.wait(.25):
                    try: sample_once()
                    except Exception: pass
            sampler = threading.Thread(target=sample_loop, daemon=True)
            sampler.start()
            boundary()
            self.update(phase='warmup', message='Värmer upp modellen före kvalitetstestet …')
            warmup = {'system': 'Svara endast med JSON enligt schemat.', 'prompt': 'Svara med {"ready":true}.', 'schema': {'type': 'object', 'properties': {'ready': {'type': 'boolean'}}, 'required': ['ready'], 'additionalProperties': False}}
            warmup_response = chat(warmup, 256)
            self.update(warmup=warmup_response)
            if reasoning_error(warmup_response, reasoning): raise ValueError(reasoning_error(warmup_response, reasoning))
            for repeat in range(suite['repeats']):
                for case in suite['cases']:
                    boundary()
                    row = {'caseId': case['id'], 'name': case['name'], 'repeat': repeat + 1, 'error': None}
                    self.update(phase='case', currentCaseId=case['id'], currentRepeat=repeat + 1, message='Kvalitetstest ' + str(len(results)+1) + '/' + str(total) + ' · ' + case['name'])
                    try:
                        response = chat(case, suite['maxTokens'])
                        row.update(response)
                        row.update(grade_quality(response, case, suite['maxTokens']))
                        if reasoning_error(response, reasoning): row['error'] = reasoning_error(response, reasoning)
                        row['diagnostics'] = response_diagnostics(row, selected.get('contextLength'), suite['maxTokens'])
                        if row['diagnostics']['status'] in ('context_limit', 'context_and_output_limit'):
                            row['error'] = 'Kontextgränsen nåddes enligt tokenstatistiken: ' + str(row['input']) + ' in + ' + str(row['output']) + ' ut = ' + str(row['input'] + row['output']) + ' token. Sparad kontext: ' + str(selected['contextLength']) + '. En högre utdata-budget ensam hjälper inte. Uppgiften poängsätts inte.'
                    except urllib.error.HTTPError as error:
                        row['error'] = 'API-fel ' + str(error.code) + ': ' + error.read(4096).decode('utf-8', errors='replace')
                    results.append(row)
                    with memory_lock: free = minimum
                    self.update(results=copy.deepcopy(results), completed=len(results), quality=quality_summary(results, suite, free))
                    if row.get('reasoningVerified') is False: raise ValueError(row['error'])
            boundary()
            with memory_lock: free = minimum
            quality = quality_summary(results, suite, free)
            complete = quality['comparable']
            message = 'Kvalitetstestet är klart. Granska poäng, kritiska fel och motiveringar; den sparade GPU-profilen används.' if complete else 'Några uppgifter fick tekniska fel. Resultatet används inte i modelljämförelsen.'
            if quality['tokenLimited']:
                message = f"{quality['tokenLimited']} uppgifter avbröts vid tokengränsen {suite['maxTokens']}. Ingen sammanlagd kvalitetspoäng ges. Välj en högre gemensam budget och kontrollera att underlag och svar ryms i den sparade kontexten."
                if any(r.get('diagnostics', {}).get('status') in ('context_limit', 'context_and_output_limit') for r in results):
                    message = f"{quality['tokenLimited']} svar avbröts av en längdgräns. Tokenstatistiken visar att kontexten tog slut i minst ett svar. Öka kontexten och kontrollera GPU-profilen innan omkörning; en högre utdata-budget ensam hjälper inte. Ingen sammanlagd kvalitetspoäng ges."
            self.update(status='complete' if complete else 'error', message=message, quality=quality)
        except StopRequested: self.update(status='stopped', message='Kvalitetstestet stoppades efter pågående anrop.')
        except Uncertain as error:
            uncertain = True
            self.update(status='error', message=str(error))
        except Exception as error: self.update(status='error', message=str(error))
        finally:
            sampler_stop.set()
            if sampler: sampler.join(timeout=2)
            if not complete and changed and not uncertain and client:
                try:
                    if handle: handle.unload(); handle = None
                    if original:
                        handle = client.llm.load_new_instance(model_path, original_id, config=original)
                        restored = sdk_config(handle.get_load_config())
                        if any(restored.get(k) != v for k, v in original.items()): raise ValueError('Återställningen kunde inte bekräftas.')
                    self.update(restoration='restored' if original else 'unloaded')
                except Exception as error: self.update(restoration='failed', message=self.snapshot()['message'] + ' Återställning misslyckades: ' + str(error))
            elif uncertain: self.update(restoration='unknown', message=self.snapshot()['message'] + ' Kontrollera aktuell modell i LM Studio; inga ytterligare modelländringar skickades.')
            elif not complete: self.update(restoration='unchanged')
            if client:
                try: client.close()
                except Exception: pass
            with memory_lock: free, used = minimum, peak
            quality = quality_summary(results, suite, free)
            quality['comparable'] = quality['comparable'] and complete
            self.update(results=copy.deepcopy(results), quality=quality, minFreeMiB=free, peakUsedMiB=used, finished=True)
            try: self.save_history()
            except OSError as error: self.update(historyError='Historiken kunde inte sparas: ' + str(error))
            if not self.queue or self.queue.get('finished'): keep_awake(False)

    def run(self, key, context, output_mode='schema'):
        results, handle, original, client, changed, uncertain, chosen = [], None, None, None, False, False, False
        original_id = None
        def boundary():
            if self.stop.is_set(): raise StopRequested()
            if self.job.get('batchId') and handle:
                instances = [i['id'] for m in self.rest('/api/v1/models')['models'] for i in m.get('loaded_instances', [])]
                if instances != [handle.identifier]:
                    self.update(isolationFailed=True)
                    raise ValueError('En annan modell är laddad eller testinstansen saknas. Modellkön stoppas.')
        self.update(awakeProtection=keep_awake(True))
        try:
            model = next((m for m in self.rest('/api/v1/models')['models'] if m.get('key') == key and m.get('type') == 'llm'), None)
            if not model: raise ValueError('Språkmodellen finns inte längre på servern.')
            self.update(modelInfo=model_identity(model))
            if model.get('format') not in (None, 'gguf'): raise ValueError('Autotestet kräver en GGUF-modell på Windows.')
            if len(model.get('loaded_instances', [])) > 1: raise ValueError('Vald modell har flera instanser. Behåll en innan testet.')
            if model.get('max_context_length', context) < context: raise ValueError('Modellen stöder inte kontextlängden.')
            boundary()
            client = self.client()
            loaded = model.get('loaded_instances', [])
            if loaded:
                original_id = loaded[0]['id']
                handle = client.llm.model(original_id)
                original = sdk_config(handle.get_load_config())
                if not original.get('contextLength') or 'gpu' not in original: raise ValueError('Kunde inte läsa kontext och GPU-inställningar för återställning. Ingen ändring gjordes.')
            initial_gpu = self.gpu_reader()
            adaptive = bool(initial_gpu and isinstance(initial_gpu.get('freeMiB'), (int, float)) and initial_gpu.get('totalMiB', 0) > 0)
            self.update(searchVersion=1 if adaptive else 0, searchMode='adaptive' if adaptive else 'limited', gpu=initial_gpu)
            reasoning = 'off' if output_mode == 'prompt' and 'off' in model.get('capabilities', {}).get('reasoning', {}).get('allowed_options', []) else None
            model_path = model.get('selected_variant') or key
            def load(config, identifier=None):
                nonlocal handle, changed, uncertain
                if handle:
                    try: handle.unload()
                    except Exception as error:
                        uncertain = True
                        raise Uncertain('Urladdning kunde inte bekräftas: ' + str(error)) from error
                    handle = None
                changed = True
                try:
                    handle = client.llm.load_new_instance(model_path, identifier, config=config) if identifier else client.llm.load_new_instance(model_path, config=config)
                except Exception as error:
                    # Known SDK server failures are terminal; transport failures may still be running.
                    kind = type(error).__name__.lower()
                    if any(x in kind + ' ' + str(error).lower() for x in ('timeout', 'timed out', 'connection', 'communication', 'websocket', 'transport')):
                        uncertain = True
                        raise Uncertain('Laddning kunde inte bekräftas: ' + str(error)) from error
                    raise
                actual = sdk_config(handle.get_load_config())
                for field in ('contextLength', 'evalBatchSize', 'flashAttention', 'numExperts', 'offloadKVCacheToGpu'):
                    if field in config and actual.get(field) != config[field]: raise ValueError('Inställningen ' + field + ' bekräftades inte av SDK.')
                requested_gpu = config.get('gpu', {}).get('ratio') if isinstance(config.get('gpu'), dict) else None
                actual_gpu = actual.get('gpu', {}).get('ratio') if isinstance(actual.get('gpu'), dict) else None
                if isinstance(requested_gpu, (int, float)) and (not isinstance(actual_gpu, (int, float)) or abs(actual_gpu - requested_gpu) > .001):
                    raise ValueError('GPU-andelen bekräftades inte av SDK. Profilen jämförs inte.')
                if self.job.get('batchId'):
                    instances = [i['id'] for m in self.rest('/api/v1/models')['models'] for i in m.get('loaded_instances', [])]
                    if instances != [handle.identifier]:
                        self.update(isolationFailed=True)
                        raise ValueError('En annan modell är laddad eller testinstansen saknas. Modellkön stoppas för att undvika missvisande mätningar.')
                return actual
            def chat(check, max_tokens=1024):
                prompt = check if isinstance(check, str) else check['prompt']
                body = {'model': handle.identifier, 'input': prompt, 'system_prompt': 'Svara endast med giltig JSON när JSON efterfrågas. Hitta inte på erfarenheter eller certifieringar.', 'temperature': .2, 'max_output_tokens': max_tokens, 'stream': False, 'store': False}
                if reasoning: body['reasoning'] = reasoning
                if output_mode == 'schema':
                    item = check if isinstance(check, dict) else {'prompt': 'Svara med {"ready":true}.', 'schema': {'type': 'object', 'properties': {'ready': {'type': 'boolean'}}, 'required': ['ready'], 'additionalProperties': False}}
                    body = {'model': handle.identifier, 'messages': [{'role': 'system', 'content': 'Bedöm bara information i underlaget. Hitta inte på erfarenheter eller certifieringar. Svara med JSON enligt schemat.'}, {'role': 'user', 'content': item['prompt']}], 'response_format': {'type': 'json_schema', 'json_schema': {'name': 'job_check', 'strict': True, 'schema': item['schema']}}, 'temperature': 0, 'seed': 42, 'max_tokens': max_tokens, 'stream': False}
                else: body['temperature'] = 0
                start = time.perf_counter()
                raw = self.rest('/v1/chat/completions' if output_mode == 'schema' else '/api/v1/chat', body)
                text = raw.get('choices', [{}])[0].get('message', {}).get('content', '') if output_mode == 'schema' else '\n\n'.join(o.get('content', '') for o in raw.get('output', []) if o.get('type') == 'message')
                stats = raw.get('stats', {})
                usage = raw.get('usage', {})
                message = raw.get('choices', [{}])[0].get('message', {})
                reasoning_text = message.get('reasoning_content') or message.get('reasoning')
                return {'text': text, 'elapsed': time.perf_counter()-start, 'speed': stats.get('tokens_per_second'), 'input': usage.get('prompt_tokens', stats.get('input_tokens')), 'output': usage.get('completion_tokens', stats.get('total_output_tokens')), 'reasoningTokens': usage.get('completion_tokens_details', {}).get('reasoning_tokens', stats.get('reasoning_output_tokens')), 'reasoningCharacters': len(reasoning_text) if isinstance(reasoning_text, str) else None, 'finishReason': raw.get('choices', [{}])[0].get('finish_reason')}

            def completion(max_tokens):
                start = time.perf_counter()
                raw = self.rest('/v1/completions', {'model': handle.identifier, 'prompt': PROBE_PROMPT, 'temperature': 0, 'seed': 42, 'max_tokens': max_tokens, 'stream': False})
                elapsed = time.perf_counter() - start
                output = raw.get('usage', {}).get('completion_tokens')
                speed = raw.get('stats', {}).get('tokens_per_second')
                return {'elapsed': elapsed, 'output': output, 'speed': speed if isinstance(speed, (int, float)) and speed > 0 else output / elapsed if isinstance(output, (int, float)) and output > 0 and elapsed > 0 else None, 'approximate': not (isinstance(speed, (int, float)) and speed > 0)}

            def evaluate(profile, stage='probe', row=None):
                boundary()
                if row is None:
                    row = {**profile, 'stage': stage, 'passed': 0 if stage == 'quality' else None, 'elapsed': None, 'speed': None, 'checks': [], 'error': None, 'minFreeMiB': None, 'peakUsedMiB': None}
                    results.append(row)
                else: row.update(stage=stage, passed=0, checks=[])
                self.update(message=('JSON-kontroll: ' if stage == 'quality' else 'Kort prestandaprov: ') + profile['name'])
                sampling_stop = threading.Event()
                memory_lock = threading.Lock()
                def sample_once():
                    data = self.gpu_reader()
                    if data and isinstance(data.get('freeMiB'), (int, float)):
                        with memory_lock:
                            row['minFreeMiB'] = min(row['minFreeMiB'] if row['minFreeMiB'] is not None else data['freeMiB'], data['freeMiB'])
                            row['peakUsedMiB'] = max(row['peakUsedMiB'] or 0, data['usedMiB'])
                        self.update(gpu=data)
                    elif adaptive: row['memoryUnavailable'] = True
                def sample():
                    while not sampling_stop.is_set():
                        sample_once()
                        sampling_stop.wait(1)
                sampler = threading.Thread(target=sample, daemon=True)
                def memory_safe():
                    if row.get('memoryUnavailable'): raise ValueError('VRAM-mätningen försvann. Den adaptiva sökningen avbryts.')
                    return row['minFreeMiB'] is None or row['minFreeMiB'] >= VRAM_RESERVE_MIB
                try:
                    row['effectiveConfig'] = load(profile['config'])
                    sample_once()
                    sampler.start()
                    if memory_safe():
                        boundary()
                        if stage == 'probe': completion(32)
                        else: chat('Svara bara OK.', 256)
                        sample_once(); boundary()
                    if stage == 'probe' and memory_safe():
                        measurements = []
                        for _ in range(2):
                            boundary()
                            output = completion(PROBE_TOKENS)
                            sample_once()
                            if not memory_safe(): break
                            if not isinstance(output['output'], (int, float)) or output['output'] < 32 or output['speed'] is None:
                                raise ValueError('Prestandaprovet gav färre än 32 token eller saknar tokenstatistik; ingen hastighet kan jämföras.')
                            measurements.append(output)
                        if len(measurements) == 2:
                            row['probe'] = {'tokensLimit': PROBE_TOKENS, 'samples': measurements, 'speed': statistics.median(m['speed'] for m in measurements), 'approximate': any(m['approximate'] for m in measurements)}
                    elif stage == 'quality' and memory_safe():
                        for repeat in range(2):
                            for check in self.checks:
                                boundary()
                                if not memory_safe(): break
                                self.update(message=f"{profile['name']} · {check['name']}, omgång {repeat+1}/2")
                                output = chat(check)
                                sample_once()
                                assessment = assess(output['text'], check['expected'])
                                row['checks'].append({**output, 'name': check['name'], **assessment})
                                row['passed'] += int(assessment['passed'])
                        if row['checks']:
                            row['elapsed'] = statistics.median(c['elapsed'] for c in row['checks'])
                            speeds = [c['speed'] for c in row['checks'] if isinstance(c['speed'], (int, float))]
                            row['speed'] = statistics.median(speeds) if speeds else None
                except ConfigReadError as error:
                    row['error'] = str(error)
                    raise
                except (StopRequested, Uncertain): raise
                except Exception as error:
                    row['error'] = str(error)
                    row['outOfMemory'] = any(word in str(error).lower() for word in ('out of memory', 'out_of_memory', 'failed to allocate', 'not enough memory', 'not enough vram', 'cudamalloc'))
                finally:
                    sampling_stop.set()
                    if sampler.is_alive(): sampler.join(timeout=4)
                row['memorySafe'] = not row.get('memoryUnavailable') and not row.get('outOfMemory') and (row['minFreeMiB'] is None or row['minFreeMiB'] >= VRAM_RESERVE_MIB)
                self.update(results=copy.deepcopy(results))
                return row

            if adaptive:
                search = OffloadSearch(model.get('size_bytes'), initial_gpu['totalMiB'])
                base = {**(original or {}), 'contextLength': context, 'flashAttention': True, 'evalBatchSize': 256}
                # Toggle KV cache only when this SDK can read it back for verification/rollback.
                cache_readable = isinstance((original or {}).get('offloadKVCacheToGpu'), bool)
                if cache_readable: base['offloadKVCacheToGpu'] = False
                gpu_base = original.get('gpu', {}) if original and isinstance(original.get('gpu'), dict) else {}
                def profile_for(percent, batch=256, cache=None):
                    config = {**base, 'gpu': {**gpu_base, 'ratio': percent / 100}, 'evalBatchSize': batch}
                    if cache is not None: config['offloadKVCacheToGpu'] = cache
                    cache_name = 'på' if config.get('offloadKVCacheToGpu') is True else 'av' if config.get('offloadKVCacheToGpu') is False else 'standard'
                    return {'name': f'GPU {percent} % · batch {batch} · GPU-cache {cache_name}', 'config': config, 'baseline': config == original}
                while (percent := search.next_percent()) is not None:
                    row = evaluate(profile_for(percent))
                    if row.get('memoryUnavailable') or (row['error'] and not row.get('outOfMemory')): raise ValueError(row['error'] or 'VRAM-mätningen försvann.')
                    if percent == 0 and not original and row.get('effectiveConfig'):
                        base = {**row['effectiveConfig'], 'contextLength': context, 'flashAttention': True, 'evalBatchSize': 256}
                        gpu_base = base.get('gpu', {}) if isinstance(base.get('gpu'), dict) else {}
                        cache_readable = isinstance(base.get('offloadKVCacheToGpu'), bool)
                        if cache_readable:
                            base['offloadKVCacheToGpu'] = False
                            if row['effectiveConfig'].get('offloadKVCacheToGpu') is True:
                                row = evaluate(profile_for(0))
                                if row['error']: raise ValueError(row['error'])
                    search.record(percent, row['memorySafe'], (row.get('probe') or {}).get('speed'))
                self.update(searchStopReason=search.reason, searchSamples=copy.deepcopy(search.samples), probeProtocol={'endpoint': '/v1/completions', 'maxTokens': PROBE_TOKENS, 'repeats': 2, 'temperature': 0, 'seed': 42}, cacheNote=None if cache_readable else 'SDK visar inte KV-cache-inställningen; den ändrades inte.')
                safe = [r for r in results if r.get('memorySafe') and not r['error'] and r.get('probe')]
                if safe:
                    best = max(safe, key=lambda r: (r['probe']['speed'], r['minFreeMiB'] or 0))
                    percent = round(best['config']['gpu']['ratio'] * 100)
                    variants = [(512, False if cache_readable else None)] + ([(256, True), (512, True)] if cache_readable else [])
                    unsafe_cache = False
                    for batch, cache in variants:
                        if cache is True and unsafe_cache: continue
                        row = evaluate(profile_for(percent, batch, cache))
                        if row.get('memoryUnavailable') or (row['error'] and not row.get('outOfMemory')): raise ValueError(row['error'] or 'VRAM-mätningen försvann.')
                        if cache is True and not row['memorySafe']: unsafe_cache = True
                    # Preserve a comparable current profile as an optional baseline.
                    original_ratio = original.get('gpu', {}).get('ratio') if original and isinstance(original.get('gpu'), dict) else None
                    if original and original.get('contextLength') == context and isinstance(original_ratio, (int, float)) and (search.high is None or original_ratio * 100 < search.high) and not any(r['config'] == original for r in results):
                        evaluate({'name': 'Nuvarande inställningar', 'config': original, 'baseline': True})
                candidates = sorted((r for r in results if r.get('memorySafe') and not r['error'] and r.get('probe')), key=lambda r: (r['probe']['speed'], r['minFreeMiB'] or 0), reverse=True)
                finalists = candidates[:3]
                baseline = next((r for r in candidates if r.get('baseline') and r['probe']['speed'] >= candidates[0]['probe']['speed'] / 1.1), None) if candidates else None
                if baseline and baseline not in finalists: finalists[-1] = baseline
                self.update(finalists=[r['name'] for r in finalists], total=len(results)+len(finalists), completed=len(results))
                for index, row in enumerate(finalists):
                    evaluate(row, 'quality', row)
                    if row.get('memoryUnavailable'): raise ValueError('VRAM-mätningen försvann. Inga fler profiler provas.')
                    self.update(completed=len(results)+index+1)
                # Longer JSON requests can exceed the VRAM usage of a short probe.
                # Try up to three remaining measured-safe profiles before giving up.
                memory_rejected = any(r.get('outOfMemory') or (r.get('minFreeMiB') is not None and r['minFreeMiB'] < VRAM_RESERVE_MIB) for r in finalists)
                if not choose_winner(results) and memory_rejected:
                    fallback = [r for r in candidates if r not in finalists and r.get('memorySafe') and not r.get('error')][:3]
                    reason = 'JSON-proven behövde mer GPU-minne än de korta proven. Provar tidigare uppmätta profiler med tillräcklig minnesmarginal.'
                    self.update(fallbackReason=reason, fallbackProfiles=[], total=len(results)+len(finalists)+len(fallback))
                    for index, row in enumerate(fallback):
                        self.update(fallbackProfiles=[r['name'] for r in fallback[:index+1]])
                        evaluate(row, 'quality', row)
                        if row.get('memoryUnavailable'): raise ValueError('VRAM-mätningen försvann. Inga fler profiler provas.')
                        self.update(completed=len(results)+len(finalists)+index+1)
                        if choose_winner(results): break
                    self.update(total=self.snapshot()['completed'])
            else:
                rows = profiles(model.get('size_bytes'), context, initial_gpu, original)
                self.update(total=len(rows), searchStopReason='Ingen VRAM-mätning. Endast ett begränsat test med förvalda GPU-andelar kördes.')
                for profile in rows: evaluate(profile, 'quality')
            boundary()
            winner = choose_winner(results)
            reason = selection_reasons(results, winner)
            self.update(selectionReason=reason)
            if not winner:
                if not any(r['checks'] for r in results):
                    self.update(status='error', message='Inga kandidater kunde få JSON-test. Se prestandaprov, minnesmarginaler och tekniska fel. Modellens kvalitet har inte bedömts.')
                else:
                    self.update(status='no_winner', message='Ingen provad profil klarade både 4/4 JSON-test och tillräcklig VRAM-marginal. Se minne, formatfel och innehållsfel.')
            else:
                self.update(message='Laddar den valda profilen …')
                selected_config = load(winner['config'], original_id)
                boundary()
                report = {'model': key, 'modelInfo': model_identity(model), 'instanceId': handle.identifier, 'batchId': self.job.get('batchId'), 'config': selected_config, 'generation': {'temperature': 0, 'maxTokens': 1024, 'seed': 42 if output_mode == 'schema' else None, 'reasoning': reasoning or 'default', 'outputMode': output_mode}, 'testedAt': time.strftime('%Y-%m-%dT%H:%M:%S%z'), 'profile': winner['name'], 'selectionReason': reason, 'searchStopReason': self.snapshot().get('searchStopReason'), 'fallbackReason': self.snapshot().get('fallbackReason'), 'fallbackProfiles': self.snapshot().get('fallbackProfiles'), 'benchmarkVersion': 2, 'searchVersion': 1 if adaptive else 0, 'results': results}
                chosen = True
                try:
                    all_path = ROOT / 'recommendations.json'
                    all_reports = json.loads(all_path.read_text('utf-8')) if all_path.exists() else {}
                    if not isinstance(all_reports, dict): raise ValueError('recommendations.json har fel format; filen skrevs inte över.')
                    all_reports[key] = {k: v for k, v in report.items() if k != 'results'}
                    for path, data in ((all_path, all_reports), (ROOT / 'recommended.json', report)):
                        temp = path.with_suffix('.tmp')
                        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), 'utf-8')
                        temp.replace(path)
                except (OSError, ValueError) as error: self.update(reportError='Profilen är laddad men rekommendationsfilen kunde inte sparas: ' + str(error))
                self.update(status='complete', message='Vald profil är laddad. Inställningarna visas i panelen.', winner=copy.deepcopy(winner), selectedConfig=selected_config, instanceId=handle.identifier, reasoning=reasoning or 'default', temperature=0, seed=42 if output_mode == 'schema' else None, maxTokens=1024)
        except StopRequested:
            self.update(status='stopped', message='Testet stoppades efter pågående anrop.')
        except Uncertain as error:
            uncertain = True
            self.update(status='error', message=str(error))
        except Exception as error:
            self.update(status='error', message=str(error))
        finally:
            if not chosen and changed and not uncertain and client:
                try:
                    self.update(message=self.snapshot()['message'] + ' Återställer tidigare SDK-inställningar …')
                    if handle: handle.unload(); handle = None
                    if original:
                        handle = client.llm.load_new_instance(model_path, original_id, config=original)
                        restored = sdk_config(handle.get_load_config())
                        if any(restored.get(k) != v for k, v in original.items()): raise ValueError('SDK bekräftade inte tidigare inställningar efter återställningen.')
                    self.update(restoration='restored' if original else 'unloaded', message=self.snapshot()['message'] + (' Återställt.' if original else ' Modellen var inte laddad före testet och har urladdats igen.'))
                except Exception as error: self.update(restoration='failed', message=self.snapshot()['message'] + ' Återställning misslyckades: ' + str(error))
            elif uncertain:
                self.update(restoration='unknown', message=self.snapshot()['message'] + ' Kontrollera aktuell modell i LM Studio; inga ytterligare modelländringar skickades.')
            elif not chosen: self.update(restoration='unchanged')
            if client:
                try: client.close()
                except Exception: pass
            if not chosen: selection_reasons(results, None)
            self.update(results=copy.deepcopy(results), finished=True)
            self.update(outputMode=output_mode, benchmarkVersion=2)
            try: self.save_history()
            except OSError as error: self.update(historyError='Kunde inte spara historiken på Windows: ' + str(error))
            if not self.queue or self.queue.get('finished'): keep_awake(False)


class AgentServer(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, address, service):
        super().__init__(address, Handler)
        self.service = service
        self.origin = f'http://{address[0]}:{self.server_port}'


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_): pass
    def allowed(self):
        if self.headers.get('Host') != urllib.parse.urlsplit(self.server.origin).netloc:
            self.send_json(403, {'error': 'Ogiltig Host.'}); return False
        origin = self.headers.get('Origin')
        if origin and origin not in (SITE_ORIGIN, self.server.origin):
            self.send_json(403, {'error': 'Webbplatsen är inte tillåten.'}); return False
        if not ipaddress.ip_address(self.client_address[0]).is_private:
            self.send_json(403, {'error': 'Endast lokalt nätverk tillåts.'}); return False
        return True
    def authenticated(self):
        token = self.headers.get('X-Bridge-Token', '') or self.headers.get('Authorization', '').removeprefix('Bearer ')
        if not secrets.compare_digest(token, self.server.service.token):
            self.send_json(401, {'error': {'message': 'Ange Windows-agentens token i Anslutningshjälp.'}}); return False
        return True
    def send_data(self, code, data, content_type):
        self.send_response(code)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if SITE_ORIGIN and self.headers.get('Origin') == SITE_ORIGIN:
            self.send_header('Access-Control-Allow-Origin', SITE_ORIGIN)
            self.send_header('Vary', 'Origin')
        self.end_headers()
        try: self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError): pass
    def send_json(self, code, data): self.send_data(code, json.dumps(data, ensure_ascii=False).encode(), 'application/json; charset=utf-8')
    def do_OPTIONS(self):
        if not self.allowed(): return
        self.send_response(204)
        if SITE_ORIGIN and self.headers.get('Origin') == SITE_ORIGIN:
            self.send_header('Access-Control-Allow-Origin', SITE_ORIGIN)
            self.send_header('Access-Control-Allow-Methods', 'GET, POST, OPTIONS')
            self.send_header('Access-Control-Allow-Headers', 'Content-Type, Authorization, X-Bridge-Token')
        self.end_headers()
    def do_GET(self):
        if not self.allowed(): return
        path = '/index.html' if self.path == '/' else self.path
        if path in ASSETS:
            data = (ROOT / path[1:]).read_bytes()
            if path == '/index.html':
                token = self.server.service.token if ipaddress.ip_address(self.client_address[0]).is_loopback else ''
                config = {'token': token, 'target': self.server.service.target, 'windows': True}
                data = data.decode().replace('<script type="module" src="app.mjs"></script>', '<script>globalThis.LOCAL_BRIDGE='+json.dumps(config)+';</script><script type="module" src="app.mjs"></script>').encode()
            self.send_data(200, data, ASSETS[path]); return
        if not self.authenticated(): return
        if path == '/agent/job': self.send_json(200, self.server.service.snapshot() or {'status': 'idle'}); return
        if path == '/agent/history': self.send_json(200, {'jobs': self.server.service.history_snapshot()}); return
        if path == '/agent/export': self.send_json(200, self.server.service.export_report()); return
        if path in PROXY_GET:
            try:
                data = self.server.service.rest(path)
                if path == '/api/v1/models':
                    try: sdk_version = importlib.metadata.version('lmstudio')
                    except importlib.metadata.PackageNotFoundError: sdk_version = None
                    data['windows_agent'] = {'version': AGENT_VERSION, 'sdkVersion': sdk_version, 'reportExport': True, 'qualityBench': True, 'qualityReasoning': True, 'gpuTuning': True, 'gpuControl': 'ratio', 'adaptiveGpu': True, 'modelQueue': True, 'structuredTests': True, 'history': True, 'backgroundJobs': True, 'gpu': self.server.service.gpu_reader(), 'job': self.server.service.snapshot()}
                    data['windows_agent'].update(workingProfileSelection=True, workingProfiles=self.server.service.working_profile_options())
                    data['windows_agent']['qualityGradingVersions'] = [1, 2]
                self.send_json(200, data)
            except Exception as error: self.send_json(getattr(error, 'code', 502), {'error': {'message': str(error)}})
            return
        self.send_json(404, {'error': 'Sökvägen stöds inte.'})
    def do_POST(self):
        if not self.allowed() or not self.authenticated(): return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 2*1024**2: raise ValueError('Ogiltig JSON-storlek.')
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict): raise ValueError('Förväntade ett JSON-objekt.')
            if self.path == '/agent/export':
                suite = body.get('suite')
                if suite is not None: validate_suite(suite)
                self.send_json(200, self.server.service.export_report(suite)); return
            if self.path == '/agent/optimize':
                task = body.get('task', 'tune')
                if task not in ('tune', 'quality'): raise ValueError('Ogiltig testtyp.')
                suite = body.get('suite') if task == 'quality' else None
                if task == 'quality' and not isinstance(suite, dict): raise ValueError('Välj en kvalitetstestfil först.')
                output = 'schema' if suite else body.get('outputMode', 'schema')
                reasoning = body.get('reasoning', 'default')
                profile_id = body.get('workingProfileId')
                if 'models' in body:
                    if profile_id is not None: raise ValueError('Välj en modell för en separat arbetsprofil, inte en modellkö.')
                    job_id = self.server.service.start_queue(body['models'], body.get('context', 4096), output, suite, reasoning)
                elif profile_id is not None:
                    job_id = self.server.service.start(body.get('model'), body.get('context', 4096), output, suite, reasoning, profile_id)
                else: job_id = self.server.service.start(body.get('model'), body.get('context', 4096), output, suite, reasoning)
                self.send_json(202, {'id': job_id, 'status': 'running'}); return
            if self.path == '/agent/stop':
                self.server.service.stop.set(); self.send_json(200, {'status': 'stop_requested'}); return
            if self.path in PROXY_POST:
                if self.server.service.snapshot() and not self.server.service.snapshot().get('finished', False): self.send_json(409, {'error': 'Autotest pågår. Vänta tills det är klart.'}); return
                self.send_json(200, self.server.service.rest(self.path, body)); return
            self.send_json(404, {'error': 'Sökvägen stöds inte.'})
        except ValueError as error: self.send_json(400, {'error': {'message': str(error)}})
        except Exception as error: self.send_json(getattr(error, 'code', 502), {'error': {'message': str(error)}})


def main():
    parser = argparse.ArgumentParser(description='Windows-agent för privat lokal AI-optimering.')
    parser.add_argument('--listen', default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8765)
    parser.add_argument('--lm-port', type=int, default=1234)
    args = parser.parse_args()
    try:
        address = ipaddress.ip_address(args.listen)
        if address.version != 4 or not address.is_private or address.is_unspecified: raise ValueError()
    except ValueError: parser.error('--listen måste vara en lokal IP-adress.')
    token_path = ROOT / 'agent-token.txt'
    token = token_path.read_text().strip() if token_path.exists() else secrets.token_urlsafe(32)
    if not token_path.exists(): token_path.write_text(token)
    service = Service(f'http://127.0.0.1:{args.lm_port}', token)
    servers = []
    try:
        for host in dict.fromkeys(['127.0.0.1', args.listen]):
            server = AgentServer((host, args.port), service)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            servers.append(server)
    except OSError as error:
        for server in servers: server.shutdown(); server.server_close()
        parser.exit(1, f'Kunde inte starta på {args.listen}: {error}\nKontrollera datorns IP-adress eller använd --listen DIN-IP.\n')
    print(f'Windows-agent v{AGENT_VERSION} körs. GPU-styrning via LM Studio SDK.\nPå MacBooken: öppna http://{args.listen}:{args.port}\nAnge agentens token från agent-token.txt i Anslutningshjälp.\nLokalt på Windows: http://127.0.0.1:{args.port}\nTesthistorik: test-history.json\nAvsluta med Ctrl+C. LM Studio behöver vara igång.', flush=True)
    print('Programfil: ' + str(ROOT / 'agent.py'), flush=True)
    webbrowser.open(f'http://127.0.0.1:{args.port}')
    try:
        while True: time.sleep(.5)
    except KeyboardInterrupt:
        service.stop.set()
        print('Stopp begärt. Pågående test avslutas efter aktuellt anrop och försöker återställa modellen.', flush=True)
        while (service.snapshot() or {}).get('status') == 'running' or ((service.snapshot() or {}).get('id') and not (service.snapshot() or {}).get('finished')): time.sleep(.5)
    finally:
        for server in servers: server.shutdown(); server.server_close()


if __name__ == '__main__': main()
