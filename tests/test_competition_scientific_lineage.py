"""Replay publication uses the verified snapshot's actual scoring protocol."""
from types import SimpleNamespace

import pytest

from competition.scientific_lineage import verify_current_grid


def test_legacy_replay_snapshot_does_not_require_scientific_backend_methods():
    assert verify_current_grid('round', 'final', backend=SimpleNamespace(), pairs=[],
        round_record={'round_id': 'round', 'rules_public': {}}) == []


def test_scientific_replay_snapshot_cannot_bypass_required_evidence():
    record = {'round_id': 'round', 'rules_public': {
        'policy': {'validation_protocol': 'claims-source-task-v1'}}}
    backend = SimpleNamespace(get_round=lambda _: {'rules_public': {}})
    with pytest.raises(ValueError, match='Scientific replay requires retained evidence'):
        verify_current_grid('round', 'final', backend=backend, pairs=[], round_record=record)


def test_lineage_reuses_immutable_blobs_but_refreshes_remote_heads(tmp_path,monkeypatch):
    from competition.scientific_lineage import evidence_store
    from validator.scientific_result_v1.source_tasks.remote import RemoteStore
    from validator.scientific_result_v1.source_tasks.store import sha
    monkeypatch.setenv('CLAIMS_SCIENTIFIC_EVIDENCE_ROOT',str(tmp_path))
    downloads=[];heads=[];current=['first']
    raw=b'original immutable evidence';digest=sha(raw)
    def binary(self,method,path,body=None):
        assert method=='GET' and path.endswith(digest)
        downloads.append(path);return raw
    def request(*args):
        heads.append(current[0]);return {'sha256':current[0]}
    monkeypatch.setattr(RemoteStore,'_binary',binary)
    backend=SimpleNamespace(base_url='https://development.example',_request=request)
    with evidence_store(backend) as store:
        assert store.get_blob(digest)==raw
        assert store.head('scientific-plan:round:final')=='first'
    current[0]='second'
    with evidence_store(backend) as store:
        assert store.get_blob(digest)==raw
        assert store.head('scientific-plan:round:final')=='second'
    assert len(downloads)==1
    assert heads==['first','second']


def seed_receipt(store,kwargs):
    from types import SimpleNamespace
    manifest=store.put({'revealed_seed_hex':kwargs['secret'].hex(),'seed_commitment':kwargs['original_commitment']})
    scope=kwargs['scope']
    return SimpleNamespace(binding=SimpleNamespace(protocol_id=scope[0],round_id=scope[1],stage=scope[2],paper_id=scope[3],
        source_packet_sha256=kwargs['source_packet_sha256'],source_frame_sha256=kwargs['source_frame_sha256'],
        policy_sha256=kwargs['current_policy_sha256'],input_pool_sha256=kwargs['input_pool_sha256']),sampling_manifest=manifest)


def test_publication_lineage_includes_verified_original_seed_authorization(tmp_path):
    from tests.source_tasks.test_seed_continuation import official_fixture,approve
    from competition.scientific_lineage import seed_continuation_sha256
    store,value,kwargs=official_fixture(tmp_path);ref=approve(store,value,kwargs)
    assert seed_continuation_sha256(store,seed_receipt(store,kwargs))==ref.sha256


def test_ordinary_current_policy_seed_needs_no_continuation_field(tmp_path):
    from tests.source_tasks.test_seed_continuation import fixture
    from validator.scientific_result_v1.source_tasks.seed_continuation import commitment
    from competition.scientific_lineage import seed_continuation_sha256
    store,_,kwargs=fixture(tmp_path)
    kwargs['original_commitment']=commitment(kwargs['secret'],kwargs['scope'],kwargs['source_packet_sha256'],kwargs['current_policy_sha256'])
    assert seed_continuation_sha256(store,seed_receipt(store,kwargs))is None


@pytest.mark.parametrize('change',['missing','different_pool','different_paper','different_policy','different_seed'])
def test_publication_lineage_rejects_unapproved_seed_metadata(tmp_path,change):
    from tests.source_tasks.test_seed_continuation import official_fixture,approve
    from competition.scientific_lineage import seed_continuation_sha256
    store,value,kwargs=official_fixture(tmp_path)
    if change!='missing':approve(store,value,kwargs)
    if change=='different_pool':kwargs['input_pool_sha256']='a'*64
    if change=='different_paper':kwargs['scope']=(*kwargs['scope'][:3],'other')
    if change=='different_policy':kwargs['current_policy_sha256']='b'*64
    if change=='different_seed':kwargs['secret']=b'x'*32
    with pytest.raises((ValueError,KeyError)):seed_continuation_sha256(store,seed_receipt(store,kwargs))
