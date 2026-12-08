"""Read-only IFM lookup through DATA Grab's existing verified machine index."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys


def run_dataset(python: str, *args: str) -> dict:
    result = subprocess.run([python, '-m', 'manual_pipeline.dataset', *args],
                            capture_output=True, text=True, encoding='utf-8', timeout=120)
    try:
        value = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError('DATA Grab returned no JSON; select its Python runtime with --python') from exc
    if result.returncode or value.get('status') not in {'PASS', 'READY', 'READY_WITH_REVIEW'}:
        raise ValueError('DATA Grab rejected operation: ' + json.dumps(value, ensure_ascii=False))
    return value


def lookup(machine: Path, evidence: Path, queries: list[str], *, python: str = sys.executable,
           model: str | None = None, firmware: str | None = None,
           source_sha256: str | None = None, document_id: str | None = None,
           limit: int = 10, mode: str = 'phrase') -> dict:
    machine, evidence = machine.resolve(), evidence.resolve()
    validation = run_dataset(python, 'validate-machine', str(machine), '--evidence', str(evidence))
    if validation.get('verification') != 'evidence_verified':
        raise ValueError('Lookup requires evidence_verified machine validation')
    manifest_hash = hashlib.sha256((machine / 'manifest.json').read_bytes()).hexdigest()
    filters = []
    for flag, value in (('--product', model), ('--version', firmware),
                        ('--source-sha256', source_sha256), ('--document-id', document_id)):
        if value is not None:
            filters.extend([flag, value])
    matches = {}
    rejected = 0
    for query in queries:
        report = run_dataset(python, 'search', str(machine / 'search.sqlite3'), query,
                             '--mode', mode, '--limit', str(limit), *filters)
        if report.get('machine_manifest_sha256') != manifest_hash:
            raise ValueError('Search index is bound to another machine manifest')
        for row in report.get('matches', []):
            ref = row.get('evidence', {})
            path = evidence / ref.get('path', '')
            try:
                path.resolve().relative_to(evidence)
            except ValueError:
                rejected += 1
                continue
            if not (path.is_file() and ref.get('record_number') and
                    (ref.get('source_locator') or ref.get('source_unit') is not None)):
                rejected += 1
                continue
            matches[row['record_key']] = row
    return {'status': 'PASS', 'verification': 'evidence_verified', 'expert_verified': False,
            'queries': queries, 'filters': {'model': model, 'firmware': firmware,
                'source_sha256': source_sha256, 'document_id': document_id},
            'matches': list(matches.values())[:limit], 'rejected_without_locator': rejected}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('machine', type=Path)
    parser.add_argument('queries', nargs='+', help='Several short queries; phrase mode preserves literal punctuation')
    parser.add_argument('--evidence', type=Path, required=True)
    parser.add_argument('--python', default=sys.executable, help='Python with current DATA Grab installed')
    parser.add_argument('--model')
    parser.add_argument('--firmware', help='Exact document version metadata, not inferred target firmware')
    parser.add_argument('--source-sha256')
    parser.add_argument('--document-id')
    parser.add_argument('--limit', type=int, default=10)
    parser.add_argument('--mode', choices=('phrase', 'terms'), default='phrase')
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= 100:
        parser.error('--limit must be 1..100')
    try:
        result = lookup(args.machine, args.evidence, args.queries, python=args.python,
                        model=args.model, firmware=args.firmware, source_sha256=args.source_sha256,
                        document_id=args.document_id, limit=args.limit, mode=args.mode)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(json.dumps({'status': 'BLOCKED', 'error': str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
