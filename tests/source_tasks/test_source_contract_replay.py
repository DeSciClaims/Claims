import json

from scripts.replay_scientific_source_contract import saved_requests, replay, OPERATIONS
from validator.scientific_result_v1.source_tasks.store import Store


def test_replay_selection_is_bounded_hash_checked_and_read_only(tmp_path):
    store = Store(tmp_path / 'original')
    wanted = []
    for number, operation in enumerate([*OPERATIONS, 'source_card', 'secondary']):
        request = store.put({'operation': operation, 'route': {'model': 'qwen/qwen3.8-flash'},
                             'payload': {'private_text': 'stays in the original journal'}})
        completion = store.put({'receipt': {'request': request.model_dump(mode='json')},
                                'error': 'BadRequestError: invalid_parameter_error'})
        store.advance('model-completion:' + str(number) + ':1', None, completion.sha256)
        if number < 3:
            wanted.append(request.sha256)
    before = store.db.read_bytes()
    selected = saved_requests(store.db)
    assert [digest for digest, _ in selected] == wanted
    reports = replay(store.db, tmp_path / 'preview', dry_run=True)
    assert len(reports) == 3 and all(report['dry_run'] for report in reports)
    assert store.db.read_bytes() == before
    summary = (tmp_path / 'preview' / 'summary.json').read_text()
    assert 'private_text' not in summary and json.loads(summary) == reports


def test_modified_saved_request_is_not_dispatched(tmp_path):
    import pytest
    store = Store(tmp_path)
    request = store.put({'operation': 'source_card', 'route': {'model': 'qwen/qwen3.8-flash'}})
    completion = store.put({'receipt': {'request': request.model_dump(mode='json')},
                            'error': 'BadRequestError: invalid_parameter_error'})
    store.advance('model-completion:key:1', None, completion.sha256)
    with store.connection() as c:
        c.execute('UPDATE blobs SET data=? WHERE sha=?', (b'changed', request.sha256))
    with pytest.raises(ValueError, match='hash mismatch'):
        saved_requests(store.db)
