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


def test_parent_recovery_success_is_reused_without_a_new_paid_attempt(tmp_path):
    from validator.scientific_result_v1.source_tasks.store import canonical,sha
    store=Store(tmp_path/'store');request={'role':'PRIMARY','payload':{'same':True}}
    root=sha(canonical(request));parent=authorization([root]);parent['authorization_sha256']='b'*64
    current=authorization([root]);current['parents']=(parent,)
    previous={**request,'technical_recovery':{'authorization_sha256':'b'*64,'original_request_sha256':root}}
    failed=store.put({'attempts':[{'response':None,'error':'timeout'}]})
    success=store.put({'attempts':[{'response':'f'*64,'error':None}]})
    store.advance('model-operation:'+root,None,failed.sha256)
    store.advance('model-operation:'+sha(canonical(previous)),None,success.sha256)
    assert recovery.annotate(request,current,store)==previous
    assert recovery.annotate({'different':True},current,store)=={'different':True}


def test_parent_successful_case_is_preferred_to_original_and_new_failures(tmp_path,monkeypatch):
    backing=Store(tmp_path/'db');base=RemoteStore(tmp_path/'cache',SimpleNamespace())
    monkeypatch.setattr(RemoteStore,'head',lambda self,k:backing.head(k))
    monkeypatch.setattr(RemoteStore,'heads',lambda self,ks:{k:backing.head(k)for k in ks})
    monkeypatch.setattr(RemoteStore,'get_blob',lambda self,k:backing.get_blob(k))
    key='budgeted-case:case';root='1'*64;old_run=backing.put({'run_id':root+':1'})
    failed=backing.put({'error':'timeout','run_refs':[old_run.model_dump(mode='json')]})
    success=backing.put({'error':None,'run_refs':[],'result':{'bit':0}})
    backing.advance(key,None,failed.sha256)
    parent_name='technical-recovery:'+'b'*64+':'+key
    backing.advance(parent_name,None,success.sha256)
    auth=authorization([root]);parent=authorization([root]);parent['authorization_sha256']='b'*64;auth['parents']=(parent,)
    wrapped=recovery.TechnicalRecoveryStore(base,auth)
    assert wrapped.head(key)==success.sha256
    assert backing.head(key)==failed.sha256


def test_parent_chain_is_hash_bound_and_cannot_change_round_policy(tmp_path,monkeypatch):
    backing=Store(tmp_path/'db')
    def value(revision=4):
        return dict(kind=recovery.KIND,round_id='r',configuration_sha256='b'*64,rules_revision=revision,
            approved_by='owner',approved_at='now',reason='transport recovery',incident_metadata_sha256='c'*64,
            request_keys=['d'*64],papers=[dict(stage='screen',paper_id='p',predecessor_receipt_sha256='e'*64)])
    parent=backing.put(value());metadata=backing.put({'parent_authorizations':[parent.sha256]})
    child=value();child['incident_metadata_sha256']=metadata.sha256;ref=backing.put(child)
    decoded=recovery._decode(backing.read(ref),ref.sha256)
    monkeypatch.setattr(recovery,'active',lambda row:decoded)
    backing.advance('technical-recovery:r',None,ref.sha256)
    monkeypatch.setattr(recovery,'TechnicalRecoveryStore',lambda original,r:r)
    wrapper,loaded=recovery.apply(backing,{'round_id':'r'})
    assert loaded['parents'][0]['authorization_sha256']==parent.sha256
    wrong=backing.put(value(revision=3));meta=backing.put({'parent_authorizations':[wrong.sha256]})
    child['incident_metadata_sha256']=meta.sha256;bad=backing.put(child)
    decoded=recovery._decode(backing.read(bad),bad.sha256)
    backing.advance('technical-recovery:r',ref.sha256,bad.sha256)
    with pytest.raises(ValueError,match='another round policy'):recovery.apply(backing,{'round_id':'r'})
