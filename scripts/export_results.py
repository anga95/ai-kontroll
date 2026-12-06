"""Export an existing history without starting Windows, LM Studio or the SDK."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'windows-agent'))
from reporting import atomic_json, build_report, read_jobs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', type=Path, required=True)
    parser.add_argument('--suite', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    if args.output.resolve() in {p.resolve() for p in (args.history, args.suite) if p}:
        parser.error('Exporten ska ha ett annat filnamn än indata.')
    try:
        jobs = read_jobs(args.history)
        suite = json.loads(args.suite.read_text('utf-8-sig')) if args.suite else None
        report = build_report(jobs, 'offline-v1', suite)
        report['scope'] = 'supplied-history-file'
        atomic_json(args.output, report)
    except (OSError, ValueError) as error:
        parser.exit(1, 'Kunde inte exportera: ' + str(error) + '\n')
    print(f"Exporterade {len(report['runs'])} körningar till {args.output}")
    for warning in report['warnings']:
        print(warning)


if __name__ == '__main__':
    main()
