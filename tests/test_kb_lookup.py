import json
import hashlib
from pathlib import Path
import jsonschema
import pytest
import ifm_kb_lookup as kb


def test_master_profiles_match_separate_schema():
    root = Path(__file__).parents[1] / '.github/skills/ifm-io-link/references'
    schema = json.loads((root / 'master-capabilities.schema.json').read_text())
    for model in ('al1304', 'al1590'):
        value = json.loads((root / f'master-{model}.json').read_text(encoding='utf-8'))
        jsonschema.validate(value, schema)


def test_lookup_requires_evidence_and_locator_and_passes_exact_filters(tmp_path, monkeypatch):
    (tmp_path / 'page.jsonl').write_text('{}\n')
    (tmp_path / 'manifest.json').write_bytes(b'{}')
    calls = []
    def run(python, *args):
        calls.append(args)
        if args[0] == 'validate-machine':
            return {'status': 'PASS', 'verification': 'evidence_verified'}
        return {'status': 'PASS', 'machine_manifest_sha256': hashlib.sha256(b'{}').hexdigest(), 'matches': [
            {'record_key': 'good', 'evidence': {'path': 'page.jsonl', 'record_number': 1, 'source_unit': 2}},
            {'record_key': 'unlocated', 'evidence': {'path': 'page.jsonl', 'record_number': 1}},
            {'record_key': 'escape', 'evidence': {'path': '../outside', 'record_number': 1, 'source_unit': 1}}]}
    monkeypatch.setattr(kb, 'run_dataset', run)
    result = kb.lookup(tmp_path, tmp_path, ['AL1304', '/pdin/getdata'], model='AL1304', firmware='3.1')
    assert [row['record_key'] for row in result['matches']] == ['good']
    assert result['rejected_without_locator'] == 4
    assert '--product' in calls[1] and '--version' in calls[1]
    assert '/pdin/getdata' in calls[2]


def test_lookup_rejects_integrity_only(tmp_path, monkeypatch):
    monkeypatch.setattr(kb, 'run_dataset', lambda *args: {'verification': 'integrity_only'})
    with pytest.raises(ValueError, match='evidence_verified'):
        kb.lookup(tmp_path, tmp_path, ['AL1304'])


def test_lookup_rejects_index_from_another_machine(tmp_path, monkeypatch):
    (tmp_path / 'manifest.json').write_bytes(b'{}')
    def run(python, *args):
        if args[0] == 'validate-machine':
            return {'status': 'PASS', 'verification': 'evidence_verified'}
        return {'status': 'PASS', 'machine_manifest_sha256': 'wrong', 'matches': []}
    monkeypatch.setattr(kb, 'run_dataset', run)
    with pytest.raises(ValueError, match='another machine'):
        kb.lookup(tmp_path, tmp_path, ['AL1304'])
