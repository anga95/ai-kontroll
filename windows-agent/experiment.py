"""One explicitly selected dual-GPU run. No retries and no automatic next model."""
import argparse
from datetime import datetime, timezone
import hashlib
import importlib.metadata
import json
from pathlib import Path
import shutil
import subprocess
import time
import uuid

import lmstudio as lms
import requests

from agent import plain, sdk_config, keep_awake
from quality import validate_suite, model_payload, grade_response, summary, reasoning_error
from reporting import atomic_json, response_diagnostics
from telemetry import HardwareGuard

ROOT = Path(__file__).resolve().parents[2]
CPU_FILE = ROOT / 'monitoring' / 'cpu-latest.json'
DOWNLOADS = ROOT / 'model-downloads.json'
SUITE_FILE = ROOT / 'private-data' / 'test-definition.json'
SUITE_HASH = '391fb16a7ec5b33133e4569b0cfb6a4513c7d817d0c52c9bea4f04a2ad65053e'
RATIOS = {'gemma-reference': 1.0, 'qwen-reference': 0.50, 'qwen38-q4': 0.70,
          'qwen38-iq4': 0.80, 'gemma26-q4': 0.70, 'gemma26-iq4': 0.85}
EXTENDED_RATIOS = {'qwen38-q4': 0.60, 'qwen38-iq4': 0.70,
                   'gemma26-q4': 0.60, 'gemma26-iq4': 0.75}
STRATA_PROFILES = ('strata', 'strata-iq2', 'strata-swift-iq2')


def verify_strata_profile(loader, health, profile):
    if loader.get('status') != 'ready' or not loader.get('jsonschemaVersion'):
        raise ValueError('Guarded Strata loader or full schema validation was not verified')
    if loader.get('profile', 'strata') != profile:
        raise ValueError('Loaded Strata profile differs from requested profile')
    if health.get('model') != loader.get('config', {}).get('model_name'):
        raise ValueError('Strata server model differs from verified loader config')


def scheduled_cases(cases, duration_seconds=None, clock=time.monotonic):
    start = clock()
    repeat = 1
    while True:
        for case in cases:
            if duration_seconds is not None and clock() - start >= duration_seconds: return
            yield case, repeat
        if duration_seconds is None: return
        repeat += 1


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as stream:
        while chunk := stream.read(8 * 1024 * 1024): digest.update(chunk)
    return digest.hexdigest()


def request_payload(case, identifier, budget, reasoning, enable_thinking=None):
    # model_payload's explicit allow-list keeps rubric, expectedResponse and reviewGuide local.
    payload = model_payload(case, identifier, budget, reasoning='off' if reasoning == 'off' else 'default')
    if reasoning == 'on': payload['reasoning_effort'] = 'high'
    if enable_thinking is not None:
        payload['chat_template_kwargs'] = {'enable_thinking': enable_thinking}
    return payload


def response_row(raw, elapsed, payload):
    choice = raw.get('choices', [{}])[0]
    message = choice.get('message', {})
    usage = raw.get('usage', {})
    thought = message.get('reasoning_content') or message.get('reasoning') or ''
    tokens = usage.get('completion_tokens')
    return {'text': message.get('content') or '', 'elapsed': elapsed,
            'outputTokensPerApiSecond': tokens / elapsed if isinstance(tokens, (int, float)) and elapsed > 0 else None,
            'speed': (raw.get('stats') or {}).get('tokens_per_second'),
            'input': usage.get('prompt_tokens'), 'output': usage.get('completion_tokens'),
            'reasoningTokens': (usage.get('completion_tokens_details') or {}).get('reasoning_tokens'),
            'reasoningCharacters': len(thought), 'reasoningText': thought,
            'finishReason': choice.get('finish_reason'), 'requestSettings': {k: v for k, v in payload.items() if k != 'messages'}}


def strata_request(payload, structured=True):
    """Strata's Responses route exposes measured reasoning tokens; its chat route omits them."""
    request = {'model': payload['model'], 'input': payload['messages'],
            'reasoning': {'effort': payload['reasoning_effort']},
            'temperature': payload['temperature'], 'seed': payload['seed'],
            'max_output_tokens': payload['max_tokens'], 'stream': False, 'store': False}
    if structured:
        request['text'] = {'format': {'type': 'json_schema', **payload['response_format']['json_schema']}}
    return request


def strata_response_row(raw, elapsed, payload):
    content, thoughts = [], []
    for item in raw.get('output', []):
        if item.get('type') == 'message':
            content.extend(part.get('text', '') for part in item.get('content', []) if part.get('type') == 'output_text')
        elif item.get('type') == 'reasoning':
            thoughts.extend(part.get('text', '') for part in item.get('summary', []))
            thoughts.extend(part.get('text', '') for part in item.get('content', []))
    usage = raw.get('usage') or {}
    row = response_row({'choices': [{'message': {'content': ''.join(content), 'reasoning_content': ''.join(thoughts)},
          'finish_reason': 'length' if raw.get('status') == 'incomplete' else 'stop'}],
          'usage': {'prompt_tokens': usage.get('input_tokens'), 'completion_tokens': usage.get('output_tokens'),
                    'completion_tokens_details': usage.get('output_tokens_details', {})}}, elapsed, {})
    row['requestSettings'] = {k: v for k, v in payload.items() if k != 'input'}
    row['reasoningMeasurementSource'] = 'Strata Responses usage.output_tokens_details.reasoning_tokens'
    return row


def run(args):
    suite_file = Path(getattr(args, 'suite_file', None) or SUITE_FILE)
    original_source = json.loads(suite_file.read_text('utf-8-sig'))
    original_suite = validate_suite(original_source)
    expected_hash = getattr(args, 'suite_hash', None) or SUITE_HASH
    if original_suite['hash'] != expected_hash: raise ValueError('Frozen suite hash differs')
    suite = dict(original_suite)
    selected = getattr(args, 'case_ids', None)
    if selected:
        known = {case['id']: case for case in suite['cases']}
        if not set(selected) <= known.keys(): raise ValueError('Unknown selected case')
        suite['cases'] = [known[key] for key in selected]
    suite['repeats'] = getattr(args, 'case_repeats', 1)
    context, budget = (16384, 8192) if args.extended else (8192, 4096)
    # The scoring definition remains unchanged. An extended run overrides only the recorded budget.
    run_suite = dict(suite, maxTokens=budget)
    identifier = getattr(args, 'run_id', None) or 'dual-' + args.profile + '-' + uuid.uuid4().hex[:10]
    output = Path(getattr(args, 'output_root', None) or ROOT / 'experiments' / 'dual-gpu-20261017') / identifier
    output.mkdir(parents=True, exist_ok=False)
    job = {'id': identifier, 'modelProfile': args.profile, 'date': datetime.now(timezone.utc).isoformat(),
           'task': 'stability' if args.stability_minutes else 'quality',
           'suite': {key: suite[key] for key in ('id', 'name', 'hash', 'repeats')},
           'status': 'preflight', 'protocol': 'dual-gpu-quality-v2-' + args.reasoning,
           'suiteHash': suite['hash'], 'suiteDefinition': original_source,
           'contextLength': context, 'maxTokens': budget, 'reasoning': args.reasoning,
           'temperature': 0, 'seed': 42, 'results': [], 'manualReviews': [],
           'runtime': {'lmstudioSdk': importlib.metadata.version('lmstudio')},
           'runnerSha256': sha256(__file__),
           'baseline': 'historical single RTX 3060 Ti; new runs use both GPUs'}
    job['caseSelection'] = [case['id'] for case in suite['cases']]
    job['caseRepeats'] = suite['repeats']
    job['total'] = len(suite['cases']) * suite['repeats']
    job['suite']['maxTokens'] = budget
    job['codeSha256'] = {}
    code_directory = output / 'code-snapshot'
    code_directory.mkdir()
    for filename in ('experiment.py', 'telemetry.py', 'quality.py', 'reporting.py', 'agent.py'):
        source = Path(__file__).parent / filename
        shutil.copyfile(source, code_directory / filename)
        job['codeSha256'][filename] = sha256(source)
    job['generation'] = {'endpoint': '/v1/chat/completions', 'temperature': 0, 'seed': 42,
                         'max_tokens': budget, 'reasoning_effort': 'none' if args.reasoning == 'off' else 'high'}
    client, handle = None, None
    owned_identifier = [identifier]
    emergency = []
    call_index = 0
    backend = 'strata' if args.profile in STRATA_PROFILES else 'lmstudio'
    strata_owned = False
    endpoint = 'http://127.0.0.1:' + ('8080' if backend == 'strata' else '1234')
    request_timeout = 7200 if args.extended else 2400
    job['transport'] = {'connectTimeoutSeconds': 10, 'readTimeoutSeconds': request_timeout,
                        'reason': 'Allow slow CPU-offloaded generation while the independent hardware guard remains active'}
    route = '/v1/responses' if backend == 'strata' else '/v1/chat/completions'
    job['generation']['endpoint'] = route
    if backend == 'strata':
        job['generation'] = {'endpoint': route, 'temperature': 0, 'seed': 42,
                             'max_output_tokens': budget, 'reasoning': {'effort': 'none' if args.reasoning == 'off' else 'high'}}
    elif args.extended:
        job['generation']['chat_template_kwargs'] = {'enable_thinking': args.reasoning == 'on'}

    def stop_owned(reason):
        emergency.append(reason)
        try:
            if backend == 'strata':
                if not strata_owned: return
                response = requests.post(endpoint + '/v1/unload', json={}, timeout=15)
                response.raise_for_status()
            else:
                subprocess.run([str(Path.home() / '.lmstudio/bin/lms.exe'), 'unload', owned_identifier[0]],
                    capture_output=True, timeout=20, check=True, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        except Exception as error:
            emergency.append('Emergency unload could not be confirmed: ' + str(error))

    guard = HardwareGuard(CPU_FILE, output / 'telemetry.jsonl', stop_owned)

    def checkpoint():
        guard.check()
        if (ROOT / 'experiments' / 'STOP').exists(): raise RuntimeError('Experiment stopped by user')
        stop_file = getattr(args, 'stop_file', None)
        if stop_file and Path(stop_file).exists(): raise RuntimeError('Experiment stopped by user')

    def generate(case, token_budget, *, warmup=False):
        nonlocal call_index
        checkpoint()
        if call_index >= getattr(args, 'max_calls', 90): raise RuntimeError('Allocated call budget exhausted')
        call_index += 1
        thinking = args.reasoning == 'on' if backend == 'lmstudio' and args.extended else None
        payload = request_payload(case, owned_identifier[0], token_budget, args.reasoning, thinking)
        if backend == 'strata':
            # A short, unscored mode probe may finish inside thinking. JSON validation would hide its usage.
            plain_probe = warmup and args.extended
            payload = strata_request(payload, structured=not plain_probe)
            if plain_probe: job['warmupFormat'] = 'plain Responses output retains thinking usage at the256-token cap; all quality cases retain full JSON schema validation'
        audit = {'caseId': case.get('id', 'warmup'), 'attempt': call_index,
                 'startedAt': datetime.now(timezone.utc).isoformat(), 'warmup': warmup, 'payload': payload}
        with (output / 'requests.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(audit, ensure_ascii=False) + '\n')
        start = time.perf_counter()
        response = requests.post(endpoint + route, json=payload, timeout=(10, request_timeout))
        elapsed = time.perf_counter() - start
        checkpoint()
        artifact = 'response-%04d-%s.json' % (call_index, case.get('id', 'warmup'))
        try: raw = response.json()
        except ValueError:
            atomic_json(output / artifact, {'httpStatus': response.status_code, 'rawText': response.text})
            raise ValueError('Non-JSON API response; raw response retained')
        atomic_json(output / artifact, raw)
        if not response.ok:
            if backend == 'strata' and (raw.get('error') or {}).get('code') == 'structured_output_failed':
                return {'text': '', 'elapsed': elapsed, 'error': 'Strata rejected structured output',
                        'structuredOutputFailed': True, 'finishReason': 'error', 'requestSettings': {k: v for k, v in payload.items() if k != 'messages'}}
            raise RuntimeError('HTTP %s: %s' % (response.status_code, str(raw)[:1000]))
        row = strata_response_row(raw, elapsed, payload) if backend == 'strata' else response_row(raw, elapsed, payload)
        row['responseArtifact'] = artifact
        if args.reasoning == 'off':
            error = reasoning_error(row, 'off')
            if error: raise ValueError(error)
            row['reasoningVerified'] = True
        return row

    atomic_json(output / 'job.json', job)
    keep_awake(True)
    try:
        guard.start()
        before = {g['uuid']: g['usedMiB'] for g in guard.latest['gpus']}
        job['hardwareBefore'] = guard.latest
        if backend == 'lmstudio':
            manifests = json.loads(DOWNLOADS.read_text('utf-8'))
            spec = next(item for item in manifests if item['id'] == args.profile)
            if not Path(spec['path']).is_file(): raise ValueError('Model download has not completed')
            if sha256(spec['path']) != spec['sha256']: raise ValueError('Model hash mismatch')
            job['modelFile'] = spec
            job['runtime']['engines'] = subprocess.run([str(Path.home() / '.lmstudio/bin/lms.exe'), 'runtime', 'ls'],
                capture_output=True, text=True, timeout=15, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0)).stdout
            job['model'] = spec['repo'] + '/' + spec['filename']
            job['modelInfo'] = {'key': job['model'], 'name': spec['filename'].removesuffix('.gguf'),
                                'file': spec['path'], 'sizeBytes': spec['size'], 'sha256': spec['sha256']}
            inventory = requests.get(endpoint + '/api/v1/models', timeout=15).json()['models']
            if any(model.get('loaded_instances') for model in inventory): raise ValueError('Another model is loaded')
            client = lms.Client('127.0.0.1:1234')
            lms.set_sync_api_timeout(1200)
            ratio = EXTENDED_RATIOS.get(args.profile, RATIOS[args.profile]) if args.extended else RATIOS[args.profile]
            config = {'gpu': {'ratio': ratio, 'splitStrategy': 'evenly', 'disabledGpus': []},
                      'contextLength': context, 'evalBatchSize': 256, 'flashAttention': True}
            if args.extended:
                job['loadProfileReason'] = 'Fixed extra RAM offload for the doubled context/KV capacity; identical ratio in the off/on pair. Chosen before any extended quality case.'
            job['requestedConfig'] = config
            job['phase'] = 'loading'
            atomic_json(output / 'job.json', job)
            load_start = time.perf_counter()
            model_path = spec['repo'] + '/' + spec['filename']
            handle = client.llm.load_new_instance(model_path, identifier, config=config,
                                                 on_load_progress=lambda progress: checkpoint())
            job['loadSeconds'] = time.perf_counter() - load_start
            job['effectiveConfig'] = sdk_config(handle.get_load_config())
            job['selectedConfig'] = job['effectiveConfig']
            for key, value in config.items():
                if job['effectiveConfig'].get(key) != value:
                    raise ValueError('Requested load setting not confirmed: ' + key)
            guard.sample()
            differences = {g['uuid']: g['usedMiB'] - before[g['uuid']] for g in guard.latest['gpus']}
            job['allocatedMiBByGpu'] = differences
            if any(value < 64 for value in differences.values()):
                raise ValueError('Use of both GPUs was not verified')
            token_counts = {}
            for case in suite['cases']:
                chat = lms.Chat()
                chat.add_system_prompt(case['system'])
                chat.add_user_message(case['prompt'])
                count = handle.count_tokens(handle.apply_prompt_template(chat))
                token_counts[case['id']] = count
                if count + budget + 256 > context: raise ValueError('Prompt plus answer budget exceeds context')
            job['promptTokensPreflight'] = token_counts
            job['structuredOutputMethod'] = 'backend-constrained decoding'
        else:
            # This server must have been started for this experiment, configured for both GPUs.
            health = requests.get(endpoint + '/health', timeout=15).json()
            if not health.get('loaded'): raise ValueError('Strata is not loaded')
            if health.get('max_context') != context: raise ValueError('Strata context does not match this protocol')
            loader_state = json.loads((output.parent / 'strata-loader' / 'status.json').read_text('utf-8'))
            verify_strata_profile(loader_state, health, args.profile)
            strata_owned = True
            job['strataLoader'] = loader_state
            status = requests.get(endpoint + '/v1/status', timeout=15).json()
            job['strataHealth'], job['strataStatus'] = health, status
            job['model'] = health.get('model') or 'Qwen3.8-Flash-Next-IQ3_S'
            job['modelInfo'] = {'key': job['model'], 'name': job['model']}
            job['structuredOutputMethod'] = 'prompt, extract JSON object, validate schema, canonicalize; no constrained decoding'
            job['nativeStrictJsonObservable'] = False
            job['structuredOutputNote'] = 'Strata may remove surrounding prose or fences before validation. Scores assess its returned API response; unmodified native text is not returned by this route.'
            if not status.get('structured_output'): raise ValueError('Strata schema support not advertised')
            owned_identifier[0] = 'strata'
            # Allocation must be present on both cards; Strata is started by the separate guarded loader.
            if any(g['usedMiB'] < 512 for g in guard.latest['gpus']): raise ValueError('Strata is not using both GPUs')
            token_counts = {}
            for case in suite['cases']:
                count_request = {'model': 'strata', 'max_tokens': budget,
                    'system': case['system'] + '\n' + json.dumps(case['schema'], ensure_ascii=False),
                    'messages': [{'role': 'user', 'content': case['prompt']}], 'thinking': {'type': 'disabled'}}
                counted = requests.post(endpoint + '/v1/messages/count_tokens', json=count_request, timeout=20)
                counted.raise_for_status()
                count = counted.json()['input_tokens']
                token_counts[case['id']] = count
                if count + budget + 512 > context: raise ValueError('Strata prompt plus schema, allowance and answer budget exceeds context')
            job['promptTokensPreflight'] = token_counts
            job['promptTokenCountingMethod'] = 'server prompt+schema count, plus 512-token allowance for structured-output instructions'
        checkpoint()
        job['status'] = 'running'
        job['phase'] = 'warmup'
        warmup = {'system': 'Svara endast med JSON enligt schemat.', 'prompt': 'Svara med {"ready":true}.',
                  'schema': {'type': 'object', 'properties': {'ready': {'type': 'boolean'}}, 'required': ['ready'], 'additionalProperties': False}}
        if args.extended:
            # Same neutral mode probe for both extended arms; no quality rubric or reference answer.
            warmup['prompt'] = 'Kontrollera beräkningen 137 * 289 = 39593. Svara sedan med {"ready":true}.'
        job['warmup'] = generate(warmup, 256, warmup=True)
        if args.reasoning == 'on' and not ((job['warmup'].get('reasoningTokens') or 0) > 0 or
                                          (job['warmup'].get('reasoningCharacters') or 0) > 0):
            raise ValueError('Reasoning on was not observed in the neutral warmup; no quality cases started')
        atomic_json(output / 'job.json', job)
        workload_started = time.monotonic()
        job['workloadStartedAt'] = datetime.now(timezone.utc).isoformat()
        duration = args.stability_minutes * 60 if args.stability_minutes else None
        schedule = scheduled_cases(suite['cases'], duration) if duration else (
            (case, repeat) for repeat in range(1, suite['repeats'] + 1) for case in suite['cases'])
        for case, repeat in schedule:
            print(identifier + ' ' + case['id'], flush=True)
            job['phase'] = case['id']
            atomic_json(output / 'job.json', job)
            response = generate(case, budget)
            row = {'caseId': case['id'], 'name': case['name'], 'repeat': repeat, 'error': None, **response}
            row.update(grade_response(response, case, budget))
            row['diagnostics'] = response_diagnostics(row, context, budget)
            job['results'].append(row)
            atomic_json(output / 'job.json', job)
            if row.get('tokenLimited') or (row.get('error') and not row.get('structuredOutputFailed')):
                raise ValueError('Generation failed; no automatic retry')
        checkpoint()
        if args.stability_minutes:
            job['stability'] = {'requestedSeconds': duration, 'workloadSeconds': time.monotonic()-workload_started,
                                'requests': len(job['results']), 'schemaFailures': sum(not row['strictJson'] for row in job['results'])}
            job['status'] = 'complete' if job['stability']['workloadSeconds'] >= duration else 'error'
            job['phase'] = 'stability_finished'
        else:
            if args.reasoning == 'on' and not any(
                    (row.get('reasoningTokens') or 0) > 0 or (row.get('reasoningCharacters') or 0) > 0
                    for row in job['results']):
                raise ValueError('Reasoning on was requested but no generated reasoning was observed; not a verified on comparison')
            if args.reasoning == 'on': job['reasoningObserved'] = True
            job['quality'] = summary(job['results'], run_suite, min(guard.minimum_free.values()))
            job['status'] = 'complete' if job['quality']['comparable'] else 'error'
            job['phase'] = 'manual_review_required'
    except KeyboardInterrupt:
        job.update(status='stopped', error='Interrupted by user', phase='stopped')
    except Exception as error:
        job.update(status='error', error=str(error), phase='stopped')
        print('STOPPED ' + str(error), flush=True)
    finally:
        if backend == 'lmstudio' and client:
            try:
                if handle: handle.unload()
                job['unloadVerified'] = not any(model.get('loaded_instances') for model in requests.get(endpoint + '/api/v1/models', timeout=15).json()['models'])
            except Exception as error: job['unloadError'] = str(error)
            client.close()
        if backend == 'strata' and strata_owned:
            try:
                response = requests.post(endpoint + '/v1/unload', json={}, timeout=20)
                response.raise_for_status()
                job['unloadVerified'] = not requests.get(endpoint + '/health', timeout=5).json().get('loaded')
            except Exception as error: job['unloadError'] = str(error)
        guard.close()
        keep_awake(False)
        job['telemetry'] = guard.summary()
        job['emergencyActions'] = emergency
        job['finishedAt'] = datetime.now(timezone.utc).isoformat()
        job['finished'] = True
        job['total'] = len(suite['cases']) * suite['repeats']
        job['completed'] = len(job['results'])
        atomic_json(output / 'job.json', job)
        print(json.dumps({'output': str(output), 'status': job['status'], 'quality': job.get('quality'), 'error': job.get('error')}, ensure_ascii=False), flush=True)
    return 0 if job['status'] == 'complete' else 1


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('profile', choices=[*RATIOS, *STRATA_PROFILES])
    parser.add_argument('--reasoning', choices=['off', 'on'], default='off')
    parser.add_argument('--extended', action='store_true')
    parser.add_argument('--stability-minutes', type=int, choices=[30])
    parser.add_argument('--suite-file', type=Path)
    parser.add_argument('--suite-hash')
    parser.add_argument('--case-ids', nargs='+')
    parser.add_argument('--case-repeats', type=int, choices=range(1, 4), default=1)
    parser.add_argument('--output-root', type=Path)
    parser.add_argument('--stop-file', type=Path)
    parser.add_argument('--run-id')
    parser.add_argument('--max-calls', type=int, default=90)
    args = parser.parse_args()
    if args.reasoning == 'on' and not args.extended: parser.error('Reasoning-on uses the separate extended protocol')
    raise SystemExit(run(args))
