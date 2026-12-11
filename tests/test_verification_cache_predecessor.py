import json

import pytest

from competition.scientific_verification import VerificationCache, TracedStore
from validator.scientific_result_v1.source_tasks.local_journal import LocalJournal
from validator.scientific_result_v1.source_tasks.store import canonical, sha


def setup(tmp_path, monkeypatch):
    store = LocalJournal(tmp_path/'evidence')
    ref = store.put({'source': 'original'})
    store.advance('source-head', None, ref.sha256)
    traced = TracedStore(store)
    traced.read(ref)
    traced.head('source-head')
    cache = VerificationCache(store)
    old = {'round_id': 'round', 'stage': 'prescreen', 'paper_id': 'paper',
           'configuration_sha256': '1'*64, 'rules_revision': 1,
           'verifier_sha256': '2'*64, 'projection_sha256': '4'*64, 'pairs_sha256': '5'*64}
    with cache.locked(old) as old_path:
        cache.write(old_path, old, traced, {'verified': True})
    current = {**old, 'verifier_sha256': '3'*64}
    approved = {'kind': 'claims_verified_cache_predecessor_v1',
                **{k: old[k] for k in ['round_id', 'stage', 'configuration_sha256', 'rules_revision']},
                'previous_verifier_sha256': old['verifier_sha256'], 'current_verifier_sha256': current['verifier_sha256'],
                'approved_by': 'owner', 'reason': 'Exact missing-task metadata recovery; complete old receipts use unchanged checks',
                'entries': {'paper': {'previous_binding_sha256': sha(canonical(old)), 'cache_file_sha256': sha(old_path.read_bytes())}}}
    manifest = tmp_path/'approval.json'

    def save():
        raw = canonical(approved)
        manifest.write_bytes(raw)
        manifest.chmod(0o600)
        monkeypatch.setenv('CLAIMS_SCIENTIFIC_VERIFY_PREDECESSOR_FILE', str(manifest))
        monkeypatch.setenv('CLAIMS_SCIENTIFIC_VERIFY_PREDECESSOR_SHA256', sha(raw))

    save()
    with cache.locked(current) as new_path:
        pass
    return store, ref, cache, old, current, old_path, new_path, approved, manifest, save


def test_explicit_predecessor_reuses_original_authenticated_proof_with_separate_audit(tmp_path, monkeypatch):
    _, _, cache, old, current, old_path, new_path, _, _, _ = setup(tmp_path, monkeypatch)
    original = old_path.read_bytes()
    proof = cache.read(new_path, current)
    assert proof['result'] == {'verified': True}
    assert proof['binding'] == old  # Do not claim the old proof is a fresh replay.
    assert old_path.read_bytes() == original and not new_path.exists()
    audit = json.loads((cache.directory/'predecessor-reuse'/(sha(canonical(current))+'.json')).read_bytes())
    assert audit['previous_binding_sha256'] == sha(canonical(old))
    assert cache.read(new_path, current) == proof


@pytest.mark.parametrize('change', ['round_id', 'stage', 'paper_id', 'configuration_sha256', 'rules_revision',
                                   'verifier_sha256', 'projection_sha256', 'pairs_sha256', 'head', 'source', 'signature', 'unapproved_paper'])
def test_predecessor_never_accepts_changed_inputs_or_unauthenticated_results(tmp_path, monkeypatch, change):
    store, ref, cache, _, current, old_path, new_path, approved, _, save = setup(tmp_path, monkeypatch)
    if change in current:
        current = {**current, change: 2 if change == 'rules_revision' else 'changed'}
    elif change == 'head':
        store.advance('source-head', ref.sha256, store.put({'source': 'changed'}).sha256)
    elif change == 'source':
        (store.directory/'blobs'/ref.sha256[:2]/ref.sha256).write_bytes(b'changed')
    elif change == 'signature':
        value = json.loads(old_path.read_bytes())
        value['payload']['result'] = {'forged': True}
        old_path.write_bytes(canonical(value))
        approved['entries']['paper']['cache_file_sha256'] = sha(old_path.read_bytes())
        save()  # Even repinning altered bytes cannot bypass the existing HMAC.
    else:
        approved['entries'] = {}
        save()
    assert cache.read(new_path, current) is None


def test_predecessor_is_opt_in_and_requires_protected_exact_authorization(tmp_path, monkeypatch):
    _, _, cache, _, current, _, new_path, _, manifest, _ = setup(tmp_path, monkeypatch)
    monkeypatch.delenv('CLAIMS_SCIENTIFIC_VERIFY_PREDECESSOR_FILE')
    monkeypatch.delenv('CLAIMS_SCIENTIFIC_VERIFY_PREDECESSOR_SHA256')
    assert cache.read(new_path, current) is None
    monkeypatch.setenv('CLAIMS_SCIENTIFIC_VERIFY_PREDECESSOR_FILE', str(manifest))
    with pytest.raises(ValueError, match='pinned'):
        cache.read(new_path, current)
    monkeypatch.setenv('CLAIMS_SCIENTIFIC_VERIFY_PREDECESSOR_SHA256', '0'*64)
    with pytest.raises(ValueError, match='hash mismatch'):
        cache.read(new_path, current)
    manifest.chmod(0o644)
    with pytest.raises(ValueError, match='Unsafe'):
        cache.read(new_path, current)
