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


def test_prepared_lookup_checks_dataset_and_matching_file(tmp_path, monkeypatch):
    page = tmp_path / 'page.jsonl'
    page.write_bytes(b'{"page_id":"PAGE-2"}\n')
    dataset = tmp_path / 'dataset_manifest.json'
    dataset.write_text(json.dumps({'status': 'READY_WITH_REVIEW', 'files': [
        {'path': page.name, 'size': page.stat().st_size, 'sha256': hashlib.sha256(page.read_bytes()).hexdigest()}]}))
    machine = tmp_path / 'manifest.json'
    machine.write_text(json.dumps({'source_dataset_manifest_sha256': hashlib.sha256(dataset.read_bytes()).hexdigest()}))
    result = {'status': 'PASS', 'machine_manifest_sha256': hashlib.sha256(machine.read_bytes()).hexdigest(),
              'verification': 'evidence_verified', 'matches': [
                  {'record_key': 'page', 'evidence': {'path': 'page.jsonl', 'record_number': 1, 'source_unit': 2}}]}

    def run(_python, *args):
        assert args[0] == 'search'
        return result

    monkeypatch.setattr(kb, 'run_dataset', run)
    found = kb.lookup(tmp_path, tmp_path, ['AL1304'], use_verified_index=True)
    assert found['validation_scope'] == 'indexed_dataset_and_matched_files'
    assert len(found['matches']) == 1
    page.write_bytes(b'{"page_id":"PAGE-X"}\n')
    changed = kb.lookup(tmp_path, tmp_path, ['AL1304'], use_verified_index=True)
    assert changed['matches'] == []
    assert changed['rejected_without_locator'] == 1
    result['verification'] = 'integrity_only'
    with pytest.raises(ValueError, match='built against verified evidence'):
        kb.lookup(tmp_path, tmp_path, ['AL1304'], use_verified_index=True)
    dataset.write_text('{}')
    with pytest.raises(ValueError, match='manifest does not match'):
        kb.lookup(tmp_path, tmp_path, ['AL1304'], use_verified_index=True)


def test_selection_reuses_exact_active_identity_and_excludes_archive(tmp_path, monkeypatch):
    manifest = tmp_path / 'selection.json'
    index = {'path': str(tmp_path / 'search.sqlite3'), 'machine': str(tmp_path),
             'evidence': str(tmp_path), 'document_id': 'active-doc', 'state': 'evidence_verified'}
    manifest.write_text(json.dumps({'schema_version': 1, 'documents': [
        {'decision': 'archive', 'index': index, 'source_id': 'DE', 'sha256': 'other', 'models': ['AL1900']},
        {'decision': 'active', 'index': index, 'source_id': 'EN', 'sha256': 'expected', 'models': ['AL1900']},
    ]}))
    calls = []

    def search(*args, **kwargs):
        calls.append(kwargs)
        return {'rejected_without_locator': 0, 'matches': [
            {'record_key': 'r', 'source_sha256': kwargs['source_sha256'], 'document_id': kwargs['document_id']}]}

    monkeypatch.setattr(kb, 'lookup', search)
    result = kb.lookup_selection(manifest, ['AL1900'], model='AL1900')
    assert result['selected_sources'] == ['EN']
    assert result['matches'][0]['source_id'] == 'EN'
    assert len(calls) == 1 and calls[0]['source_sha256'] == 'expected' and calls[0]['use_verified_index']
    assert kb.lookup_selection(manifest, ['AL1900'], source_id='DE')['matches'] == []
