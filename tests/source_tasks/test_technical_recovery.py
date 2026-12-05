import json
from types import SimpleNamespace

import pytest

from validator.scientific_result_v1.source_tasks import technical_recovery as recovery
from validator.scientific_result_v1.source_tasks.remote import RemoteStore
from validator.scientific_result_v1.source_tasks.store import Store, canonical, sha


def authorization(keys):
    return {'authorization_sha256': 'a'*64, 'authorized_requests': frozenset(keys)}


def test_failed_request_gets_new_identity_without_changing_model_wire(tmp_path, monkeypatch):
    from tests.source_tasks.test_docling_frame import fixture
    from validator.scientific_result_v1.source_tasks.document_binding import BindingResponse
    from validator.scientific_result_v1.source_tasks.operations import Hold
    from validator.scientific_result_v1.source_tasks.runtime import provider_request

    store, _, ops = fixture(tmp_path, monkeypatch, context_window_tokens=262144)
    data = {'request_id': 'request', 'output_alias': 'miner', 'declared_sources': [],
            'source_manifest': {'documents': []}, 'authoritative_evidence': {'anchors': []}}
    original = ops.prepare_request('PRIMARY', 'source_document_binding', data, BindingResponse)
    key = sha(canonical(original))
    calls = []

    class Runtime:
        def generate(self, **kwargs):
            calls.append(kwargs)
            if len(calls) <= 2:
                raise TimeoutError('retained transport failure')
            return {'request_id': 'request', 'bindings': []}

    ops.runtimes['PRIMARY'] = Runtime()
    with pytest.raises(Hold):
        ops.request('PRIMARY', 'source_document_binding', data, BindingResponse)
    # The local Store fixture owns SQL dispatch rows; production RemoteStore
    # additionally exposes the same state through an authoritative CAS head.
    state = store.put({'attempts': [{'response': None, 'error': 'timeout'}] * 2})
    store.advance('model-operation:' + key, None, state.sha256)
    old_head = store.head('model-operation:' + key)
    ops.technical_recovery = authorization([key])
    annotated = ops.prepare_request('PRIMARY', 'source_document_binding', data, BindingResponse)
    assert sha(canonical(annotated)) != key
    def wire(request):
        return provider_request(request['instructions'],
            {**request['payload'], 'stage_schema': request['stage_schema']}, ops.routes['PRIMARY'])
    assert wire(original) == wire(annotated)
    assert ops.scoped().technical_recovery == ops.technical_recovery
    assert ops.request('PRIMARY', 'source_document_binding', data, BindingResponse).request_id == 'request'
    assert len(calls) == 3
    assert store.head('model-operation:' + key) == old_head
    assert ops.request('PRIMARY', 'source_document_binding', data, BindingResponse).request_id == 'request'
    assert len(calls) == 3  # Recovery is bounded and durable, not a new retry on each poll.
    assert recovery.annotate(original, authorization(['b'*64])) == original
    success = store.put({'attempts': [{'response': 'f'*64, 'error': None}]})
    store.advance('model-operation:' + key, old_head, success.sha256)
    assert recovery.annotate(original, ops.technical_recovery, store) == original


def test_case_recovery_preserves_successful_and_unrelated_failed_caches(tmp_path, monkeypatch):
    backing = Store(tmp_path/'database.sqlite3')
    monkeypatch.setattr(RemoteStore, 'head', lambda self, key: backing.head(key))
    monkeypatch.setattr(RemoteStore, 'heads', lambda self, keys: {k: backing.head(k) for k in keys})
    monkeypatch.setattr(RemoteStore, 'advance', lambda self, key, parent, child: backing.advance(key, parent, child))
    monkeypatch.setattr(RemoteStore, 'get_blob', lambda self, key: backing.get_blob(key))
    base = RemoteStore(tmp_path/'cache', SimpleNamespace())
    key = '1'*64
    run = backing.put({'run_id': key + ':1'})
    saved = {}
    for name, error, refs in [('failed', 'SDK shutdown', [run.model_dump(mode='json')]),
                              ('success', None, [run.model_dump(mode='json')]),
                              ('unrelated', 'other error', [])]:
        ref = backing.put({'error': error, 'run_refs': refs})
        backing.advance('budgeted-case:' + name, None, ref.sha256)
        saved[name] = ref.sha256
    wrapped = recovery.TechnicalRecoveryStore(base, authorization([key]))
    assert wrapped.head('budgeted-case:failed') is None
    assert wrapped.head('budgeted-case:success') == saved['success']
    assert wrapped.head('budgeted-case:unrelated') == saved['unrelated']
    replacement = backing.put({'error': None, 'run_refs': []})
    wrapped.advance('budgeted-case:failed', None, replacement.sha256)
    assert wrapped.head('budgeted-case:failed') == replacement.sha256
    assert backing.head('budgeted-case:failed') == saved['failed']
    assert wrapped.heads(['budgeted-case:failed', 'budgeted-case:success']) == {
        'budgeted-case:failed': replacement.sha256, 'budgeted-case:success': saved['success']}


def test_recovery_requires_pinned_owner_record_and_exact_round_policy(tmp_path, monkeypatch):
    value = dict(kind=recovery.KIND, round_id='round', configuration_sha256='b'*64,
        rules_revision=4, approved_by='owner', approved_at='2026-12-05T16:00:00Z',
        reason='Recorded executor incident', incident_metadata_sha256='c'*64,
        request_keys=['d'*64], papers=[dict(stage='screen', paper_id='paper', predecessor_receipt_sha256='e'*64)])
    path = tmp_path/'recovery.json'
    raw = canonical(value); path.write_bytes(raw); path.chmod(0o600)
    monkeypatch.setenv('CLAIMS_SCIENTIFIC_TECHNICAL_RECOVERY_FILE', str(path))
    monkeypatch.setenv('CLAIMS_SCIENTIFIC_TECHNICAL_RECOVERY_SHA256', sha(raw))
    row = dict(round_id='round', configuration_sha256='b'*64, rules_revision=4)
    assert recovery.active(row)['paper_scopes'] == {('screen', 'paper')}
    assert recovery.active({**row, 'round_id': 'other'}) is None
    with pytest.raises(ValueError, match='another round policy'):
        recovery.active({**row, 'rules_revision': 5})
    path.write_text(json.dumps({**value, 'request_keys': ['f'*64]}))
    recovery._read.cache_clear()
    with pytest.raises(ValueError, match='hash mismatch'):
        recovery.active(row)
