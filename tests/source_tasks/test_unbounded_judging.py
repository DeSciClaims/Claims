import json
import math
from concurrent.futures import Future

import pytest

from validator.scientific_result_v1.source_tasks import timing
from validator.scientific_result_v1.source_tasks.local_runtime_controls import validate
from validator.scientific_result_v1.source_tasks.store import Store, Conflict


def controls():
    return {'kind':'claims_scientific_runtime_controls_v1','shared_max_llm_requests':500,
            'max_provider_attempts':2,'max_submissions_per_paper':4,
            'judging_deadline_policy':'unbounded_v1'}


def test_unbounded_clock_preserves_expired_original_and_restarts_idempotently(tmp_path, monkeypatch):
    store=Store(tmp_path)
    store.generation('paper','sealed',activated_at=100,timeout=1800)
    monkeypatch.setattr(timing.time,'time',lambda:10000)
    assert timing.generation_deadline(store,'paper','sealed',timeout=1800)==1900
    assert math.isinf(timing.generation_deadline(store,'paper','sealed',timeout=None))
    head=store.head('unbounded-judging-clock:paper')
    value=json.loads(store.get_blob(head))
    assert value['deadline'] is None and value['activated_at']==10000
    monkeypatch.setattr(timing.time,'time',lambda:1000000)
    assert math.isinf(timing.generation_deadline(store,'paper','sealed',timeout=None))
    assert store.head('unbounded-judging-clock:paper')==head
    assert store.generation('paper','sealed')[1]==1900
    with pytest.raises(Conflict):timing.generation_deadline(store,'paper','other',timeout=None)


def test_unbounded_queue_wait_is_supported_by_python_futures():
    future=Future();future.set_result('completed')
    assert timing.remaining_timeout(math.inf) is None
    assert future.result(timeout=timing.remaining_timeout(math.inf))=='completed'


def test_expired_paper_deadline_cannot_starve_late_unbounded_operations(tmp_path,monkeypatch):
    from tests.source_tasks.test_docling_frame import fixture
    from validator.scientific_result_v1.source_tasks.operations import Operations
    from validator.scientific_result_v1.source_tasks.docling_frame import EligibilityResponse
    from validator.scientific_result_v1.source_tasks.failure_tolerance import policy
    _,_,original=fixture(tmp_path,monkeypatch)
    ops=Operations(store=original.store,routes=original.routes,runtimes=original.runtimes,
        tokenizers=original.tokenizers,trace_dir=original.trace_dir,deadline=1,policy_hash='2'*64,
        generation_timeout_seconds=7200,failure_tolerance_policy=policy(),
        diagnostic_runtime_controls=controls())
    assert ops.unbounded_judging and ops.generation_timeout_seconds is None and math.isinf(ops.deadline)
    for ordinal in range(7):
        late=ops.scoped()
        result=late.request('SOURCE_READER','source_eligibility',
            {'tiles':[{'tile_id':f'late-package-{ordinal}'}]},EligibilityResponse)
        assert result.items[0].eligible
        assert late.max_provider_attempts==2
        assert all(route.request_timeout_seconds==120 for route in late.routes.values())


def test_unknown_timing_policy_is_rejected():
    valid=controls();assert validate(valid)==valid
    with pytest.raises(ValueError,match='deadline policy'):
        validate({**valid,'judging_deadline_policy':'arbitrary'})
