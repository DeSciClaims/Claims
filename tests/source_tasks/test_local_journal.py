"""Concurrent response durability and recovery without shared SQLite writes."""
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import json
from types import SimpleNamespace

import pytest

from validator.scientific_result_v1.source_tasks.local_journal import LocalJournal
from validator.scientific_result_v1.source_tasks.remote import RemoteStore
from validator.scientific_result_v1.source_tasks.store import Conflict, Store, sha


def save_completion(arguments):
    root, number = arguments
    journal = LocalJournal(root)
    response = journal.put({'response': number})
    key = 'model-completion:' + str(number)
    journal.advance(key, None, response.sha256)
    return key, response.sha256


def test_independent_processes_persist_500_completions_without_sqlite(tmp_path):
    with ProcessPoolExecutor(max_workers=8) as pool:
        completed = list(pool.map(save_completion, [(tmp_path, i) for i in range(500)]))
    journal = LocalJournal(tmp_path)
    for key, digest in completed:
        assert journal.head(key) == digest
        assert json.loads(journal.get_blob(digest)) == {'response': int(key.split(':')[-1])}
    assert not (tmp_path / 'evidence.sqlite3').exists()
    assert not list(tmp_path.rglob('.pending-*'))


def test_same_key_cas_has_one_winner_and_immutable_shared_blobs(tmp_path):
    journal = LocalJournal(tmp_path)
    def contend(i):
        store = LocalJournal(tmp_path)
        ref = store.put({'value': i})
        try:
            return store.advance('one-key', None, ref.sha256)
        except Conflict:
            return None
    with ThreadPoolExecutor(max_workers=32) as pool:
        winners = [digest for digest in pool.map(contend, range(100)) if digest]
        shared = list(pool.map(lambda _: LocalJournal(tmp_path).put({'same': True}), range(100)))
    assert len(winners) == 1 and journal.head('one-key') == winners[0]
    assert len({ref.sha256 for ref in shared}) == 1
    assert journal.advance('one-key', None, winners[0]) == winners[0]
    with pytest.raises(ValueError, match='hash'):
        journal.put_blob(shared[0].sha256, b'changed bytes')
    path = journal._path('blobs', shared[0].sha256)
    path.write_bytes(b'corrupted')
    with pytest.raises(ValueError, match='Corrupt'):
        journal.get_blob(shared[0].sha256)
    with pytest.raises(ValueError, match='collision'):
        journal.put({'same': True})


def test_upgrade_reads_legacy_completions_without_changing_sqlite(tmp_path):
    old = Store(tmp_path)
    ref = old.put({'paid_response': 'preserved'})
    old.advance('model-completion:old:1', None, ref.sha256)
    before = old.db.read_bytes()
    journal = LocalJournal(tmp_path)
    assert journal.head('model-completion:old:1') == ref.sha256
    assert journal.read(ref) == old.read(ref)
    new = journal.put({'paid_response': 'new'})
    journal.advance('model-completion:new:1', None, new.sha256)
    assert old.head('model-completion:new:1') is None
    assert old.db.read_bytes() == before
    with pytest.raises(KeyError):
        old.get_blob(new.sha256)


def test_corrupt_legacy_journal_is_not_treated_as_absent_completion(tmp_path):
    (tmp_path / 'evidence.sqlite3').write_bytes(b'not a database')
    import sqlite3
    with pytest.raises(sqlite3.DatabaseError):
        LocalJournal(tmp_path).head('model-completion:unknown:1')


@pytest.mark.parametrize('reply_lost', [False, True])
def test_remote_publication_restarts_saved_response_without_new_call(tmp_path, monkeypatch, reply_lost):
    from tests.source_tasks.test_docling_frame import fixture
    from validator.scientific_result_v1.source_tasks.docling_frame import EligibilityResponse
    _, _, ops = fixture(tmp_path / 'fixture', monkeypatch)
    authority = Store(tmp_path / 'authority')
    class MemoryRemote(RemoteStore):
        def _binary(self, method, path, raw=None):
            digest = path.rsplit('/', 1)[-1]
            if method == 'GET':
                return authority.get_blob(digest)
            authority.put_blob(digest, raw)
            return json.dumps({'sha256': digest, 'byte_length': len(raw)}).encode()
        def head(self, key):
            return authority.head(key)
        def advance(self, key, parent, child):
            result = authority.advance(key, parent, child)
            if key.startswith('judge-run:') and not failed:
                failed.append(True)
                if not reply_lost:
                    # Fail before an authoritative write in the alternate case.
                    pytest.fail('Use pre-write branch below')
                raise OSError('Publication reply lost')
            return result
    failed = []
    if not reply_lost:
        def advance(self, key, parent, child):
            if key.startswith('judge-run:') and not failed:
                failed.append(True)
                raise OSError('Publication interrupted')
            return authority.advance(key, parent, child)
        MemoryRemote.advance = advance
    root = tmp_path / 'local'
    ops.store = MemoryRemote(root, SimpleNamespace())
    calls = []
    generate = ops.runtimes['SOURCE_READER'].generate
    def counted(**kwargs):
        calls.append(True)
        return generate(**kwargs)
    ops.runtimes['SOURCE_READER'].generate = counted
    data = {'tiles': [{'tile_id': 'one'}]}
    with pytest.raises(OSError, match='Publication'):
        ops.request('SOURCE_READER', 'source_eligibility', data, EligibilityResponse)
    # A fresh instance reopens the spool, not an in-memory success cache.
    ops.store = MemoryRemote(root, SimpleNamespace())
    assert ops.request('SOURCE_READER', 'source_eligibility', data, EligibilityResponse).items[0].eligible
    assert len(calls) == 1
    assert not (root / 'evidence.sqlite3').exists()


def test_remote_source_cache_never_opens_sqlite_or_uploads_pdf(tmp_path, monkeypatch):
    monkeypatch.setattr(Store, 'connection', lambda _: pytest.fail('No local SQLite writes'))
    raw = b'%PDF-1.4 supplied source'
    store = RemoteStore(tmp_path, SimpleNamespace(get_scientific_source=lambda *_: {'source_sha256': sha(raw)}))
    monkeypatch.setattr(store, '_binary', lambda *_: pytest.fail('Do not relay PDF through backend'))
    ref = store.put_existing_source('round', 'paper', raw)
    assert store.read(ref) == raw


def test_identical_durable_blob_does_not_fsync_again(tmp_path,monkeypatch):
    journal=LocalJournal(tmp_path)
    ref=journal.put({'paid':'response'})
    monkeypatch.setattr('os.fsync',lambda *_:pytest.fail('Duplicate evidence must not fsync'))
    assert journal.put({'paid':'response'})==ref
    assert journal.read(ref)==b'{"paid":"response"}'


def test_remote_head_batches_are_bounded_complete_and_fresh(tmp_path,monkeypatch):
    import validator.scientific_result_v1.source_tasks.remote as remote
    calls=[];version=['a'*64]
    def fetch(backend,method,path,payload):
        assert method=='POST' and path.endswith('/head-batches')
        calls.append(payload['keys'])
        return {key:version[0] if key!='absent' else None for key in payload['keys']}
    monkeypatch.setattr(remote,'evidence_request',fetch)
    store=RemoteStore(tmp_path,SimpleNamespace())
    keys=[f'provider-usage:{i}' for i in range(600)]+['absent']
    values=store.heads(keys+keys)
    assert len(calls)==3 and max(map(len,calls))==256 and len(values)==601
    assert values['absent'] is None
    version[0]='b'*64
    assert store.heads(['model-operation:mutable'])['model-operation:mutable']=='b'*64
    monkeypatch.setattr(remote,'evidence_request',lambda *_:{})
    with pytest.raises(ValueError,match='Incomplete'):store.heads(['one'])


def test_batched_retained_usage_is_identical_and_checks_binding(tmp_path,monkeypatch):
    from tests.source_tasks.test_docling_frame import fixture
    from validator.scientific_result_v1.source_tasks.docling_frame import EligibilityResponse
    from validator.scientific_result_v1.source_tasks.operations import retained_usage
    _,store,ops=fixture(tmp_path,monkeypatch)
    # The fixture returns (packet,frame,operations); use its actual evidence store.
    store=ops.store
    ops.request('SOURCE_READER','source_eligibility',{'tiles':[{'tile_id':'one'}]},EligibilityResponse)
    refs=ops.run_refs+ops.run_refs
    original=retained_usage(store,refs)
    reads=[]
    def heads(keys):
        reads.append(keys)
        return {key:store.head(key) for key in keys}
    store.heads=heads
    assert retained_usage(store,refs)==original
    assert len(reads)==1 and len(reads[0])==1 and len(original)==1
    ref=store.put({'run_id':'another'})
    store.heads=lambda keys:{key:ref.sha256 for key in keys}
    with pytest.raises(ValueError,match='another judge'):retained_usage(store,refs)
