"""Portable result exports. Never imports the SDK or starts a model."""
import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import tempfile
import time

from quality import validate_suite


def atomic_json(path, value):
    """Flush a complete UTF-8 JSON document before replacing the old file."""
    path = Path(path)
    data = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8', newline='\n') as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(20):
            try:
                os.replace(name, path)
                break
            except PermissionError:
                if attempt == 19: raise
                time.sleep(.05)
    finally:
        Path(name).unlink(missing_ok=True)


def read_jobs(path):
    value = json.loads(Path(path).read_text('utf-8-sig'))
    if not isinstance(value, list) or any(not isinstance(r, dict) or not r.get('id') for r in value):
        raise ValueError('Historiken ska vara en lista med jobb och id.')
    return value


def archived_path(root, job):
    # Identifiers from old/imported jobs never become filesystem paths.
    key = hashlib.sha256(str(job['id']).encode()).hexdigest()
    return Path(root) / 'history' / 'runs' / (key + '.json')


def response_diagnostics(row, context=None, budget=None):
    def number(v):
        return v if type(v) in (int, float) and v >= 0 else None
    prompt, output = number(row.get('input')), number(row.get('output'))
    context, budget = number(context), number(budget)
    used = prompt + output if prompt is not None and output is not None else None
    remaining = max(0, context - prompt) if context is not None and prompt is not None else None
    limited = row.get('finishReason') == 'length' or bool(row.get('tokenLimited'))
    cause = None
    if limited:
        # Context is a diagnosis from reported usage, not a server error code.
        context_hit = used is not None and context is not None and used >= context
        budget_hit = output is not None and budget is not None and output >= budget
        cause = 'context_and_output_limit' if context_hit and budget_hit else 'context_limit' if context_hit else 'output_limit' if budget_hit else 'length_unknown'
    status = cause or ('technical_error' if row.get('error') else 'empty_answer' if not row.get('text') else 'answer_received')
    return {'status': status, 'contextLength': context, 'requestedMaxTokens': budget,
            'inputPlusOutputTokens': used, 'availableOutputTokens': remaining,
            'reasoningOnly': bool(limited and not row.get('text') and number(row.get('reasoningTokens')) is not None and row['reasoningTokens'] == output)}


# Explicit job fields exclude connection credentials and unrelated service state.
JOB_FIELDS = ('id', 'model', 'date', 'status', 'task', 'message', 'finished', 'benchmarkVersion',
              'agentVersion', 'gradingVersion', 'runtime', 'phase', 'currentCaseId', 'currentRepeat', 'warmup',
              'outputMode', 'protocol', 'temperature', 'seed', 'reasoning', 'maxTokens', 'generation', 'reasoningCapabilities',
              'suite', 'results', 'quality', 'winner', 'modelInfo', 'selectedConfig', 'workingProfile',
              'instanceId', 'gpu', 'minFreeMiB', 'peakUsedMiB', 'restoration',
              'isolationFailed', 'historyError', 'total', 'completed', 'batchId',
              'batchIndex', 'batchTotal', 'awakeProtection')


def build_report(jobs, version=None, supplied_suite=None, warnings=None):
    """Keep original scores; annotate delivery separately and deduplicate suites."""
    suites, runs, warnings = {}, [], list(warnings or [])

    def register(value, expected=None):
        value = copy.deepcopy(value)
        value.pop('hash', None)
        checked = validate_suite(value)
        if expected and checked['hash'] != expected:
            warnings.append('Testfilens hash stämmer inte med körningen: ' + expected)
            return
        suites[checked['hash']] = value

    if supplied_suite is not None:
        register(supplied_suite)
    by_id = {str(j['id']): j for j in jobs}
    for job in sorted(by_id.values(), key=lambda j: j.get('date', ''), reverse=True):
        suite_hash = (job.get('suite') or {}).get('hash')
        if isinstance(job.get('suiteDefinition'), dict):
            try:
                register(job['suiteDefinition'], suite_hash)
            except ValueError as error:
                warnings.append('Ogiltig sparad testfil för ' + str(job['id']) + ': ' + str(error))
        run = {k: copy.deepcopy(job[k]) for k in JOB_FIELDS if k in job}
        if job.get('task') == 'quality':
            counts = {}
            for row in run.get('results', []):
                diagnostic = response_diagnostics(row, (job.get('selectedConfig') or {}).get('contextLength'), job.get('maxTokens'))
                row['diagnostics'] = diagnostic
                counts[diagnostic['status']] = counts.get(diagnostic['status'], 0) + 1
            run['delivery'] = {'attempted': len(run.get('results', [])), 'expected': job.get('total'), 'counts': counts,
                               'requestSeconds': sum(r.get('elapsed') or 0 for r in run.get('results', []))}
        runs.append(run)
    missing = sorted({r['suite']['hash'] for r in runs if r.get('suite', {}).get('hash')} - suites.keys())
    if missing:
        warnings.append('Testdefinition saknas för äldre körningar. Välj motsvarande testfil och exportera igen om den behövs.')
    return {'format': 'ai-kontroll-report-v1', 'exportedAt': datetime.now(timezone.utc).isoformat(),
            'exporterVersion': version, 'scope': 'archived-and-recent-windows-jobs',
            'notes': ['Innehåller privata prompter, facit och modellsvar. Dela filen med avsikt.',
                      'Befintliga poäng är bevarade. Diagnostik ändrar inte facit eller historiska resultat.',
                      'Äldre jobb saknar ibland testdefinition och programversion. Saknade värden gissas inte.',
                      'Kontextdiagnos härleds från API:ts tokenstatistik och sparad kontext.'],
            'warnings': warnings, 'missingSuiteHashes': missing, 'suites': suites, 'runs': runs}
