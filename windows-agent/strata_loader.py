"""Start only this experiment's Strata process, guarded throughout model loading."""
from datetime import datetime, timezone
import argparse
import copy
import hashlib
import importlib.metadata
import json
from pathlib import Path
import subprocess
import sys
import time
import uuid

import psutil
import requests

from reporting import atomic_json
from telemetry import HardwareGuard
from agent import keep_awake

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'experiments' / 'dual-gpu-20261017' / 'strata-loader'
MODEL_SHA256 = {
    'Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-00001-of-00002.gguf': '4c1eb2ceb4915e1192f4f386021897bde56a97f40a0bb78bb86465e0f7d2aca3',
    'Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-00002-of-00002.gguf': '316b46f3a2dbd68c900f43136ab9449f9dcc3725dfd8c794847c204bc161e113',
}


def model_spec(profile):
    if profile == 'strata':
        return ('strata-iq3_s.json', 52 * 10**9, 'ed59f92082b1e93c0e96d60a8b11aab089b52f09',
                [{'path': ROOT / 'Strata-data/models/IQ3_S' / filename, 'sha256': digest}
                 for filename, digest in MODEL_SHA256.items()])
    additions = json.loads((ROOT / 'strata-model-additions.json').read_text('utf-8'))
    spec = next(row for row in additions if row['id'] == profile)
    tag = 'swift-IQ2_XS' if profile == 'strata-swift-iq2' else 'IQ2_XS'
    return ('strata-' + tag.lower() + '.json', 41 * 10**9, spec['revision'],
            [{'path': ROOT / 'Strata-data/models' / tag / Path(row['filename']).name,
              'sha256': row['sha256']} for row in spec['files']])


def main():
    global OUT
    parser = argparse.ArgumentParser()
    parser.add_argument('--context', type=int, choices=[8192, 16384], default=8192)
    parser.add_argument('--profile', choices=['strata', 'strata-iq2', 'strata-swift-iq2'], default='strata')
    parser.add_argument('--output-root', type=Path)
    parser.add_argument('--layer-split')
    parser.add_argument('--prefill', choices=['auto:512', 'auto:1024'], default='auto:512')
    options = parser.parse_args()
    if options.output_root: OUT = options.output_root / 'strata-loader'
    run_directory = OUT / (options.profile + '-' + str(options.context) + '-' + uuid.uuid4().hex[:10])
    run_directory.mkdir(parents=True, exist_ok=False)
    state = {'status': 'preflight', 'phase': 'verifying_files', 'profile': options.profile,
             'startedAt': datetime.now(timezone.utc).isoformat(), 'contextLength': options.context,
             'resultDirectory': str(run_directory)}
    atomic_json(run_directory / 'status.json', state)
    atomic_json(OUT / 'status.json', state)
    try:
        return load(options, run_directory, state)
    except Exception as error:
        # Preserve failures before HardwareGuard/model loading too (missing files, hashes, RAM, busy APIs).
        state.update(status='error', error=str(error), finishedAt=datetime.now(timezone.utc).isoformat())
        atomic_json(run_directory / 'status.json', state)
        atomic_json(OUT / 'status.json', state)
        print('STRATA PREFLIGHT STOPPED: ' + str(error), flush=True)
        return 1


def load(options, run_directory, state):
    config_name, minimum_ram, revision, model_files = model_spec(options.profile)
    config = ROOT / 'Strata' / config_name
    if not config.is_file(): raise ValueError('Strata setup is not complete')
    verified_models = []
    state.update(totalVerificationBytes=sum(row['path'].stat().st_size for row in model_files), verifiedBytes=0)
    last_publish = 0
    for model_file_spec in model_files:
        model_path, expected = model_file_spec['path'], model_file_spec['sha256']
        print('Verifying ' + model_path.name, flush=True)
        state['verifyingFile'] = model_path.name
        digest = hashlib.sha256()
        with model_path.open('rb') as model_file:
            while chunk := model_file.read(8 * 1024 * 1024):
                digest.update(chunk)
                state['verifiedBytes'] += len(chunk)
                if time.monotonic() - last_publish >= 1:
                    atomic_json(run_directory / 'status.json', state)
                    atomic_json(OUT / 'status.json', state)
                    last_publish = time.monotonic()
        if digest.hexdigest() != expected: raise ValueError('Strata model checksum differs: ' + model_path.name)
        verified_models.append({'filename': model_path.name, 'sha256': expected, 'bytes': model_path.stat().st_size})
    settings = copy.deepcopy(json.loads(config.read_text('utf-8-sig')))
    native_args = settings['args']
    # The last load could not allocate the later card's expert cache beside MTP.
    # Without this optional draft layer every output token is still verified by the target model.
    if '--mtp' in native_args:
        index = native_args.index('--mtp')
        del native_args[index:index + 2]
    index = native_args.index('--max-context')
    native_args[index + 1] = str(options.context)
    # Logged load attempts showed extra buffers on the later/display GPU; reserve separately.
    index = native_args.index('--vram-reserve-mib')
    native_args[index + 1] = '1536'
    native_args.extend(['--vram-reserve-later-mib', '2048'])
    index = native_args.index('--prefill')
    native_args[index + 1] = getattr(options, 'prefill', 'auto:512')
    if options.context > 8192 and '--kv' not in native_args: native_args.extend(['--kv', 'int8'])
    settings['gpu'] = [0, 1]
    if getattr(options, 'layer_split', None):
        if not options.layer_split.isdigit() or not 1 <= int(options.layer_split) <= 47:
            raise ValueError('Expected first layer of the second card, between 1 and 47')
        settings['layer_split'] = options.layer_split
    settings['host'] = '127.0.0.1'
    settings['log'] = str(run_directory / 'native-engine.log')
    config = run_directory / 'config.json'
    atomic_json(config, settings)
    if psutil.virtual_memory().available < minimum_ram:
        raise ValueError(f'{options.profile} requires {minimum_ram / 10**9:.0f} GB of currently available RAM; do not load it')
    inventory = requests.get('http://127.0.0.1:1234/api/v1/models', timeout=15).json()['models']
    if any(model.get('loaded_instances') for model in inventory): raise ValueError('LM Studio still has a loaded model')
    try:
        requests.get('http://127.0.0.1:8080/health', timeout=2)
    except requests.ConnectionError:
        pass
    else:
        raise ValueError('Port 8080 is already in use; refusing to take over another server')
    process = None
    state.update({'status': 'preflight', 'phase': 'checking_resources', 'config': settings,
             'jsonschemaVersion': importlib.metadata.version('jsonschema'), 'contextLength': options.context,
             'resultDirectory': str(run_directory), 'pythonExecutable': sys.executable,
             'modelRepositoryRevision': revision, 'verifiedModels': verified_models})
    state['engineBuild'] = json.loads((ROOT / 'Strata' / 'engine' / 'BUILD.json').read_text('utf-8-sig'))
    state['sourceCommit'] = subprocess.run(['git', '-C', str(ROOT / 'Strata'), 'rev-parse', 'HEAD'],
        capture_output=True, text=True, check=True).stdout.strip()
    state['codeSha256'] = {}
    for source in (Path(__file__), ROOT / 'monitoring' / 'cpu-monitor.ps1',
                   ROOT / 'Strata' / 'serve' / 'server.py', ROOT / 'Strata' / 'serve' / 'responses.py',
                   ROOT / 'Strata' / 'serve' / 'structured.py',
                   ROOT / 'Strata' / 'engine' / 'strata.exe'):
        with source.open('rb') as stream:
            state['codeSha256'][str(source.relative_to(ROOT))] = hashlib.file_digest(stream, 'sha256').hexdigest()
    def publish():
        atomic_json(run_directory / 'status.json', state)
        atomic_json(OUT / 'status.json', state)
    def stop_owned(reason):
        state['stopReason'] = reason
        if process and process.poll() is None:
            try: children = psutil.Process(process.pid).children(recursive=True)
            except psutil.NoSuchProcess: children = []
            for child in reversed(children):
                try: child.kill()
                except psutil.NoSuchProcess: pass
            process.kill()
    guard = HardwareGuard(ROOT / 'monitoring' / 'cpu-latest.json', run_directory / 'telemetry.jsonl', stop_owned)
    keep_awake(True)
    try:
        guard.start()
        before = {g['uuid']: g['usedMiB'] for g in guard.latest['gpus']}
        start = time.monotonic()
        with (run_directory / 'server.log').open('w', encoding='utf-8') as log:
            import os
            engine_environment = dict(os.environ, STRATA_ROUTE_TAIL_SKIP='0')
            state['engineEnvironment'] = {'STRATA_ROUTE_TAIL_SKIP': '0'}
            process = subprocess.Popen([sys.executable, '-u', str(ROOT / 'Strata' / 'serve' / 'server.py'),
                '--engine', 'strata', '--config', str(config), '--host', '127.0.0.1', '--port', '8080', '--gpu', '0,1'],
                cwd=ROOT / 'Strata', stdout=log, stderr=subprocess.STDOUT, env=engine_environment,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            state.update(status='loading', phase='loading', processId=process.pid)
            publish()
            while process.poll() is None:
                guard.check()
                if time.monotonic() - start > 900: raise TimeoutError('Strata load could not be verified within 15 minutes')
                try:
                    response = requests.get('http://127.0.0.1:8080/health', timeout=2)
                    health = response.json()
                    if response.ok and health.get('loaded'): break
                except requests.RequestException:
                    pass
                time.sleep(2)
            else:
                guard.check()
                raise RuntimeError('Strata stopped while loading; inspect server.log')
            guard.sample()
            allocation = {g['uuid']: g['usedMiB'] - before[g['uuid']] for g in guard.latest['gpus']}
            if any(value < 64 for value in allocation.values()): raise ValueError('Strata allocation on both GPUs was not verified')
            state.update(status='ready', phase='ready', health=health, allocatedMiBByGpu=allocation,
                         loadSeconds=time.monotonic()-start, telemetry=guard.summary())
            if health.get('max_context') != options.context: raise ValueError('Strata did not confirm the requested context')
            publish()
            print(json.dumps({'status': 'ready', 'loadSeconds': state['loadSeconds'], 'allocatedMiBByGpu': allocation}), flush=True)
            while process.poll() is None:
                guard.check()
                if (OUT / 'STOP').exists() or (ROOT / 'experiments' / 'STOP').exists(): break
                health = requests.get('http://127.0.0.1:8080/health', timeout=3).json()
                if not health.get('loaded'):
                    # Let the unload caller receive its response and verify /health before server shutdown.
                    time.sleep(3)
                    break
                time.sleep(2)
            state['status'] = 'stopped'
    except Exception as error:
        state.update(status='error', error=str(error))
        print('STRATA STOPPED: ' + str(error), flush=True)
    finally:
        stop_owned(state.get('error', 'Experiment finished'))
        guard.close()
        keep_awake(False)
        state['telemetry'] = guard.summary()
        publish()
    return 1 if state['status'] == 'error' else 0


if __name__ == '__main__': raise SystemExit(main())
