"""Data-only quality suites. Facit is graded locally, never sent to the model."""
import copy
import hashlib
import json
import re
import statistics
import unicodedata

RULES = {'equals', 'one_of', 'concepts', 'absent', 'requirements'}
CATEGORIES = ('format', 'facts', 'timeAndRules')
MISSING = object()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def validate_suite(value):
    if not isinstance(value, dict) or value.get('format') != 'ai-kontroll-quality-v1':
        raise ValueError('Välj en kvalitetstestfil i formatet ai-kontroll-quality-v1.')
    if len(canonical(value)) > 200000: raise ValueError('Testfilen är för stor (högst 200 000 tecken).')
    for key in ('id', 'name'):
        if not isinstance(value.get(key), str) or not 1 <= len(value[key]) <= 180: raise ValueError('Testfilen saknar ' + key + '.')
    version = value.get('gradingVersion', 1)
    if type(version) is not int or version not in (1, 2): raise ValueError('Ogiltig facitversion.')
    cases = value.get('cases')
    if not isinstance(cases, list) or not 1 <= len(cases) <= 20: raise ValueError('Testfilen ska innehålla 1–20 uppgifter.')
    repeats, limit = value.get('repeats', 2), value.get('maxTokens', 2048)
    if type(repeats) is not int or not 1 <= repeats <= 3 or type(limit) is not int or not 128 <= limit <= 4096:
        raise ValueError('Ogiltigt antal upprepningar eller tokenbudget.')
    ids = set()
    for case in cases:
        if not isinstance(case, dict) or not isinstance(case.get('id'), str) or case['id'] in ids: raise ValueError('Uppgifterna ska ha olika id.')
        ids.add(case['id'])
        for key in ('name', 'system', 'prompt'):
            if not isinstance(case.get(key), str) or not case[key] or len(case[key]) > 32000: raise ValueError('Ogiltig uppgift: ' + key + '.')
        if type(case.get('weight')) not in (int, float) or not 0 < case['weight'] <= 100: raise ValueError('Ogiltig uppgiftsvikt.')
        validate_schema(case.get('schema'))
        if case['schema']['type'] != 'object': raise ValueError('Uppgiftens schema ska ha ett objekt i roten.')
        rules = case.get('rubric')
        if not isinstance(rules, list) or not 1 <= len(rules) <= 60: raise ValueError('Uppgiften saknar facitkontroller.')
        for rule in rules:
            if not isinstance(rule, dict) or rule.get('kind') not in (RULES | {'manual'} if version == 2 else RULES) or not isinstance(rule.get('label'), str): raise ValueError('Ogiltig facitkontroll.')
            manual = rule['kind'] == 'manual'
            if manual:
                if rule.get('points', 0) != 0 or rule.get('critical'): raise ValueError('Manuell granskning får inga automatiska poäng eller kritiska automatfel.')
            elif type(rule.get('points', 1)) not in (int, float) or not 0 < rule.get('points', 1) <= 100: raise ValueError('Ogiltiga facitpoäng.')
            if version == 2:
                if rule.get('category') not in CATEGORIES: raise ValueError('Facit v2 kräver kategori för varje kontroll.')
                if rule['kind'] in ('concepts', 'absent') or rule.get('review'): raise ValueError('Facit v2 använder manuell granskning av fri text, inte nyckelord som poängkontroll.')
            path = rule.get('path', '/')
            if not isinstance(path, str) or not path.startswith('/'): raise ValueError('Ogiltig fältsökväg.')
            if rule['kind'] == 'one_of' and not isinstance(rule.get('expected'), list): raise ValueError('one_of saknar alternativ.')
            if rule['kind'] == 'equals' and 'expected' not in rule: raise ValueError('equals saknar förväntat värde.')
            if rule['kind'] == 'requirements' and (not isinstance(rule.get('expected'), list) or any(not isinstance(s, str) for s in rule['expected'])): raise ValueError('requirements saknar kravlista.')
            if rule['kind'] in ('concepts', 'absent'):
                groups = rule.get('groups') if rule['kind'] == 'concepts' else [rule.get('terms')]
                if not isinstance(groups, list) or not groups or any(not isinstance(g, list) or not g or any(not isinstance(s, str) or not s for s in g) for g in groups): raise ValueError('Ogiltiga textkontroller.')
            if 'select' in rule:
                select = rule['select']
                if not isinstance(select, dict) or not isinstance(select.get('requirement'), str) or select.get('field') not in ('status', 'support'): raise ValueError('Ogiltigt kravval.')
    result = copy.deepcopy(value)
    result.update(repeats=repeats, maxTokens=limit)
    for case in result['cases']:
        # This marker belongs to the validator, never to untrusted test data.
        if version == 2: case['_gradingVersion'] = 2
        else: case.pop('_gradingVersion', None)
    result['hash'] = hashlib.sha256(canonical(value).encode()).hexdigest()
    # Preserve the exact input document even when defaults were filled above.
    result['_source'] = copy.deepcopy(value)
    return result


def validate_schema(schema, depth=0):
    if depth > 8 or not isinstance(schema, dict): raise ValueError('Ogiltigt JSON-schema.')
    allowed = {'type', 'properties', 'required', 'additionalProperties', 'items', 'enum', 'minimum', 'maximum', 'minItems', 'maxItems', 'minLength', 'maxLength', 'description'}
    if set(schema) - allowed: raise ValueError('Testfilen använder ett schemafält som inte stöds av den lokala facitkontrollen.')
    kind = schema.get('type')
    if kind not in ('object', 'array', 'string', 'integer', 'number', 'boolean', 'null'): raise ValueError('Ogiltig schematyp.')
    if kind == 'object':
        props = schema.get('properties', {})
        if not isinstance(props, dict) or len(props) > 100 or not isinstance(schema.get('required', []), list) or any(k not in props for k in schema.get('required', [])) or schema.get('additionalProperties') is not False: raise ValueError('Objektschemat ska ange properties, required och additionalProperties=false.')
        for child in props.values(): validate_schema(child, depth+1)
    if kind == 'array': validate_schema(schema.get('items'), depth+1)
    if 'enum' in schema and (not isinstance(schema['enum'], list) or not schema['enum']): raise ValueError('Ogiltig enum.')
    for key in ('minimum', 'maximum', 'minItems', 'maxItems', 'minLength', 'maxLength'):
        if key in schema and (type(schema[key]) not in (int, float) or not 0 <= schema[key] <= 100000): raise ValueError('Ogiltig schemagräns.')


def fits(value, schema):
    kind = schema['type']
    valid = {'object': isinstance(value, dict), 'array': isinstance(value, list), 'string': isinstance(value, str), 'boolean': type(value) is bool, 'number': type(value) in (int, float), 'integer': type(value) is int, 'null': value is None}[kind]
    if not valid: return False
    if 'enum' in schema and not any(canonical(value) == canonical(v) for v in schema['enum']): return False
    if kind == 'object':
        props = schema.get('properties', {})
        return not (set(value) - set(props)) and all(k in value for k in schema.get('required', [])) and all(fits(v, props[k]) for k, v in value.items())
    if kind == 'array': return schema.get('minItems', 0) <= len(value) <= schema.get('maxItems', 100000) and all(fits(v, schema['items']) for v in value)
    if kind == 'string': return schema.get('minLength', 0) <= len(value) <= schema.get('maxLength', 100000)
    if kind in ('integer', 'number'): return schema.get('minimum', float('-inf')) <= value <= schema.get('maximum', float('inf'))
    return True


def lookup(value, rule):
    if rule.get('path', '/') != '/':
        for part in rule['path'][1:].split('/'):
            part = part.replace('~1', '/').replace('~0', '~')
            if isinstance(value, dict): value = value.get(part, MISSING)
            elif isinstance(value, list) and part.isdecimal() and int(part) < len(value): value = value[int(part)]
            else: return MISSING
    if 'select' in rule:
        select = rule['select']
        rows = [r for r in value if isinstance(r, dict) and r.get('requirement') == select['requirement']] if isinstance(value, list) else []
        value = rows[0].get(select['field'], MISSING) if len(rows) == 1 else MISSING
    return value


def normalized(value):
    text = value if isinstance(value, str) else canonical(value)
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', text).casefold())


def grade(text, case):
    version = case.get('_gradingVersion', 1)
    clean = str(text or '').strip()
    fence = re.fullmatch(r'```(?:json)?\s*\n?([\s\S]*?)\n?```', clean, re.I)
    def pairs(items):
        result = {}
        for k, v in items:
            if k in result: raise ValueError('Dubbla JSON-nycklar')
            result[k] = v
        return result
    try: value = json.loads(fence.group(1) if fence else clean, object_pairs_hook=pairs, parse_constant=lambda _: (_ for _ in ()).throw(ValueError('Icke ändligt tal')))
    except (ValueError, TypeError): value = MISSING
    strict = value is not MISSING and not fence and fits(value, case['schema'])
    checks = [{'label': 'Ren JSON med rätt struktur', 'passed': bool(strict), 'points': 1, 'critical': True, 'heuristic': False}]
    if version == 2: checks[0]['category'] = 'format'
    for rule in case['rubric']:
        actual = lookup(value, rule)
        kind = rule['kind']
        if kind == 'manual':
            checks.append({'label': rule['label'], 'passed': None, 'points': 0, 'critical': False,
                           'heuristic': False, 'manual': True, 'category': rule['category'],
                           'actual': None if actual is MISSING else actual, 'expected': rule.get('expected'),
                           'note': rule.get('note', 'Manuell granskning krävs. Innebörden godkänns inte automatiskt.')})
            continue
        if value is MISSING or actual is MISSING: passed = False
        elif kind == 'equals': passed = canonical(actual) == canonical(rule.get('expected'))
        elif kind == 'one_of': passed = any(canonical(actual) == canonical(v) for v in rule['expected'])
        elif kind == 'concepts': passed = all(any(normalized(term) in normalized(actual) for term in group) for group in rule['groups'])
        elif kind == 'absent': passed = all(normalized(term) not in normalized(actual) for term in rule['terms'])
        else:
            actual_items = [r.get('requirement') for r in actual if isinstance(r, dict)] if isinstance(actual, list) else []
            passed = len(actual_items) == len(rule['expected']) and sorted(actual_items, key=str) == sorted(rule['expected'])
        checks.append({'label': rule['label'], 'passed': bool(passed), 'points': rule.get('points', 1), 'critical': bool(rule.get('critical')), 'heuristic': kind in ('concepts', 'absent') or bool(rule.get('review')), 'actual': None if actual is MISSING else actual, 'expected': rule.get('expected', rule.get('groups', rule.get('terms'))), 'note': rule.get('note')})
        if version == 2: checks[-1]['category'] = rule['category']
    possible = sum(c['points'] for c in checks)
    result = {'strictJson': bool(strict), 'score': round(100 * sum(c['points'] for c in checks if c['passed']) / possible, 2), 'criticalFailures': sum(c['critical'] and not c['passed'] for c in checks), 'checks': checks, 'reviewSuggested': any(c['heuristic'] for c in checks)}
    if version == 2:
        pending = sum(bool(c.get('manual')) for c in checks)
        result.update(scoreKind='automated_only', manualReviewPending=bool(pending), manualReviewCount=pending,
                      semanticApproval='pending_manual_review' if pending else 'not_manually_reviewed',
                      reviewSuggested=bool(pending), categoryScores=category_scores(checks))
    return result


def category_scores(checks):
    result = {}
    for category in CATEGORIES:
        rows = [c for c in checks if c.get('category') == category]
        possible = sum(c['points'] for c in rows)
        earned = sum(c['points'] for c in rows if c['passed'])
        result[category] = {'score': round(100 * earned / possible, 2) if possible else None,
                            'earned': earned, 'possible': possible,
                            'manualPending': sum(bool(c.get('manual')) for c in rows)}
    return result


def grade_response(response, case, max_tokens):
    if response.get('finishReason') == 'length':
        reasoning = response.get('reasoningTokens')
        detail = f' {reasoning} token användes till reasoning.' if isinstance(reasoning, (int, float)) else ''
        return {'tokenLimited': True, 'error': f'Tokengränsen {max_tokens} nåddes innan svaret avslutades.' + detail + ' Uppgiften poängsätts inte. Prova samma högre budget för alla modeller; underlag och svar måste rymmas i modellens kontext.', 'score': None, 'criticalFailures': None, 'strictJson': False, 'checks': [], 'reviewSuggested': False}
    return {'tokenLimited': False, **grade(response.get('text'), case)}


def summary(rows, suite, min_free=None):
    expected = len(suite['cases']) * suite['repeats']
    limited = sum(r.get('tokenLimited') or r.get('finishReason') == 'length' for r in rows)
    completed = [r for r in rows if not r.get('error') and not r.get('tokenLimited') and r.get('finishReason') != 'length' and type(r.get('score')) in (int, float)]
    weights = {c['id']: c['weight'] for c in suite['cases']}
    total = sum(weights.values()) * suite['repeats']
    score = sum(r['score'] * weights[r['caseId']] for r in completed) / total
    speeds = [r['speed'] for r in completed if isinstance(r.get('speed'), (int, float))]
    times = [r['elapsed'] for r in completed]
    result = {'score': None if limited else round(score, 1), 'criticalFailures': sum(r['criticalFailures'] for r in completed), 'jsonPassed': sum(r['strictJson'] for r in completed), 'completed': len(completed), 'attempted': len(rows), 'tokenLimited': limited, 'total': expected, 'comparable': len(completed) == expected and (min_free is None or min_free >= 384), 'elapsed': statistics.median(times) if times else None, 'speed': statistics.median(speeds) if speeds else None, 'reviewSuggested': any(r.get('reviewSuggested') for r in completed)}
    if suite.get('gradingVersion') == 2:
        categories = {}
        for category in CATEGORIES:
            possible = sum((sum(rule.get('points', 0 if rule['kind'] == 'manual' else 1) for rule in case['rubric'] if rule['category'] == category) + (category == 'format')) * case['weight'] for case in suite['cases']) * suite['repeats']
            earned = sum(r.get('categoryScores', {}).get(category, {}).get('earned', 0) * weights[r['caseId']] for r in completed)
            categories[category] = {'score': None if limited or not possible else round(100 * earned / possible, 2), 'earned': earned, 'possible': possible,
                                    'manualPending': sum(r.get('categoryScores', {}).get(category, {}).get('manualPending', 0) for r in completed)}
        pending = sum(r.get('manualReviewCount', 0) for r in completed)
        result.update(scoreKind='automated_only', categoryScores=categories, manualReviewPending=bool(pending), manualReviewCount=pending,
                      semanticApproval='pending_manual_review' if pending else 'not_manually_reviewed')
    return result


def validate_reasoning(reasoning):
    if reasoning not in ('default', 'off'):
        raise ValueError('Kvalitetstest stöder reasoning default eller off.')
    return reasoning


def check_reasoning_support(model, reasoning):
    validate_reasoning(reasoning)
    if reasoning == 'off' and 'off' not in ((model.get('capabilities') or {}).get('reasoning') or {}).get('allowed_options', []):
        raise ValueError('LM Studio bekräftar inte stöd för reasoning av för ' + model['key'] + '. Ingen modell ändrades.')


def reasoning_error(response, reasoning):
    if reasoning != 'off': return None
    tokens = response.get('reasoningTokens')
    if type(tokens) not in (int, float) or tokens != 0 or (response.get('reasoningCharacters') or 0) > 0:
        return 'Reasoning av kunde inte verifieras: API:t måste rapportera 0 reasoning-token och ingen reasoning-text. Körningen jämförs inte.'
    return None


def model_payload(case, identifier, max_tokens, seed=42, reasoning='default'):
    validate_reasoning(reasoning)
    payload = {'model': identifier, 'messages': [{'role': 'system', 'content': case['system']}, {'role': 'user', 'content': case['prompt']}], 'response_format': {'type': 'json_schema', 'json_schema': {'name': 'quality_check', 'strict': True, 'schema': case['schema']}}, 'temperature': 0, 'seed': seed, 'max_tokens': max_tokens, 'stream': False}
    # LM Studio >= 0.4.8: OpenAI none maps to native off. Parsing/hiding is unrelated.
    if reasoning == 'off': payload['reasoning_effort'] = 'none'
    return payload

