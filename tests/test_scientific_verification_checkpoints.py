from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import threading

import pytest

from competition.scientific_verification import VerificationCache,TracedStore,parallel_map,bounded_io
from validator.scientific_result_v1.source_tasks.local_journal import LocalJournal


def proof(tmp_path):
    store=LocalJournal(tmp_path/'evidence');ref=store.put({'original':'source'})
    store.advance('source-head',None,ref.sha256)
    traced=TracedStore(store);traced.read(ref);traced.head('source-head')
    cache=VerificationCache(store);binding={'receipt':ref.sha256,'verifier':'version1'}
    with cache.locked(binding)as path:cache.write(path,binding,traced,{'verified':True})
    return store,ref,cache,binding,path


def test_checkpoint_survives_restart_without_rereading_immutable_bytes(tmp_path,monkeypatch):
    store,ref,cache,binding,path=proof(tmp_path)
    def forbidden(*_):raise AssertionError('unchanged content must not be replayed')
    monkeypatch.setattr(store,'get_blob',forbidden)
    restarted=VerificationCache(store)
    assert restarted.read(path,binding)['result']=={'verified':True}


@pytest.mark.parametrize('change',['binding','verifier','head','data','restored_mtime','file_replaced','signature','permissions'])
def test_stale_corrupt_or_untrusted_proof_cannot_be_reused(tmp_path,change):
    store,ref,cache,binding,path=proof(tmp_path)
    if change in {'binding','verifier'}:binding={**binding,change:'changed'}
    elif change=='head':store.advance('source-head',ref.sha256,store.put({'new':'source'}).sha256)
    elif change in {'data','restored_mtime','file_replaced'}:
        source=store.directory/'blobs'/ref.sha256[:2]/ref.sha256;st=source.stat()
        if change=='file_replaced':source.unlink()
        source.write_bytes(b'changed source')
        if change=='restored_mtime':os.utime(source,ns=(st.st_atime_ns,st.st_mtime_ns))
    elif change=='signature':
        value=json.loads(path.read_bytes());value['payload']['result']={'forged':True};path.write_text(json.dumps(value))
    elif change=='permissions':path.chmod(0o644)
    assert cache.read(path,binding)is None


def test_first_writers_share_one_complete_key_without_races(tmp_path):
    store=LocalJournal(tmp_path/'evidence')
    with ThreadPoolExecutor(max_workers=12)as pool:
        keys=list(pool.map(lambda _:VerificationCache(store).secret,range(48)))
    assert len(set(keys))==1 and len(keys[0])==32


def test_parallel_completion_keeps_order_and_overlaps_work(monkeypatch):
    monkeypatch.setenv('CLAIMS_SCIENTIFIC_VERIFY_WORKERS','3');barrier=threading.Barrier(3);done=[]
    def work(x):barrier.wait(timeout=5);return x*2
    assert parallel_map(work,[3,1,2],on_complete=done.append)==[6,2,4]
    assert sorted(done)==[2,4,6]


def test_large_api_reads_are_bounded_and_keep_paper_order(monkeypatch):
    monkeypatch.setenv('CLAIMS_SCIENTIFIC_VERIFY_IO_WORKERS','2')
    barrier=threading.Barrier(2)
    def work(x):
        if x<2:barrier.wait(timeout=5)
        return x
    assert list(bounded_io(work,range(5)))==list(range(5))


def test_native_verification_supports_the_standard_appeal_adapter_only(monkeypatch):
    from competition.intake_lock import CompetitionBackend
    from neurons.competition_duplicate_appeals import NonBlockingAppealsBackend
    from competition.scientific_verification import native_workers_supported
    from validator.scientific_result_v1.source_tasks.replay import replay
    monkeypatch.setenv('CLAIMS_SCIENTIFIC_EVIDENCE_ROOT','/tmp/test-only-evidence')
    monkeypatch.setenv('CLAIMS_SCIENTIFIC_VERIFY_MODE','processes')
    class CustomProjection(CompetitionBackend):
        def get_paper_evaluation(self,*args):return {'custom':'projection'}
    for kind in [CompetitionBackend,NonBlockingAppealsBackend]:
        backend=kind(base_url='https://example.test',controller_token='test-only')
        assert native_workers_supported(backend,replay)
    backend=CustomProjection(base_url='https://example.test',controller_token='test-only')
    assert not native_workers_supported(backend,replay)
