"""Produce an explicitly provisional private report from actual experiment files."""
import argparse
from datetime import datetime, timezone
import json
from pathlib import Path


def read(path):
    return json.loads(path.read_text('utf-8-sig'))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--baseline', type=Path, required=True)
    args = parser.parse_args()
    runs = []
    for path in sorted(args.root.glob('dual-*/job.json')):
        job = read(path)
        if not job.get('finishedAt'): continue
        review_path = path.parent / 'manual-review-codex.json'
        if review_path.is_file(): job['agentReview'] = read(review_path)
        unload_proof = path.parent / 'unload-independent-verification.json'
        if unload_proof.is_file(): job['independentUnloadVerification'] = read(unload_proof)
        job['resultDirectory'] = str(path.parent)
        runs.append(job)
    baselines = []
    for name in ('qwen', 'gemma'):
        path = args.baseline / name / 'job.json'
        if path.is_file():
            job = read(path)
            baselines.append({'name': name, 'model': job['model'], 'quality': job.get('quality'),
                              'results': job.get('results'), 'suite': job.get('suite'),
                              'selectedConfig': job.get('selectedConfig')})
    loader_attempts = [read(path) for path in sorted(args.root.glob('strata-loader/*/status.json'))]
    report = {'generatedAt': datetime.now(timezone.utc).isoformat(), 'baselines': baselines, 'runs': runs,
              'strataLoaderAttempts': loader_attempts,
              'winner': None, 'reviewPolicy': 'Codex inspection is identified separately from human approval',
              'timingPolicy': 'New API-only totals are not directly equivalent to historical agent totals'}
    selected = args.root / 'selected-profile.json'
    if selected.is_file(): report['winner'] = read(selected)
    finalists = args.root / 'finalists-selection.json'
    if finalists.is_file(): report['finalists'] = read(finalists)
    adjustments = args.root / 'protocol-adjustments.json'
    if adjustments.is_file(): report['protocolAdjustments'] = read(adjustments)
    (args.root / 'comparison-private.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    profiles = []
    for job in runs:
        if job.get('task') == 'stability' or job['status'] != 'complete': continue
        loader = job.get('strataLoader') or {}
        runtime = ({'backend': 'strata', 'engineBuild': loader.get('engineBuild'),
                    'sourceCommit': loader.get('sourceCommit'), 'codeSha256': loader.get('codeSha256'),
                    'jsonschemaVersion': loader.get('jsonschemaVersion')}
                   if loader else {'backend': 'lmstudio', **job.get('runtime', {})})
        profiles.append({'runId': job['id'], 'profile': job['modelProfile'], 'model': job.get('model'),
            'contextLength': job['contextLength'], 'reasoning': job['reasoning'],
            'generation': job.get('generation'), 'loadConfig': job.get('effectiveConfig') or (job.get('strataLoader') or {}).get('config'),
            'modelFile': job.get('modelFile') or (job.get('strataLoader') or {}).get('verifiedModels'),
            'runtime': runtime, 'suiteHash': job['suiteHash'],
            'engineEnvironment': loader.get('engineEnvironment'),
            'modelRepositoryRevision': loader.get('modelRepositoryRevision') or (job.get('modelFile') or {}).get('revision'),
            'unloadVerified': job.get('unloadVerified'), 'independentUnloadVerification': job.get('independentUnloadVerification'),
            'quality': job.get('quality'), 'review': (job.get('agentReview') or {}).get('summary'),
            'resultDirectory': job['resultDirectory']})
    (args.root / 'tested-profiles.json').write_text(json.dumps({
        'purpose': 'Separate measured profiles; historical working-profiles.json is preserved. A completed run is not automatic semantic approval.',
        'profiles': profiles}, ensure_ascii=False, indent=2), encoding='utf-8')
    lines = ['# Modelljämförelse — två GPU:er', '',
             'Dator: i5-9600K, 64 GB RAM, RTX 3070 Ti 8 GB + RTX 3060 Ti 8 GB.', '',
             '## Historisk referens — enbart 3060 Ti', '',
             'Referensinstallationen hade Ryzen 5 3600 och 32 GB RAM. Jämförelsen gäller hela den gamla respektive nya konfigurationen; den isolerar inte effekten av ett extra grafikkort.', '',
             '| Modell | Automatiska poäng | Kritiska automatfel | Manuellt granskat då |',
             '|---|---:|---:|---|']
    if report['winner']:
        winner = report['winner']
        stability = winner.get('stability') or {}
        recommendation = [
            '## Rekommenderad testprofil', '',
            '**%s** via %s, %s, reasoning **%s**, kontext **%s** och total generationsbudget **%s** token.' % (
                winner.get('model', winner['profile']), winner.get('backend', '—'), winner.get('quantization', '—'),
                winner.get('reasoning'), winner.get('contextLength'), winner.get('maxTokensIncludingReasoning')),
            '', winner.get('reasonSv', ''), '',
            'Belastningstest: %.1f minuter, %s anrop, %s schemafel och %s kritiska kontrollfel i giltiga upprepade svar. Se den separata profilen för exakta versions- och resultatlänkar.' % (
                stability.get('workloadSeconds', 0) / 60, stability.get('requests', '—'), stability.get('schemaFailures', '—'), stability.get('criticalControlsInValidAnswers', '—')),
            '', 'Valet gäller detta begränsade prov och assisterad användning med egen faktakontroll. Det är ingen generell eller mänskligt attesterad garanti för automatisk kandidatbedömning.', '',
            '[Exakt vald profil](selected-profile.json)', '']
        lines[4:4] = recommendation
    for job in baselines:
        quality = job.get('quality') or {}
        lines.append('| %s | %s | %s | Nej |' % (job['name'], quality.get('score'), quality.get('criticalFailures')))
    lines += ['', '## Nya mätningar — båda korten', '',
              '| Profil | Läge | Status | Automatpoäng | Kritiska automatfel | API-tid totalt | CPU max | GPU max |',
              '|---|---|---|---:|---:|---:|---:|---|']
    for job in runs:
        quality, telemetry = job.get('quality') or {}, job.get('telemetry') or {}
        if job.get('task') == 'stability':
            valid = [row for row in job.get('results', []) if row.get('strictJson') and not row.get('error') and not row.get('tokenLimited')]
            quality = {'criticalFailures': sum(row.get('criticalFailures') or 0 for row in valid),
                       'attempted': len(job.get('results', [])), 'completed': len(valid)}
        elapsed = sum(row.get('elapsed', 0) for row in job.get('results', []))
        gpus = ', '.join('%s °C' % value for value in (telemetry.get('maximumTemperatureCByGpu') or {}).values())
        mode = '%s; %s/%s token' % (job.get('reasoning'), job.get('contextLength'), job.get('maxTokens'))
        lines.append('| %s | %s | %s | %s | %s | %.1f s | %s °C | %s |' % (
            job.get('modelProfile'), mode, job['status'], ('Ej jämförbart' if quality.get('comparable') is False else quality.get('score', '—')) ,
            (str(quality.get('criticalFailures', '—')) + (' + %s misslyckat anrop' % (quality.get('attempted', 0)-quality.get('completed', 0)) if quality.get('attempted', 0)>quality.get('completed', 0) else '')), elapsed, telemetry.get('maximumCpuTemperatureC'), gpus))
    lines += ['', 'API-tiderna summerar modellens HTTP-anrop. De historiska agenttiderna inkluderar andra säkerhetskontroller; någon ren GPU-hastighetsvinst kan därför inte räknas direkt från dessa två tidsmått.', '']
    lines += ['Belastningstester har ingen egen kvalitetsomgångspoäng i tabellen. Kritiska kontrollfel i deras giltiga, upprepade svar och misslyckade anrop redovisas separat. Hårdvarustabilitet betyder inte att svarens faktabedömningar är stabila.', '']
    lines += ['LM Studio använder styrd generering för JSON. Strata instruerar modellen, kan extrahera objektet ur omgivande text, validerar schemat och returnerar normaliserad JSON. JSON-poäng avser det returnerade API-svaret; Stratas ursprungliga obearbetade text är inte observerbar via den använda vägen. Ett schemafel räknas som ett misslyckat försök utan omkörning.', '']
    if adjustments.is_file():
        lines += ['Stratas första uppvärmning avbröts före kvalitetsfallen eftersom Chat Completions saknar mätvärdet för reasoning-token. En dokumenterad adapterändring använder Responses-API:t som rapporterar detta värde. Ett senare laddningsförsök med 1024 MiB reserv stoppades av minnesvakten. Nästa uttryckliga profil använder 1536/2048 MiB reserv och mindre promptbuffertar; Stratas genväg som hoppar över vissa experter är avstängd för kvalitetens skull. Alla försök bevaras; inga kvalitetsfrågor körs om dolt. Se protocol-adjustments.json för detaljer.', '']
    if loader_attempts:
        lines += ['## Stratas laddningsförsök', '']
        for attempt in loader_attempts:
            lines.append('- Kontext %s: %s. %s' % (attempt.get('contextLength'), attempt.get('status'),
                (attempt.get('telemetry') or {}).get('safetyStop') or attempt.get('error') or ('Verifierad laddning %.1f s.' % attempt['loadSeconds'] if attempt.get('loadSeconds') else 'Laddning pågår.')))
        lines.append('')
    lines += ['## Faktagranskning och beslut', '']
    for job in runs:
        review = job.get('agentReview')
        lines.append('### ' + job.get('modelProfile', job['id']) + ' · ' + job.get('reasoning', 'off') + ' · ' + str(job.get('contextLength')) + ' token · ' + job['id'])
        lines.append('')
        if review:
            summary = review.get('summary') or {}
            lines.append('Granskat av **Codex**: %s kontroller, %s godkända och %s underkända. Detta är ingen registrerad mänsklig granskning.' % (
                summary.get('reviewed'), summary.get('passed'), summary.get('failed')))
            if summary.get('unreviewable'): lines.append('%s ytterligare kontroll saknar granskbart svar på grund av ett misslyckat anrop.' % summary['unreviewable'])
            for item in review.get('items', []):
                if not item.get('passed'): lines.append('- **%s:** %s' % (item['label'], item['note']))
        else:
            lines.append('Svarens innebörd har ännu inte granskats. Automatpoäng innebär inte godkännande.')
        if job.get('error'): lines.append('Tekniskt avbrott: ' + job['error'])
        lines.append('')
    if report.get('finalists'):
        selection = report['finalists']
        lines += ['## Val för reasoning-jämförelsen', '', selection.get('summarySv', selection['limitations']), '']
        for profile in selection['profiles']:
            lines += ['- **%s**: %s' % (profile['profile'], profile.get('reasonSv', profile['reason']))]
        lines.append('')
    lines.append('Ingen slutlig profil utsedd ännu.' if report['winner'] is None else 'Det slutliga profilvalet och dess begränsningar finns överst i rapporten och i [selected-profile.json](selected-profile.json).')
    lines += ['', 'Originalprompter, schema, facit och historiska resultat bevaras. Alla nya anrop, fullständiga svar, profilinställningar och hårdvarumätningar finns i respektive resultatmapp.']
    (args.root / 'RESULTAT.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(json.dumps({'finishedRuns': len(runs), 'report': str(args.root / 'RESULTAT.md')}, ensure_ascii=False))


if __name__ == '__main__': main()
