"""Full scientific replay, warm checkpoints and the actual isolated worker protocol."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from urllib.parse import unquote

import pytest

@pytest.fixture(autouse=True)
def source_fixture_imports(monkeypatch):
    from pathlib import Path
    monkeypatch.syspath_prepend(str(Path(__file__).parent/'source_tasks'))
    from validator.scientific_result_v1.source_tasks.contracts import SourceFrame
    original=SourceFrame.__init__
    def initialize(self,**value):
        if value.get('parser_config_sha256')=='0'*64:value['parser_config_sha256']=sha(b'{}')
        original(self,**value)
    monkeypatch.setattr(SourceFrame,'__init__',initialize)

from tests.source_tasks.test_budgeted_replay import frozen, generated  # noqa: F401
from competition import scientific_lineage as lineage
from competition.scientific_verification import TracedStore
from validator.scientific_result_v1.source_tasks.local_journal import LocalJournal
from validator.scientific_result_v1.source_tasks.store import canonical, sha


@pytest.fixture
def completed_paper(frozen, tmp_path):
    from competition.scientific_scoring import adapt_scientific_receipt
    old, receipt = frozen
    store = LocalJournal(tmp_path/'journal')
    store.put({})
    with old.connection() as conn:
        for digest, data in conn.execute('SELECT sha,data FROM blobs'):store.put_blob(digest, data)
        saved_heads = list(conn.execute('SELECT key,sha FROM heads'))
    digest = sha(canonical(receipt))
    for key, head in saved_heads:
        store.advance(key, None, digest if key=='paper:'+json.dumps(['r1','final','P005']) else head)
    aliases = {'reference': 'a', 'challenger': 'b'}
    ref = lineage.reference(store, digest)
    adapted = adapt_scientific_receipt(receipt, ref, store=store, hotkey_by_alias={v:k for k,v in aliases.items()},
                                       baseline_alias='a', challenger_aliases=['b'])
    plan = {'comparison_plan': receipt.comparison_plan.model_dump(mode='json'),
            'alias_by_hotkey': aliases, 'precommitted_order': ['P005']}
    store.advance('scientific-plan:r1:final', None, store.put(plan).sha256)
    record = {'round_id': 'r1', 'rules_revision': 1, 'configuration_sha256': receipt.binding.policy_sha256,
              'rules_public': {'policy': {'validation_protocol': 'claims-source-task-v1'}, 'configuration': {}}}
    projection = {'result_private': {'silver': {'receipt_sha256': digest,
        'sampled_receipt': receipt.model_dump(mode='json'), 'output_alias_by_hotkey': aliases}}}
    backend = SimpleNamespace(scientific_store=store, get_round=lambda _:record,
                              get_paper_evaluation=lambda *args:projection)
    return store, record, projection, list(adapted.pair_rows), backend


def test_real_replay_checkpoint_reuse_and_changed_scores_rejected(completed_paper, monkeypatch):
    store, record, projection, pairs, backend = completed_paper
    reads=[];original=TracedStore.get_blob
    def traced(self,digest):reads.append(digest);return original(self,digest)
    monkeypatch.setattr(TracedStore,'get_blob',traced)
    cold=lineage.verify_current_grid('r1','final',backend=backend,pairs=pairs)
    assert reads
    reads.clear()
    assert lineage.verify_current_grid('r1','final',backend=backend,pairs=pairs)==cold
    assert reads==[]
    altered=[{**p,'challenger_score':0} for p in pairs]
    with pytest.raises(ValueError,match='pair scores/components'):
        lineage.verify_current_grid('r1','final',backend=backend,pairs=altered)
    assert reads


@pytest.mark.parametrize('appeal_backend',[False,True])
def test_actual_subprocess_replays_then_reuses_checkpoint(completed_paper, monkeypatch,appeal_backend):
    from competition.intake_lock import CompetitionBackend
    store, record, projection, pairs, _ = completed_paper
    requests=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def handle_request(self):
            assert self.headers['Authorization']=='Bearer unit-test-only'
            path=unquote(self.path);body=self.rfile.read(int(self.headers.get('Content-Length',0)))
            requests.append((self.command,path))
            if path=='/internal/competition/rounds/r1':value=record
            elif path.endswith('/evaluation'):value=projection
            elif path.endswith('/revision'):value={'sha256':store.head('paper:'+json.dumps(['r1','final','P005']))}
            elif path.endswith('/head-batches'):value={key:store.head(key)for key in json.loads(body)['keys']}
            elif '/heads/' in path:value={'sha256':store.head(path.split('/heads/')[1])}
            elif '/blobs/' in path:
                digest=path.split('/blobs/')[1]
                if self.command=='PUT':
                    store.put_blob(digest,body);value={'sha256':digest,'byte_length':len(body)}
                else:
                    raw=store.get_blob(digest);self.send_response(200);self.end_headers();self.wfile.write(raw);return
            else:raise AssertionError(path)
            self.send_response(200);self.send_header('Content-Type','application/json');self.end_headers()
            self.wfile.write(json.dumps(value).encode())
        do_GET=handle_request;do_POST=handle_request;do_PUT=handle_request
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:
        monkeypatch.setenv('CLAIMS_SCIENTIFIC_EVIDENCE_ROOT',str(store.root))
        monkeypatch.setenv('CLAIMS_SCIENTIFIC_VERIFY_MODE','processes')
        from neurons.competition_duplicate_appeals import NonBlockingAppealsBackend
        kind=NonBlockingAppealsBackend if appeal_backend else CompetitionBackend
        backend=kind(base_url=f'http://127.0.0.1:{server.server_port}',controller_token='unit-test-only')
        first=lineage.verify_current_grid('r1','final',backend=backend,pairs=pairs)
        assert any(method=='PUT'for method,_ in requests)
        requests.clear()
        assert lineage.verify_current_grid('r1','final',backend=backend,pairs=pairs)==first
        assert not any(method=='PUT'for method,_ in requests)
        progress=json.loads(next((store.root/'verification-progress-v1').glob('*.json')).read_text())
        assert progress['cache_hits']==1 and progress['phase']=='complete'
    finally:server.shutdown();server.server_close();thread.join()
