"""Read-only IFM lookup through DATA Grab's existing verified machine index."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys


def run_dataset(python: str, *args: str) -> dict:
    result = subprocess.run([python, '-X', 'utf8', '-m', 'manual_pipeline.dataset', *args],
                            capture_output=True, text=True, encoding='utf-8', timeout=120)
    try:
        value = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise ValueError('DATA Grab returned no JSON; select its Python runtime with --python') from exc
    if result.returncode or value.get('status') not in {'PASS', 'READY', 'READY_WITH_REVIEW'}:
        raise ValueError('DATA Grab rejected operation: ' + json.dumps(value, ensure_ascii=False))
    return value


def evidence_inventory(machine_manifest: bytes, evidence: Path) -> dict:
    raw = (evidence / 'dataset_manifest.json').read_bytes()
    if hashlib.sha256(raw).hexdigest() != json.loads(machine_manifest).get('source_dataset_manifest_sha256'):
        raise ValueError('Dataset manifest does not match the machine projection')
    manifest = json.loads(raw)
    if manifest.get('status') not in {'READY', 'READY_WITH_REVIEW'}:
        raise ValueError('Prepared lookup requires a ready evidence dataset')
    return {entry['path']: entry for entry in manifest['files']}


def verified_file(evidence: Path, relative: str, inventory: dict, checked: dict) -> bool:
    if relative not in checked:
        path = (evidence / relative).resolve()
        item = inventory.get(relative)
        if not path.is_relative_to(evidence) or not item or not path.is_file() or path.stat().st_size != item['size']:
            checked[relative] = False
        else:
            with path.open('rb') as stream:
                checked[relative] = hashlib.file_digest(stream, 'sha256').hexdigest() == item['sha256']
    return checked[relative]


def lookup(machine: Path, evidence: Path, queries: list[str], *, python: str = sys.executable,
           model: str | None = None, firmware: str | None = None,
           source_sha256: str | None = None, document_id: str | None = None,
           limit: int = 10, mode: str = 'phrase', use_verified_index: bool = False) -> dict:
    machine, evidence = machine.resolve(), evidence.resolve()
    if not use_verified_index:
        validation = run_dataset(python, 'validate-machine', str(machine), '--evidence', str(evidence))
        if validation.get('verification') != 'evidence_verified':
            raise ValueError('Lookup requires evidence_verified machine validation')
    machine_manifest = (machine / 'manifest.json').read_bytes()
    manifest_hash = hashlib.sha256(machine_manifest).hexdigest()
    inventory = evidence_inventory(machine_manifest, evidence) if use_verified_index else {}
    checked = {}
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
        if use_verified_index and report.get('verification') != 'evidence_verified':
            raise ValueError('Prepared lookup requires an index built against verified evidence')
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
            if use_verified_index:
                related = (ref.get('source_binding') or {}).get('path')
                files = [ref['path'], related] if related else [ref['path']]
                if not all(verified_file(evidence, relative, inventory, checked) for relative in files):
                    rejected += 1
                    continue
            matches[row['record_key']] = row
    return {'status': 'PASS', 'verification': 'evidence_verified', 'expert_verified': False,
            'validation_scope': 'indexed_dataset_and_matched_files' if use_verified_index else 'full_dataset',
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
    parser.add_argument('--use-verified-index', action='store_true',
                        help='Use evidence-verified index and check the returned evidence files against its dataset')
    args = parser.parse_args(argv)
    if not 1 <= args.limit <= 100:
        parser.error('--limit must be 1..100')
    try:
        result = lookup(args.machine, args.evidence, args.queries, python=args.python,
                        model=args.model, firmware=args.firmware, source_sha256=args.source_sha256,
                        document_id=args.document_id, limit=args.limit, mode=args.mode,
                        use_verified_index=args.use_verified_index)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        print(json.dumps({'status': 'BLOCKED', 'error': str(exc)}, ensure_ascii=False))
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
